import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {
  authHeaderReference,
  connectCodex,
  connectJson,
  connectOpenCode,
  disconnectCodex,
  disconnectJson,
  disconnectOpenCode,
  inspect,
  normalizeUrl,
  pathsFor,
} from '../src/core.mjs';

function sandbox() { return fs.mkdtempSync(path.join(os.tmpdir(), 'osa-npx-')); }

test('normalizeUrl accepts https and strips trailing slash', () => {
  assert.equal(normalizeUrl('https://runtime.example.com/'), 'https://runtime.example.com');
  assert.throws(() => normalizeUrl('file:///tmp/x'));
});

test('verified token interpolation is host-specific', () => {
  assert.equal(authHeaderReference('claude', 'OSA_RUNTIME_TOKEN'), 'Bearer ${OSA_RUNTIME_TOKEN}');
  assert.equal(authHeaderReference('cursor', 'OSA_RUNTIME_TOKEN'), 'Bearer ${env:OSA_RUNTIME_TOKEN}');
  assert.equal(authHeaderReference('gemini', 'OSA_RUNTIME_TOKEN'), 'Bearer ${OSA_RUNTIME_TOKEN}');
  assert.equal(authHeaderReference('opencode', 'OSA_RUNTIME_TOKEN'), 'Bearer {env:OSA_RUNTIME_TOKEN}');
  assert.throws(() => authHeaderReference('unknown', 'OSA_RUNTIME_TOKEN'));
});

test('JSON clients preserve unrelated config and are idempotent', () => {
  const root = sandbox();
  const file = path.join(root, '.mcp.json');
  fs.writeFileSync(file, JSON.stringify({ keep: true, mcpServers: { other: { command: 'x' } } }));
  connectJson(file, 'https://runtime.example.com', { client: 'claude' });
  connectJson(file, 'https://runtime.example.com', { client: 'claude' });
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(data.keep, true);
  assert.equal(data.mcpServers.other.command, 'x');
  assert.equal(data.mcpServers.osa.url, 'https://runtime.example.com');
  disconnectJson(file, { client: 'claude' });
  const after = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(after.mcpServers.other.command, 'x');
  assert.equal(after.mcpServers.osa, undefined);
});

test('Cursor writes documented env interpolation in headers', () => {
  const root = sandbox();
  const file = path.join(root, '.cursor', 'mcp.json');
  connectJson(file, 'https://runtime.example.com', {
    client: 'cursor',
    tokenEnv: 'OSA_RUNTIME_TOKEN',
  });
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(data.mcpServers.osa.headers.Authorization, 'Bearer ${env:OSA_RUNTIME_TOKEN}');
});

test('OpenCode writes documented remote MCP schema and preserves unrelated config', () => {
  const root = sandbox();
  const file = path.join(root, '.config', 'opencode', 'opencode.json');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify({ keep: true, mcp: { servers: { other: { type: 'remote', url: 'https://other.example.com' } } } }));
  connectOpenCode(file, 'https://runtime.example.com', { tokenEnv: 'OSA_RUNTIME_TOKEN' });
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(data.keep, true);
  assert.equal(data.mcp.servers.other.url, 'https://other.example.com');
  assert.equal(data.mcp.servers.osa.type, 'remote');
  assert.equal(data.mcp.servers.osa.url, 'https://runtime.example.com');
  assert.equal(data.mcp.servers.osa.oauth, false);
  assert.equal(data.mcp.servers.osa.headers.Authorization, 'Bearer {env:OSA_RUNTIME_TOKEN}');
  disconnectOpenCode(file);
  const after = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(after.mcp.servers.other.url, 'https://other.example.com');
  assert.equal(after.mcp.servers.osa, undefined);
});

test('OpenCode leaves OAuth enabled by default by omitting oauth=false', () => {
  const root = sandbox();
  const file = path.join(root, 'opencode.json');
  connectOpenCode(file, 'https://runtime.example.com');
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(data.mcp.servers.osa.type, 'remote');
  assert.equal(data.mcp.servers.osa.oauth, undefined);
  assert.equal(data.mcp.servers.osa.headers, undefined);
});

test('Codex managed block is replaceable and removable without touching user TOML', () => {
  const root = sandbox();
  const file = path.join(root, 'config.toml');
  fs.writeFileSync(file, 'model = "gpt"\n');
  connectCodex(file, 'https://one.example.com');
  connectCodex(file, 'https://two.example.com', { tokenEnv: 'OSA_RUNTIME_TOKEN' });
  const data = fs.readFileSync(file, 'utf8');
  assert.match(data, /model = "gpt"/);
  assert.doesNotMatch(data, /one\.example/);
  assert.match(data, /two\.example/);
  assert.match(data, /bearer_token_env_var/);
  disconnectCodex(file);
  assert.equal(fs.readFileSync(file, 'utf8'), 'model = "gpt"\n');
});

test('status inspection finds configured clients without claiming behavioral proof', () => {
  const root = sandbox();
  const cwd = path.join(root, 'project');
  const home = path.join(root, 'home');
  fs.mkdirSync(cwd, { recursive: true });
  const paths = pathsFor(cwd, home);
  connectJson(paths.claude, 'https://runtime.example.com', { client: 'claude' });
  connectCodex(paths.codex, 'https://runtime.example.com');
  connectOpenCode(paths.opencode, 'https://runtime.example.com');
  const state = inspect(paths);
  assert.equal(state.claude.configured, true);
  assert.equal(state.codex.configured, true);
  assert.equal(state.opencode.configured, true);
  assert.equal(state.cursor.configured, false);
  assert.equal(state.claude.behavioral_integration_verified, false);
  assert.equal(state.codex.behavioral_integration_verified, false);
  assert.equal(state.opencode.behavioral_integration_verified, false);
});
