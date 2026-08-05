import { createHash } from 'crypto';

import { error, json, router } from '@appdeploy/sdk';
import { parse } from 'yaml';

const OWNER = 'HazEOskA';
const REPOSITORY = 'osa-execution-force-skills';
const SOURCE_REF = 'main';
const GATEWAY_VERSION = '1.0.0';
const MAX_INTENT_LENGTH = 2000;
const GITHUB_HEADERS = {
  Accept: 'application/vnd.github+json',
  'User-Agent': 'osa-execution-force-gateway',
};

type RegistrySkill = {
  id: string;
  permission: string;
  tools: string[];
  forbidden: string[];
  rollback: string[];
};

type RegistryDocument = {
  version: string | number;
  skills: RegistrySkill[];
};

type LoadedRegistry = {
  sourceCommitSha: string;
  registrySha256: string;
  registryVersion: string;
  skills: RegistrySkill[];
};

type ScoredSkill = RegistrySkill & {
  score: number;
  matchedTerms: string[];
};

const INTENT_ALIASES: Record<string, string[]> = {
  'god-layer.mission-command': ['misja', 'mission', 'wykonaj zadanie', 'execution command', 'koordynuj wykonanie'],
  'systems.architecture': ['architektura', 'architecture', 'system design', 'topologia', 'komponenty systemu'],
  'distributed-systems.design': ['distributed system', 'system rozproszony', 'kolejka', 'consistency', 'event driven'],
  'backend.platform-engineering': ['backend', 'api', 'fastapi', 'server', 'endpoint', 'platform engineering'],
  'frontend.system-engineering': ['frontend', 'ui', 'ux', 'react', 'nextjs', 'css', 'interfejs'],
  'database.data-architecture': ['database', 'baza danych', 'sql', 'postgres', 'schema', 'model danych'],
  'security.application-defense': ['security', 'bezpieczenstwo', 'auth', 'vulnerability', 'cve', 'threat model'],
  'sre.reliability-engineering': ['sre', 'reliability', 'niezawodnosc', 'uptime', 'health check', 'recovery'],
  'incident.command': ['incident', 'awaria', 'outage', 'sev1', 'emergency', 'incydent'],
  'git.source-of-truth': ['git', 'branch', 'commit', 'repo', 'repository', 'source of truth', 'drift'],
  'ci.quality-gates': ['ci', 'github actions', 'pipeline', 'quality gate', 'lint', 'coverage'],
  'release.preview': ['preview', 'staging', 'deploy preview', 'vercel preview', 'wersja testowa'],
  'release.production': ['production deploy', 'deploy prod', 'wdrozenie produkcyjne', 'release production'],
  'testing.strategy': ['test', 'pytest', 'e2e', 'unit test', 'integration test', 'strategia testow'],
  'audit.anti-shortcut': ['audit', 'audyt', 'verify', 'walidacja', 'evidence', 'anti shortcut', 'forensic'],
  'prompt.contract-engineering': ['prompt', 'instrukcja', 'contract', 'kontrakt promptu', 'system prompt'],
  'model.reasoning-router': ['model router', 'reasoning', 'routing modelu', 'budzet rozumowania', 'wybor modelu'],
  'agents.orchestration': ['agent', 'agenci', 'multi agent', 'orchestration', 'orkiestracja agentow'],
  'agents.sandbox-execution': ['sandbox', 'shell', 'izolowane wykonanie', 'isolated execution', 'worker'],
  'tools.capability-broker': ['skill', 'skills', 'narzedzie', 'tool', 'capability', 'broker', 'integracja', 'connection', 'bridge'],
  'observability.execution-tracing': ['observability', 'trace', 'tracing', 'telemetry', 'logi', 'execution id'],
  'cost.token-governance': ['token', 'koszt', 'cost', 'budget', 'limit modelu', 'governance'],
  'legacy.codebase-cartography': ['legacy', 'codebase', 'mapowanie repo', 'cartography', 'stary kod'],
  'migration.zero-downtime': ['migration', 'migracja', 'zero downtime', 'bez przestoju', 'database migration'],
  'product.execution-design': ['product', 'produkt', 'feature map', 'roadmap', 'specyfikacja', 'prd'],
  'documentation.operational-truth': ['docs', 'documentation', 'dokumentacja', 'runbook', 'operational truth'],
  'professional.handover': ['handover', 'przekazanie', 'changelog', 'podsumowanie zmian', 'raport koncowy'],
};

