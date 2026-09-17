import { createHash, randomUUID } from 'node:crypto';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import {
  ALL_CARDS,
  buildRuntimePayload,
  getCardById,
  osagmRuntime,
  type GodmodeRuntimeBridgeInput,
  type OsagmQuery,
  type RuntimeContextInput,
} from '../runtime/index';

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
    goal: { type: 'string' },
    environment: { type: 'string' },
    requested_operation: { type: 'string' },
    context: { type: 'object' },
    runtime_context: { type: 'object' },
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
        'Canonical V3 authority gate. Resolve a real GODMODE card and mint a repo/scope/payload-bound authorization that must precede RuntimeV2 execution.',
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
  const value = process.env.OSA_SOURCE_COMMIT_SHA?.trim() ?? '';
  if (!/^[0-9a-f]{40}$/.test(value)) {
    throw new Error('OSA_SOURCE_COMMIT_SHA must be the exact 40-character source commit SHA.');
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

function canonicalJson(value: unknown): string {
  if (value === null || typeof value === 'string' || typeof value === 'boolean' || typeof value === 'number') {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(',')}]`;
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined)
      .sort(([left], [right]) => left.localeCompare(right));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonicalJson(item)}`).join(',')}}`;
  }
  throw new Error(`Unsupported value in canonical payload: ${typeof value}`);
}

function digestPayload(value: unknown): string {
  return createHash('sha256').update(canonicalJson(value)).digest('hex');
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

  if (godmode.card.id === '§0') {
    return {
      authority: 'OSA-EXECUTE-V3',
      status: 'STOP',
      reason: 'NO_GODMODE_CARD',
      source_commit_sha: sourceCommit,
      card_id: godmode.card.id,
      godmode,
      next_required_stage: 'REFINE_TASK',
    };
  }

  const suppliedRuntimeContext =
    args.runtime_context && typeof args.runtime_context === 'object'
      ? args.runtime_context as RuntimeContextInput
      : {};
  const runtimeContext: RuntimeContextInput = {
    ...suppliedRuntimeContext,
    repository,
    commit_sha: targetSourceCommitBefore ?? suppliedRuntimeContext.commit_sha,
  };
  const bridgeInput: GodmodeRuntimeBridgeInput = {
    query: input.query,
    context: input.context,
    goal: typeof args.goal === 'string' && args.goal ? args.goal : input.query,
    runtime_context: runtimeContext,
    environment: typeof args.environment === 'string' && args.environment ? args.environment : 'development',
    requested_operation:
      typeof args.requested_operation === 'string' && args.requested_operation
        ? args.requested_operation
        : undefined,
    approvals: [],
    mode: 'run',
  };
  const runtimePayload = buildRuntimePayload(bridgeInput, godmode);
  const runtimePayloadDigest = digestPayload(runtimePayload);
  const taskDigest = createHash('sha256')
    .update(JSON.stringify({
      query: input.query,
      repository,
      allowed_scope: allowedScope,
      target_source_commit_before: targetSourceCommitBefore ?? null,
      card_id: godmode.card.id,
      source_commit_sha: sourceCommit,
      runtime_payload_digest: runtimePayloadDigest,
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
    runtime_payload_digest: runtimePayloadDigest,
    runtime_payload: runtimePayload,
    flow: 'TASK -> GODMODE_V3 -> CARD_POLICY -> RUNTIME_V2',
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
    next_required_stage: 'RUNTIME_V2_RUN_MISSION',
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
