import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import { osagmRuntime, ALL_CARDS, getCardById } from '../runtime/index.js';
const server = new Server({ name: 'osa-godmode-mcp-server', version: '3.0.0' }, { capabilities: { tools: {}, resources: {} } });
server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    { name: 'osagm/runtime', description: 'Wywołaj OSA-GODMODE', inputSchema: { type: 'object', properties: { query: { type: 'string' }, context: { type: 'object' } }, required: ['query'] } },
    { name: 'osagm/cards', description: 'Pobierz karty', inputSchema: { type: 'object', properties: { domain: { type: 'string' } } } },
    { name: 'osagm/card', description: 'Pobierz kartę po ID', inputSchema: { type: 'object', properties: { id: { type: 'string' } }, required: ['id'] } },
  ]
}));
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  switch (name) {
    case 'osagm/runtime': return osagmRuntime(args);
    case 'osagm/cards': return ALL_CARDS.filter(c => args.domain ? c.domena === args.domain : true);
    case 'osagm/card': {
      const card = getCardById(args.id);
      if (!card) throw new Error(`Karta ${args.id} nie istnieje.`);
      return card;
    }
    default: throw new Error(`Narzędzie ${name} nie istnieje.`);
  }
});
async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.log('✅ OSA-GODMODE MCP Server uruchomiony (stdio).');
}
main().catch(console.error);
