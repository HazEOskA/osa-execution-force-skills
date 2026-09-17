import { createHash, randomUUID } from 'node:crypto';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import { osagmRuntime, ALL_CARDS, getCardById, OsagmQuery } from '../runtime/index';

const server = new Server(
  { name: 'osa-godmode-mcp-server', version: '3.1.0' },
  { capabilities: { tools: {} } },
);

const runtimeToolSchema = {
  type: 'object',
  properties: {
    query: { type: 'string' },
    context: { type: 'object' },
  },
  required: ['query'],
} as const;

const cardsToolSchema = {
  type: 'object',
  properties: { domain: { type: 'string' } },
} as const;

const cardToolSchema = {
  type: 'object',
  properties: { id: { type: 'string' } },
  required: ['id'],
} as const;

const authorizeToolSchema = {
  type: 'object',
  properties: {
    query: { type: 'string' },
    repository: { type: 'string' },
    allowed_scope: { type: 'array', items: { type: 'string' } },
    target_source_commit_before: { type: 'string' },
    context: { type: 'object' },
  },
  required: ['query', 'repository'],
} as const;

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    { name: 'osagm/runtime', description: 'Wywołaj OSA-GODMODE', inputSchema: runtimeToolSchema },
    { name: 'osagm/cards', description: 'Pobierz karty', inputSchema: cardsToolSchema },
    { name: 'osagm/card', description: 'Pobierz kartę po ID', inputSchema: cardToolSchema },
    { name: 'osagm_runtime', description: 'Resolve GODMODE policy for a task', inputSchema: runtimeToolSchema },
    { name: 'osagm_cards', description: 'List GODMODE cards', inputSchema: cardsToolSchema },
    { name: 'osagm_card', description: 'Get a GODMODE card by ID', inputSchema: cardToolSchema },
    {
      name: 'osagm_authorize',
      description:
        'Canonical V3 authority gate. Resolve a GODMODE card and mint a short-lived, repo/scope-bound authorization that must precede RuntimeV2 host execution.',
      inputSchema: authorizeToolSchema,
    },
  ],
}));

function toolResult(value: unknown) {
  return {
    content: [
      { type: 'text' as const, text: JSON.stringify(value) },
    ],
  };
}

function sourceCommitSha(): string {
  const value = process.env.OSA_SOURCE_COMMIT_SHA?.trim();
  if (!value || value === 'UNKNOWN') {
    throw new Error('OSA_SOURCE_COMMIT_SHA is required; V3 refuses authority without exact source provenance.');
  }
  return value;
}

function toRuntimeInput(args: Record<string, unknown>): OsagmQuery {
  if (typeof args.query !== 'string' || args.query.length === 0) {
    throw new Error('Pole query jest wymagane.');
  }
  return {
    query: args.query,
    context: args.context && typeof args.context === 'object'
      ? args.context as OsagmQuery['context']
      : undefined,
  };
}

function resolveRuntime(args: Record<string, unknown>) {
  return osagmRuntime(toRuntimeInput(args));
}

function listCards(args: Record<string, unknown>) {
  const domain = typeof args.domain === 'string' ? args.domain : undefined;
  return ALL_CARDS.filter((card) => domain ? card.domena === domain : true);
}

function readCard(args: Record<string, unknown>) {
  if (typeof args.id !== 'string' || args.id.length === 0) {
    throw new Error('Pole id jest wymagane.');
  }
  const card = getCardById(args.id);
  if (!card) throw new Error(`Karta ${args.id} nie istnieje.`);
  return card;
}

function authorize(args: Record<string, unknown>) {
  const input = toRuntimeInput(args);
  if (typeof args.repository !== 'string' || args.repository.trim().length === 0) {
    throw new Error('Pole repository jest wymagane dla osagm_authorize.');
  }

  const allowedScopeRaw = args.allowed_scope ?? [];
  if (!Array.isArray(allowedScopeRaw) || !allowedScopeRaw.every((item) => typeof item === 'string')) {
    throw new Error('allowed_scope musi być tablicą stringów.');
  }

  const repository = args.repository.trim();
  const allowedScope = (allowedScopeRaw as string[]).map((item) => item.trim()).filter(Boolean);
  const targetSourceCommitBefore =
    typeof args.target_source_commit_before === 'string' && args.target_source_commit_before.trim()
      ? args.target_source_commit_before.trim()
      : undefined;

  const godmode = osagmRuntime(input);
  const sourceCommit = sourceCommitSha();
  const taskDigest = createHash('sha256')
    .update(JSON.stringify({
      query: input.query,
      repository,
      allowed_scope: allowedScope,
      target_source_commit_before: targetSourceCommitBefore ?? null,
      card_id: godmode.card.id,
      source_commit_sha: sourceCommit,
    }))
    .digest('hex');

  return {
    authority: 'OSA-EXECUTE-V3',
    status: 'AUTHORIZED',
    authorization_id: randomUUID(),
    source_commit_sha: sourceCommit,
    repository,
    allowed_scope: allowedScope,
    target_source_commit_before: targetSourceCommitBefore,
    card_id: godmode.card.id,
    risk: godmode.risk,
    task_digest: taskDigest,
    policy: {
      card_id: godmode.card.id,
      domain: godmode.card.domena,
      name: godmode.card.nazwa,
      hard_rules: godmode.card.twarde,
      do_not: godmode.card.nie,
      minimum_evidence: godmode.card.minimalnyDowod,
      evidence_state: godmode.drabinaDowodow,
    },
    godmode,
    next_required_stage: 'RUNTIME_V2_HOST_ACTION',
  };
}

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name } = request.params;
  const args = (request.params.arguments ?? {}) as Record<string, unknown>;

  switch (name) {
    case 'osagm/runtime':
    case 'osagm_runtime':
      return toolResult(resolveRuntime(args));

    case 'osagm/cards':
    case 'osagm_cards':
      return toolResult(listCards(args));

    case 'osagm/card':
    case 'osagm_card':
      return toolResult(readCard(args));

    case 'osagm_authorize':
      return toolResult(authorize(args));

    default:
      throw new Error(`Narzędzie ${name} nie istnieje.`);
  }
});

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error('OSA-GODMODE MCP Server uruchomiony (stdio).');
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
