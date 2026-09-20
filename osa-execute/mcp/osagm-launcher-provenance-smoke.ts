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
      Boolean(item)
      && typeof item === 'object'
      && (item as { type?: unknown }).type === 'text'
      && typeof (item as { text?: unknown }).text === 'string',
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
  return env;
}

async function main() {
  const expectedSha = process.env.GITHUB_SHA?.trim();
  if (!expectedSha || !/^[0-9a-f]{40}$/.test(expectedSha)) {
    throw new Error(`GITHUB_SHA is not an exact commit SHA: ${expectedSha ?? '<missing>'}`);
  }

  const transport = new StdioClientTransport({
    command: 'python3',
    args: ['../../claude_hooks/osagm_mcp_launch.py'],
    env: childEnvironment(),
  });
  const client = new Client(
    { name: 'osa-v3-launcher-provenance-smoke', version: '1.0.0' },
    { capabilities: {} },
  );

  try {
    await client.connect(transport);
    const result = await client.callTool({
      name: 'osagm_authorize',
      arguments: {
        query: 'A01',
        repository: '/tmp/osa-provenance-target',
        allowed_scope: ['server/app.py'],
        target_source_commit_before: 'deadbeef',
      },
    });
    const authorization = parseTextResult(result) as {
      authority?: string;
      status?: string;
      source_commit_sha?: string;
      card_id?: string;
      runtime_payload_digest?: string;
    };

    if (authorization.authority !== 'OSA-EXECUTE-V3') {
      throw new Error(`unexpected authority: ${JSON.stringify(authorization)}`);
    }
    if (authorization.status !== 'AUTHORIZED' || authorization.card_id !== 'A01') {
      throw new Error(`launcher did not produce a real-card authorization: ${JSON.stringify(authorization)}`);
    }
    if (authorization.source_commit_sha !== expectedSha) {
      throw new Error(
        `launcher provenance mismatch: expected ${expectedSha}, got ${authorization.source_commit_sha ?? '<missing>'}`,
      );
    }
    if (authorization.runtime_payload_digest?.length !== 64) {
      throw new Error(`runtime payload proof is missing: ${JSON.stringify(authorization)}`);
    }

    console.log(
      `V3_LAUNCHER_PROVENANCE_PASS source_commit_sha=${authorization.source_commit_sha} card=A01 policy_payload=BOUND`,
    );
  } finally {
    await client.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