function normalize(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function sha256(value: string): string {
  return createHash('sha256').update(value, 'utf8').digest('hex');
}

async function fetchJson(url: string): Promise<unknown> {
  const response = await fetch(url, { headers: GITHUB_HEADERS });
  if (!response.ok) {
    throw new Error(`GitHub API ${response.status} for ${url}`);
  }
  return response.json();
}

async function sourceCommitSha(): Promise<string> {
  const payload = (await fetchJson(
    `https://api.github.com/repos/${OWNER}/${REPOSITORY}/commits/${SOURCE_REF}`,
  )) as { sha?: unknown };
  if (typeof payload.sha !== 'string' || !/^[0-9a-f]{40}$/.test(payload.sha)) {
    throw new Error('GitHub nie zwrocil poprawnego SHA dla main');
  }
  return payload.sha;
}

function rawUrl(path: string, commitSha: string): string {
  const encodedPath = path.split('/').map(encodeURIComponent).join('/');
  return `https://raw.githubusercontent.com/${OWNER}/${REPOSITORY}/${commitSha}/${encodedPath}`;
}

async function fetchRaw(path: string, commitSha: string): Promise<string> {
  const response = await fetch(rawUrl(path, commitSha), {
    headers: { 'User-Agent': GITHUB_HEADERS['User-Agent'] },
  });
  if (!response.ok) {
    throw new Error(`GitHub raw ${response.status} for ${path}`);
  }
  return response.text();
}

function validateRegistry(value: unknown): RegistryDocument {
  if (!value || typeof value !== 'object') {
    throw new Error('Registry nie jest obiektem');
  }
  const document = value as { version?: unknown; skills?: unknown };
  if (!Array.isArray(document.skills)) {
    throw new Error('Registry nie zawiera listy skills');
  }
  const skills = document.skills.map((item) => {
    if (!item || typeof item !== 'object') {
      throw new Error('Niepoprawny wpis skilla');
    }
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.id !== 'string' || !/^[a-z0-9]+(?:[.-][a-z0-9]+)*$/.test(candidate.id)) {
      throw new Error('Niepoprawne ID skilla w registry');
    }
    const list = (name: string): string[] => {
      const current = candidate[name];
      if (!Array.isArray(current) || current.some((entry) => typeof entry !== 'string')) {
        throw new Error(`Niepoprawne pole ${name} dla ${candidate.id}`);
      }
      return current as string[];
    };
    return {
      id: candidate.id,
      permission: typeof candidate.permission === 'string' ? candidate.permission : 'UNKNOWN',
      tools: list('tools'),
      forbidden: list('forbidden'),
      rollback: list('rollback'),
    };
  });
  if (new Set(skills.map((skill) => skill.id)).size !== skills.length) {
    throw new Error('Registry zawiera zduplikowane ID skills');
  }
  return {
    version: typeof document.version === 'string' || typeof document.version === 'number' ? document.version : 'UNKNOWN',
    skills,
  };
}

async function loadRegistry(): Promise<LoadedRegistry> {
  const commitSha = await sourceCommitSha();
  const registryText = await fetchRaw('registry/skills.registry.yaml', commitSha);
  const parsed = validateRegistry(parse(registryText));
  return {
    sourceCommitSha: commitSha,
    registrySha256: sha256(registryText),
    registryVersion: String(parsed.version),
    skills: parsed.skills,
  };
}

