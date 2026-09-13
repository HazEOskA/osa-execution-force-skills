import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import { osagmRuntime, ALL_CARDS, getCardById, OsagmQuery } from '../runtime/index.js';

const server = new Server(
  { name: 'osa-godmode-mcp-server', version: '3.0.0' },
  { capabilities: { tools: {} } },
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    { name: 'osagm/runtime', description: 'Wywołaj OSA-GODMODE', inputSchema: { type: 'object', properties: { query: { type: 'string' }, context: { type: 'object' } }, required: ['query'] } },
    { name: 'osagm/cards', description: 'Pobierz karty', inputSchema: { type: 'object', properties: { domain: { type: 'string' } } } },
    { name: 'osagm/card', description: 'Pobierz kartę po ID', inputSchema: { type: 'object', properties: { id: { type: 'string' } }, required: ['id'] } },
  ],
}));

function toolResult(value: unknown) {
  return {
    content: [
      { type: 'text' as const, text: JSON.stringify(value) },
    ],
  };
}

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name } = request.params;
  const args = (request.params.arguments ?? {}) as Record<string, unknown>;

  switch (name) {
    case 'osagm/runtime': {
      if (typeof args.query !== 'string' || args.query.length === 0) {
        throw new Error('Pole query jest wymagane.');
      }
      const input: OsagmQuery = {
        query: args.query,
        context: args.context && typeof args.context === 'object'
          ? args.context as OsagmQuery['context']
          : undefined,
      };
      return toolResult(osagmRuntime(input));
    }
    case 'osagm/cards': {
      const domain = typeof args.domain === 'string' ? args.domain : undefined;
      return toolResult(ALL_CARDS.filter((card) => domain ? card.domena === domain : true));
    }
    case 'osagm/card': {
      if (typeof args.id !== 'string' || args.id.length === 0) {
        throw new Error('Pole id jest wymagane.');
      }
      const card = getCardById(args.id);
      if (!card) throw new Error(`Karta ${args.id} nie istnieje.`);
      return toolResult(card);
    }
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
