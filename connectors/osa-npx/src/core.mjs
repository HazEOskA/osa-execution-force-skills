import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const SERVER_NAME = 'osa';
export const DEFAULT_ENV_URL = 'OSA_RUNTIME_URL';
export const TOKEN_ENV = 'OSA_RUNTIME_TOKEN';

export function homeDir(env = process.env) {
  return env.OSA_HOME ? path.resolve(env.OSA_HOME) : os.homedir();
}

export function pathsFor(cwd = process.cwd(), home = homeDir()) {
  return {
    claude: path.join(cwd, '.mcp.json'),
    cursor: path.join(cwd, '.cursor', 'mcp.json'),
    gemini: path.join(home, '.gemini', 'settings.json'),
    codex: path.join(home, '.codex', 'config.toml'),
    opencode: path.join(home, '.config', 'opencode', 'opencode.json'),
  };
}

export function detectClients(paths, fsImpl = fs) {
  const detected = [];
  if (fsImpl.existsSync(path.join(path.dirname(paths.claude), '.claude')) || fsImpl.existsSync(paths.claude)) detected.push('claude');
  if (fsImpl.existsSync(path.dirname(paths.cursor)) || fsImpl.existsSync(paths.cursor)) detected.push('cursor');
  if (fsImpl.existsSync(path.dirname(paths.gemini)) || fsImpl.existsSync(paths.gemini)) detected.push('gemini');
  if (fsImpl.existsSync(path.dirname(paths.codex)) || fsImpl.existsSync(paths.codex)) detected.push('codex');
  if (fsImpl.existsSync(path.dirname(paths.opencode)) || fsImpl.existsSync(paths.opencode)) detected.push('opencode');
  return detected;
}

export function normalizeUrl(value) {
  if (!value) throw new Error(`Brak URL runtime. Użyj --url albo ${DEFAULT_ENV_URL}.`);
  let url;
  try { url = new URL(value); } catch { throw new Error('Niepoprawny URL runtime.'); }
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Runtime musi używać HTTP/HTTPS.');
  url.hash = '';
  return url.toString().replace(/\/$/, '');
}

function readJson(file, fsImpl = fs) {
  if (!fsImpl.existsSync(file)) return {};
  const raw = fsImpl.readFileSync(file, 'utf8');
  return raw.trim() ? JSON.parse(raw) : {};
}