function scoreSkill(intent: string, skill: RegistrySkill): ScoredSkill {
  const normalizedIntent = normalize(intent);
  const intentTokens = new Set(normalizedIntent.split(' ').filter(Boolean));
  const matchedTerms = new Set<string>();
  let score = 0;
  const idPhrase = normalize(skill.id.replace(/[.-]/g, ' '));
  if (idPhrase && normalizedIntent.includes(idPhrase)) {
    score += 20;
    matchedTerms.add(skill.id);
  }
  for (const token of idPhrase.split(' ').filter((item) => item.length > 2)) {
    if (intentTokens.has(token)) {
      score += 3;
      matchedTerms.add(token);
    }
  }
  for (const alias of INTENT_ALIASES[skill.id] ?? []) {
    const normalizedAlias = normalize(alias);
    const aliasTokens = normalizedAlias.split(' ').filter(Boolean);
    if (normalizedAlias && normalizedIntent.includes(normalizedAlias)) {
      score += 8 + aliasTokens.length;
      matchedTerms.add(alias);
      continue;
    }
    const overlaps = aliasTokens.filter((token) => token.length > 2 && intentTokens.has(token));
    if (overlaps.length > 0) {
      score += overlaps.length * 2;
      overlaps.forEach((token) => matchedTerms.add(token));
    }
  }
  for (const tool of skill.tools) {
    for (const token of normalize(tool).split(' ').filter((item) => item.length > 3)) {
      if (intentTokens.has(token)) {
        score += 1;
        matchedTerms.add(token);
      }
    }
  }
  return { ...skill, score, matchedTerms: [...matchedTerms].sort() };
}

function resolveIntent(intent: string, registry: LoadedRegistry) {
  const ranked = registry.skills
    .map((skill) => scoreSkill(intent, skill))
    .sort((left, right) => right.score - left.score || left.id.localeCompare(right.id));
  const best = ranked[0];
  const fallback = registry.skills.find((skill) => skill.id === 'god-layer.mission-command');
  if (!best || !fallback) {
    throw new Error('Registry nie zawiera wymaganych skillsow routera');
  }
  const selected = best.score >= 5 ? best : { ...fallback, score: 0, matchedTerms: [] };
  return {
    status: best.score >= 5 ? 'RESOLVED' : 'FALLBACK_UNKNOWN',
    validation: 'PASS',
    selectedSkill: {
      id: selected.id,
      permission: selected.permission,
      tools: selected.tools,
      forbidden: selected.forbidden,
      rollback: selected.rollback,
      score: selected.score,
      matchedTerms: selected.matchedTerms,
    },
    alternatives: ranked.slice(0, 3).map((skill) => ({
      id: skill.id,
      score: skill.score,
      matchedTerms: skill.matchedTerms,
    })),
    evidence: {
      sourceOfTruth: `${OWNER}/${REPOSITORY}`,
      sourceRef: SOURCE_REF,
      sourceCommitSha: registry.sourceCommitSha,
      registryPath: 'registry/skills.registry.yaml',
      registrySha256: registry.registrySha256,
      registryVersion: registry.registryVersion,
    },
  };
}

async function skillContract(skillId: string, registry: LoadedRegistry) {
  if (!/^[a-z0-9]+(?:[.-][a-z0-9]+)*$/.test(skillId)) {
    throw new Error('Niepoprawny identyfikator skilla');
  }
  const registrySkill = registry.skills.find((skill) => skill.id === skillId);
  if (!registrySkill) {
    throw new Error(`Nie znaleziono skilla ${skillId}`);
  }
  const skillPath = `skills/${skillId}/SKILL.md`;
  const manifestPath = `skills/${skillId}/manifest.yaml`;
  const [skillText, manifestText] = await Promise.all([
    fetchRaw(skillPath, registry.sourceCommitSha),
    fetchRaw(manifestPath, registry.sourceCommitSha),
  ]);
  return {
    status: 'VERIFIED_SOURCE_READ',
    validation: 'PASS',
    skill: registrySkill,
    contract: {
      path: skillPath,
      sha256: sha256(skillText),
      content: skillText,
    },
    manifest: {
      path: manifestPath,
      sha256: sha256(manifestText),
      content: manifestText,
    },
    evidence: {
      sourceOfTruth: `${OWNER}/${REPOSITORY}`,
      sourceRef: SOURCE_REF,
      sourceCommitSha: registry.sourceCommitSha,
      registrySha256: registry.registrySha256,
    },
  };
}

