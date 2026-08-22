import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { connectCodex, connectJson, disconnectCodex, disconnectJson, inspect, normalizeUrl, pathsFor } from '../src/core.mjs';

function sandbox() { return fs.mkdtempSync(path.join(os.tmpdir(), 'osa-npx-')); }

test('normalizeUrl accepts https and strips trailing slash', () => {
  assert.equal(normalizeUrl('https://runtime.example.com/'), 'https://runtime.example.com');
  assert.throws(() => normalizeUrl('file:///tmp/x'));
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

test('status inspection finds configured clients', () => {
  const root = sandbox();
  const cwd = path.join(root, 'project');
  const home = path.join(root, 'home');
  fs.mkdirSync(cwd, { recursive: true });
  const paths = pathsFor(cwd, home);
  connectJson(paths.claude, 'https://runtime.example.com', { client: 'claude' });
  connectCodex(paths.codex, 'https://runtime.example.com');
  const state = inspect(paths);
  assert.equal(state.claude.configured, true);
  assert.equal(state.codex.configured, true);
  assert.equal(state.cursor.configured, false);
});