function atomicWrite(file, content, fsImpl = fs) {
  fsImpl.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.osa.tmp`;
  fsImpl.writeFileSync(tmp, content, { encoding: 'utf8', mode: 0o600 });
  fsImpl.renameSync(tmp, file);
}

function backup(file, fsImpl = fs) {
  if (!fsImpl.existsSync(file)) return null;
  const target = `${file}.osa.bak`;
  fsImpl.copyFileSync(file, target);
  return target;
}

export function authHeaderReference(client, tokenEnv) {
  if (!tokenEnv) return null;
  if (client === 'cursor') return `Bearer \${env:${tokenEnv}}`;
  if (client === 'opencode') return `Bearer {env:${tokenEnv}}`;
  if (client === 'claude' || client === 'gemini') return `Bearer \${${tokenEnv}}`;
  throw new Error(`Brak zweryfikowanej składni token-env dla hosta: ${client}`);
}

export function jsonServer(url, tokenEnv = null, client = 'generic') {
  const server = { type: 'http', url };
  if (tokenEnv) server.headers = { Authorization: authHeaderReference(client, tokenEnv) };
  return server;
}

export function connectJson(file, url, { client, tokenEnv = null, fsImpl = fs } = {}) {
  const data = readJson(file, fsImpl);
  const next = { ...data, mcpServers: { ...(data.mcpServers || {}) } };
  next.mcpServers[SERVER_NAME] = jsonServer(url, tokenEnv, client);
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, `${JSON.stringify(next, null, 2)}\n`, fsImpl);
  return {
    client,
    path: file,
    backup: backupPath,
    result: 'PASS',
    integration_level: 'HOST_CONFIGURATION_WRITTEN',
    behavioral_integration_verified: false,
  };
}

export function disconnectJson(file, { client, fsImpl = fs } = {}) {
  if (!fsImpl.existsSync(file)) return { client, path: file, result: 'ABSENT' };
  const data = readJson(file, fsImpl);
  if (!data.mcpServers || !Object.hasOwn(data.mcpServers, SERVER_NAME)) return { client, path: file, result: 'ABSENT' };
  const next = { ...data, mcpServers: { ...data.mcpServers } };
  delete next.mcpServers[SERVER_NAME];
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, `${JSON.stringify(next, null, 2)}\n`, fsImpl);
  return { client, path: file, backup: backupPath, result: 'PASS' };
}

export function connectOpenCode(file, url, { tokenEnv = null, fsImpl = fs } = {}) {
  const data = readJson(file, fsImpl);
  const next = { ...data, mcp: { ...(data.mcp || {}), servers: { ...(data.mcp?.servers || {}) } } };
  const server = { type: 'remote', url };
  if (tokenEnv) {
    server.oauth = false;
    server.headers = { Authorization: authHeaderReference('opencode', tokenEnv) };
  }
  next.mcp.servers[SERVER_NAME] = server;
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, `${JSON.stringify(next, null, 2)}\n`, fsImpl);
  return {
    client: 'opencode',
    path: file,
    backup: backupPath,
    result: 'PASS',
    integration_level: 'HOST_CONFIGURATION_WRITTEN',
    behavioral_integration_verified: false,
  };
}

export function disconnectOpenCode(file, { fsImpl = fs } = {}) {
  if (!fsImpl.existsSync(file)) return { client: 'opencode', path: file, result: 'ABSENT' };
  const data = readJson(file, fsImpl);
  if (!data.mcp?.servers || !Object.hasOwn(data.mcp.servers, SERVER_NAME)) return { client: 'opencode', path: file, result: 'ABSENT' };
  const next = { ...data, mcp: { ...data.mcp, servers: { ...data.mcp.servers } } };
  delete next.mcp.servers[SERVER_NAME];
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, `${JSON.stringify(next, null, 2)}\n`, fsImpl);
  return { client: 'opencode', path: file, backup: backupPath, result: 'PASS' };
}

const CODEX_BEGIN = '# >>> OSA EXECUTION FORCE managed';
const CODEX_END = '# <<< OSA EXECUTION FORCE managed';

function codexBlock(url, tokenEnv = null) {
  const lines = [CODEX_BEGIN, '[mcp_servers.osa]', `url = ${JSON.stringify(url)}`];
  if (tokenEnv) lines.push(`bearer_token_env_var = ${JSON.stringify(tokenEnv)}`);
  lines.push(CODEX_END);
  return lines.join('\n');
}

export function connectCodex(file, url, { tokenEnv = null, fsImpl = fs } = {}) {
  const current = fsImpl.existsSync(file) ? fsImpl.readFileSync(file, 'utf8') : '';
  const pattern = new RegExp(`${escapeRegExp(CODEX_BEGIN)}[\\s\\S]*?${escapeRegExp(CODEX_END)}\\n?`, 'm');
  const cleaned = current.replace(pattern, '').replace(/\s+$/, '');
  const next = `${cleaned}${cleaned ? '\n\n' : ''}${codexBlock(url, tokenEnv)}\n`;
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, next, fsImpl);
  return {
    client: 'codex',
    path: file,
    backup: backupPath,
    result: 'PASS',
    integration_level: 'HOST_CONFIGURATION_WRITTEN',
    behavioral_integration_verified: false,
    compatibility_note: 'Remote HTTP MCP wymaga wersji Codex, która poprawnie obsługuje url w mcp_servers.',
  };
}

export function disconnectCodex(file, { fsImpl = fs } = {}) {
  if (!fsImpl.existsSync(file)) return { client: 'codex', path: file, result: 'ABSENT' };
  const current = fsImpl.readFileSync(file, 'utf8');
  const pattern = new RegExp(`${escapeRegExp(CODEX_BEGIN)}[\\s\\S]*?${escapeRegExp(CODEX_END)}\\n?`, 'm');
  if (!pattern.test(current)) return { client: 'codex', path: file, result: 'ABSENT' };
  const backupPath = backup(file, fsImpl);
  atomicWrite(file, current.replace(pattern, '').replace(/\s+$/, '') + '\n', fsImpl);
  return { client: 'codex', path: file, backup: backupPath, result: 'PASS' };
}

function escapeRegExp(value) { return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

export function inspect(paths, fsImpl = fs) {
  const result = {};
  for (const client of ['claude', 'cursor', 'gemini']) {
    try {
      const data = readJson(paths[client], fsImpl);
      result[client] = {
        configured: Boolean(data?.mcpServers?.[SERVER_NAME]),
        path: paths[client],
        behavioral_integration_verified: false,
      };
    } catch (error) {
      result[client] = { configured: false, path: paths[client], error: error.message };
    }
  }
  try {
    const data = readJson(paths.opencode, fsImpl);
    result.opencode = {
      configured: Boolean(data?.mcp?.servers?.[SERVER_NAME]),
      path: paths.opencode,
      behavioral_integration_verified: false,
    };
  } catch (error) {
    result.opencode = { configured: false, path: paths.opencode, error: error.message };
  }
  const codex = fsImpl.existsSync(paths.codex) ? fsImpl.readFileSync(paths.codex, 'utf8') : '';
  result.codex = {
    configured: codex.includes(CODEX_BEGIN) && codex.includes(CODEX_END),
    path: paths.codex,
    behavioral_integration_verified: false,
  };
  return result;
}