function openApiSchema(event: any) {
  const headers = (event?.headers ?? {}) as Record<string, string | undefined>;
  const host = headers.host ?? headers.Host;
  const protocol = headers['x-forwarded-proto'] ?? 'https';
  const server = host ? `${protocol}://${host}` : 'https://replace-after-deploy.invalid';
  return {
    openapi: '3.1.0',
    info: {
      title: 'OSA Execution Force Skill Gateway',
      version: GATEWAY_VERSION,
      description: 'Read-only gateway that resolves intent and loads canonical OSA skills from GitHub main with commit and SHA-256 evidence.',
    },
    servers: [{ url: server }],
    paths: {
      '/api/health': {
        get: {
          operationId: 'getOsaGatewayHealth',
          summary: 'Verify the OSA gateway and canonical source commit',
          responses: { '200': { description: 'Gateway status' } },
        },
      },
      '/api/resolve': {
        get: {
          operationId: 'resolveOsaSkill',
          summary: 'Resolve one canonical OSA skill for a user intent',
          description: 'Call this before engineering or execution work. Then call getOsaSkillContract with the selected skill ID.',
          parameters: [{ name: 'intent', in: 'query', required: true, schema: { type: 'string', minLength: 1, maxLength: MAX_INTENT_LENGTH } }],
          responses: { '200': { description: 'Selected skill and evidence' } },
        },
      },
      '/api/skills/{skillId}': {
        get: {
          operationId: 'getOsaSkillContract',
          summary: 'Load the exact canonical SKILL.md and manifest',
          parameters: [{ name: 'skillId', in: 'path', required: true, schema: { type: 'string' } }],
          responses: { '200': { description: 'Skill contract and evidence' } },
        },
      },
      '/api/skills': {
        get: {
          operationId: 'listOsaSkills',
          summary: 'List canonical OSA skills from main',
          responses: { '200': { description: 'Registry skills and evidence' } },
        },
      },
    },
  };
}

async function resolveRequest(intent: unknown) {
  if (typeof intent !== 'string' || intent.trim().length === 0) {
    return error('intent jest wymagany', 400);
  }
  if (intent.length > MAX_INTENT_LENGTH) {
    return error(`intent przekracza limit ${MAX_INTENT_LENGTH} znakow`, 400);
  }
  try {
    const registry = await loadRegistry();
    return json(resolveIntent(intent.trim(), registry));
  } catch (caught) {
    console.error('resolve_failed', caught);
    return error('Nie mozna rozstrzygnac skilla z kanonicznego repozytorium', 502);
  }
}

export const handler = router({
  'GET /api/_healthcheck': [async () => json({ message: 'Success' })],
  'GET /api/health': [async () => {
    try {
      const registry = await loadRegistry();
      return json({
        status: 'ok',
        mode: 'READ_ONLY',
        gatewayVersion: GATEWAY_VERSION,
        sourceOfTruth: `${OWNER}/${REPOSITORY}`,
        sourceRef: SOURCE_REF,
        sourceCommitSha: registry.sourceCommitSha,
        registryVersion: registry.registryVersion,
        registrySha256: registry.registrySha256,
        skillCount: registry.skills.length,
        validation: 'PASS',
      });
    } catch (caught) {
      console.error('health_failed', caught);
      return error('Kanoniczne registry jest niedostepne lub niepoprawne', 502);
    }
  }],
  'GET /api/skills': [async () => {
    try {
      const registry = await loadRegistry();
      return json({
        skills: registry.skills,
        evidence: {
          sourceOfTruth: `${OWNER}/${REPOSITORY}`,
          sourceRef: SOURCE_REF,
          sourceCommitSha: registry.sourceCommitSha,
          registrySha256: registry.registrySha256,
          registryVersion: registry.registryVersion,
        },
      });
    } catch (caught) {
      console.error('skills_list_failed', caught);
      return error('Nie mozna pobrac kanonicznego registry', 502);
    }
  }],
  'GET /api/resolve': [async ({ query }) => resolveRequest(query.intent)],
  'POST /api/resolve': [async ({ body }) => resolveRequest((body as { intent?: unknown } | null)?.intent)],
  'GET /api/skills/:skillId': [async ({ params }) => {
    try {
      const registry = await loadRegistry();
      return json(await skillContract(params.skillId, registry));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : 'Nieznany blad';
      if (message.startsWith('Nie znaleziono') || message.startsWith('Niepoprawny')) {
        return error(message, 404);
      }
      console.error('skill_contract_failed', caught);
      return error('Nie mozna pobrac kontraktu skilla z kanonicznego repozytorium', 502);
    }
  }],
  'GET /api/openapi.json': [async ({ event }) => json(openApiSchema(event))],
});
