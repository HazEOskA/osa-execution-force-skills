import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

function parseTextResult(result: unknown): unknown {
  if (!result || typeof result !== 'object') {
    throw new Error(`MCP result is not an object: ${JSON.stringify(result)}`);
  }
  const content = (result as { content?: unknown }).content;
  if (!Array.isArray(content)) {
    throw new Error(`MCP result has no content array: ${JSON.stringify(result)}`);
  }
  const textItem = content.find(
    (item): item is { type: 'text'; text: string } =>
      Boolean(item) && typeof item === 'object' && (item as { type?: unknown }).type === 'text' && typeof (item as { text?: unknown }).text === 'string',
  );
  if (!textItem) {
    throw new Error(`MCP result has no text content: ${JSON.stringify(result)}`);
  }
  return JSON.parse(textItem.text);
}

function childEnvironment(): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (typeof value === 'string') env[key] = value;
  }
  env.OSA_SOURCE_COMMIT_SHA = 'ci-mcp-smoke-sha';
  return env;
}

async function main() {
  const transport = new StdioClientTransport({
    command: './node_modules/.bin/ts-node',
    args: ['osagm-mcp-server.ts'],
    env: childEnvironment(),
  });
  const client = new Client(
    { name: 'osa-execute-mcp-smoke', version: '1.0.0' },
    { capabilities: {} },
  );

  try {
    await client.connect(transport);

    const listed = await client.listTools();
    const names = listed.tools.map((tool) => tool.name).sort();
    for (const expected of [
      'osagm/card',
      'osagm/cards',
      'osagm/runtime',
      'osagm_authorize',
      'osagm_card',
      'osagm_cards',
      'osagm_runtime',
    ]) {
      if (!names.includes(expected)) throw new Error(`missing MCP tool ${expected}`);
    }

    const cardResult = await client.callTool({
      name: 'osagm/card',
      arguments: { id: 'A01' },
    });
    const card = parseTextResult(cardResult) as { id?: string };
    if (card.id !== 'A01') throw new Error(`expected A01, got ${JSON.stringify(card)}`);

    const tailCardResult = await client.callTool({
      name: 'osagm/card',
      arguments: { id: 'N06' },
    });
    const tailCard = parseTextResult(tailCardResult) as { id?: string };
    if (tailCard.id !== 'N06') throw new Error(`expected N06, got ${JSON.stringify(tailCard)}`);

    const cardsResult = await client.callTool({
      name: 'osagm/cards',
      arguments: {},
    });
    const cards = parseTextResult(cardsResult) as Array<{ id?: string; domena?: string }>;
    if (cards.length !== 150) throw new Error(`expected 150 cards, got ${cards.length}`);
    const ids = cards.map((item) => item.id);
    if (new Set(ids).size !== 150) throw new Error('card IDs are not unique');
    const boundaryIds = ['A01', 'A07', 'B20', 'C10', 'D20', 'E07', 'F17', 'G15', 'H09', 'I12', 'J07', 'K06', 'L06', 'M08', 'N06'];
    for (const expected of boundaryIds) {
      if (!ids.includes(expected)) throw new Error(`missing card ${expected}`);
    }

    const runtimeResult = await client.callTool({
      name: 'osagm/runtime',
      arguments: { query: 'start roboty na istniejącym systemie' },
    });
    const runtime = parseTextResult(runtimeResult) as { card?: { id?: string }; drabinaDowodow?: string };
    if (runtime.card?.id !== 'A01') throw new Error(`runtime did not route natural trigger to A01: ${JSON.stringify(runtime)}`);
    if (runtime.drabinaDowodow !== 'CLAIMED') throw new Error(`unexpected evidence state: ${runtime.drabinaDowodow}`);

    const explicitRuntimeResult = await client.callTool({
      name: 'osagm/runtime',
      arguments: { query: 'N06' },
    });
    const explicitRuntime = parseTextResult(explicitRuntimeResult) as { card?: { id?: string } };
    if (explicitRuntime.card?.id !== 'N06') throw new Error(`explicit ID did not route to N06: ${JSON.stringify(explicitRuntime)}`);

    const authorizationResult = await client.callTool({
      name: 'osagm_authorize',
      arguments: {
        query: 'A01',
        repository: '/tmp/osa-target',
        allowed_scope: ['server/app.py'],
        target_source_commit_before: 'deadbeef',
      },
    });
    const authorization = parseTextResult(authorizationResult) as {
      authority?: string;
      status?: string;
      source_commit_sha?: string;
      card_id?: string;
      task_digest?: string;
      next_required_stage?: string;
    };
    if (authorization.authority !== 'OSA-EXECUTE-V3') throw new Error(`unexpected authority: ${JSON.stringify(authorization)}`);
    if (authorization.status !== 'AUTHORIZED') throw new Error(`authorization was not minted: ${JSON.stringify(authorization)}`);
    if (authorization.source_commit_sha !== 'ci-mcp-smoke-sha') throw new Error(`source provenance missing: ${JSON.stringify(authorization)}`);
    if (authorization.card_id !== 'A01') throw new Error(`authorization did not bind A01: ${JSON.stringify(authorization)}`);
    if (authorization.task_digest?.length !== 64) throw new Error(`authorization digest invalid: ${JSON.stringify(authorization)}`);
    if (authorization.next_required_stage !== 'RUNTIME_V2_HOST_ACTION') throw new Error(`authority chain is incomplete: ${JSON.stringify(authorization)}`);

    console.log('MCP_PROTOCOL_SMOKE_PASS tools=7 cards=150 unique=150 card=A01 tail=N06 natural=A01 explicit=N06 evidence=CLAIMED v3_authority=AUTHORIZED source_sha=BOUND next=RUNTIME_V2_HOST_ACTION');
  } finally {
    await client.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
