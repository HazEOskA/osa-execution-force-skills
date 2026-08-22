#!/usr/bin/env node
import process from 'node:process';
import {
  DEFAULT_ENV_URL, TOKEN_ENV, connectCodex, connectJson, connectOpenCode, detectClients,
  disconnectCodex, disconnectJson, disconnectOpenCode, inspect, normalizeUrl, pathsFor,
} from '../src/core.mjs';

function parse(argv) {
  const out = { command: argv[0] || 'doctor', clients: [], url: null, tokenEnv: null, json: false };
  for (let i = 1; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--url') out.url = argv[++i];
    else if (arg === '--client') out.clients.push(...String(argv[++i]).split(',').map(v => v.trim()).filter(Boolean));
    else if (arg === '--token-env') out.tokenEnv = argv[++i] || TOKEN_ENV;
    else if (arg === '--json') out.json = true;
    else if (arg === '--help' || arg === '-h') out.command = 'help';
    else throw new Error(`Nieznany argument: ${arg}`);
  }
  return out;
}

function help() {
  return `OSA Execution Force NPX Connector v0.1\n\nUsage:\n  npx @osatech/osa connect --url https://runtime.example.com --client all\n  npx @osatech/osa connect --url https://runtime.example.com --client opencode\n  npx @osatech/osa status\n  npx @osatech/osa doctor\n  npx @osatech/osa disconnect --client all\n\nOptions:\n  --client claude,cursor,gemini,codex,opencode | all\n  --url URL            albo ${DEFAULT_ENV_URL}\n  --token-env NAME     opcjonalny Bearer fallback; domyślnie OAuth MCP\n  --json               JSON-only output\n`;
}

async function runtimeEvidence(url) {
  if (!url) return { state: 'UNKNOWN', reason: `brak ${DEFAULT_ENV_URL}/--url` };
  const candidates = [`${url}/.well-known/oauth-protected-resource`, `${url}/health`, url];
  for (const candidate of candidates) {
    try {
      const response = await fetch(candidate, { method: 'GET', redirect: 'manual', signal: AbortSignal.timeout(5000) });
      if (response.status < 500) return { state: 'REACHABLE', url: candidate, status: response.status };
    } catch {}
  }
  return { state: 'UNKNOWN', reason: 'brak potwierdzonej odpowiedzi HTTP' };
}

function resolveClients(args, paths) {
  if (args.clients.includes('all')) return ['claude', 'cursor', 'gemini', 'codex', 'opencode'];
  if (args.clients.length) return [...new Set(args.clients)];
  const detected = detectClients(paths);
  if (!detected.length) throw new Error('Nie wykryto hosta. Użyj --client all albo --client <nazwa>.');
  return detected;
}

async function main() {
  const args = parse(process.argv.slice(2));
  if (args.command === 'help') { console.log(help()); return; }
  const paths = pathsFor();
  if (args.command === 'doctor') {
    const url = args.url || process.env[DEFAULT_ENV_URL] || null;
    console.log(JSON.stringify({ result: 'PASS', node: process.version, detected: detectClients(paths), runtime: await runtimeEvidence(url), paths }, null, 2));
    return;
  }
  if (args.command === 'status') {
    const url = args.url || process.env[DEFAULT_ENV_URL] || null;
    console.log(JSON.stringify({ result: 'PASS', clients: inspect(paths), runtime: await runtimeEvidence(url) }, null, 2));
    return;
  }
  if (!['connect', 'disconnect'].includes(args.command)) throw new Error(`Nieobsługiwana komenda: ${args.command}`);
  const clients = resolveClients(args, paths);
  const allowed = new Set(['claude', 'cursor', 'gemini', 'codex', 'opencode']);
  for (const client of clients) if (!allowed.has(client)) throw new Error(`Nieobsługiwany host: ${client}`);
  const reports = [];
  if (args.command === 'connect') {
    const url = normalizeUrl(args.url || process.env[DEFAULT_ENV_URL]);
    for (const client of clients) {
      if (client === 'codex') reports.push(connectCodex(paths.codex, url, { tokenEnv: args.tokenEnv }));
      else if (client === 'opencode') reports.push(connectOpenCode(paths.opencode, url, { tokenEnv: args.tokenEnv }));
      else reports.push(connectJson(paths[client], url, { client, tokenEnv: args.tokenEnv }));
    }
    console.log(JSON.stringify({ result: 'PASS', action: 'connect', runtime: await runtimeEvidence(url), reports }, null, 2));
  } else {
    for (const client of clients) {
      if (client === 'codex') reports.push(disconnectCodex(paths.codex));
      else if (client === 'opencode') reports.push(disconnectOpenCode(paths.opencode));
      else reports.push(disconnectJson(paths[client], { client }));
    }
    console.log(JSON.stringify({ result: 'PASS', action: 'disconnect', reports }, null, 2));
  }
}

main().catch(error => {
  console.error(JSON.stringify({ result: 'FAIL', error: error.message }));
  process.exitCode = 1;
});
