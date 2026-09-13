import { osagmRuntime, type OsagmQuery, type OsagmResponse } from '../../runtime';

export type RuntimeBridgeMode = 'resolve' | 'run';

export interface RuntimeContextInput {
  constraints?: string[];
  requirements?: string[];
  decisions?: string[];
  known_facts?: Record<string, unknown>;
  repository?: string;
  branch?: string;
  commit_sha?: string;
  budget?: Record<string, unknown>;
}

export interface GodmodeRuntimeBridgeInput extends OsagmQuery {
  goal?: string;
  runtime_context?: RuntimeContextInput;
  environment?: string;
  requested_operation?: string;
  approvals?: unknown[];
  mode?: RuntimeBridgeMode;
}

export interface RuntimeBridgeConfig {
  runtimeBaseUrl: string;
  runtimeApiKey: string;
  fetchImpl?: typeof fetch;
}

export class RuntimeBridgeError extends Error {
  readonly status: number;
  readonly details: unknown;

  constructor(message: string, status: number, details: unknown) {
    super(message);
    this.name = 'RuntimeBridgeError';
    this.status = status;
    this.details = details;
  }
}

function normalizeBaseUrl(value: string): string {
  return value.trim().replace(/\/+$/, '');
}

function policySnapshot(godmode: OsagmResponse): Record<string, unknown> {
  return {
    card_id: godmode.card.id,
    domain: godmode.card.domena,
    name: godmode.card.nazwa,
    risk: godmode.card.ryzyko,
    minimum_evidence: godmode.card.minimalnyDowod,
    evidence_state: godmode.drabinaDowodow,
    source: 'OSA-EXECUTE-v3',
  };
}

export function buildRuntimePayload(
  input: GodmodeRuntimeBridgeInput,
  godmode: OsagmResponse,
): Record<string, unknown> {
  const sourceContext = input.runtime_context ?? {};
  const card = godmode.card;

  const constraints = [
    ...(sourceContext.constraints ?? []),
    ...card.twarde.map((rule) => `[GODMODE ${card.id}] ${rule}`),
    ...card.nie.map((rule) => `[GODMODE ${card.id} DO_NOT] ${rule}`),
  ];
  const requirements = [
    ...(sourceContext.requirements ?? []),
    `[GODMODE ${card.id} EVIDENCE] ${card.minimalnyDowod}`,
  ];

  const context: Record<string, unknown> = {
    constraints,
    requirements,
    decisions: sourceContext.decisions ?? [],
    known_facts: {
      ...(sourceContext.known_facts ?? {}),
      godmode_policy: policySnapshot(godmode),
    },
  };

  if (sourceContext.repository !== undefined) context.repository = sourceContext.repository;
  if (sourceContext.branch !== undefined) context.branch = sourceContext.branch;
  if (sourceContext.commit_sha !== undefined) context.commit_sha = sourceContext.commit_sha;
  if (sourceContext.budget !== undefined) context.budget = sourceContext.budget;

  const payload: Record<string, unknown> = {
    task: input.query,
    goal: input.goal ?? input.query,
    context,
    environment: input.environment ?? 'development',
  };

  if (input.requested_operation !== undefined) {
    payload.requested_operation = input.requested_operation;
  }
  if ((input.mode ?? 'resolve') === 'run') {
    payload.approvals = input.approvals ?? [];
  }

  return payload;
}

async function decodeResponse(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { raw: text };
  }
}

export async function bridgeGodmodeToRuntime(
  input: GodmodeRuntimeBridgeInput,
  config: RuntimeBridgeConfig,
): Promise<Record<string, unknown>> {
  const runtimeBaseUrl = normalizeBaseUrl(config.runtimeBaseUrl);
  const runtimeApiKey = config.runtimeApiKey.trim();
  if (!runtimeBaseUrl) {
    throw new RuntimeBridgeError('OSA_RUNTIME_URL is not configured', 503, null);
  }
  if (!runtimeApiKey) {
    throw new RuntimeBridgeError('OSA_RUNTIME_API_KEY is not configured', 503, null);
  }

  const mode = input.mode ?? 'resolve';
  const godmode = osagmRuntime({
    query: input.query,
    context: input.context,
    options: input.options,
  });
  const runtimePayload = buildRuntimePayload(input, godmode);
  const endpoint = mode === 'run' ? '/api/v2/missions/run' : '/api/v2/skills/resolve';
  const fetchImpl = config.fetchImpl ?? fetch;

  let response: Response;
  try {
    response = await fetchImpl(`${runtimeBaseUrl}${endpoint}`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${runtimeApiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(runtimePayload),
    });
  } catch (error) {
    throw new RuntimeBridgeError(
      `RuntimeV2 transport failed: ${error instanceof Error ? error.message : String(error)}`,
      502,
      null,
    );
  }

  const runtimeResult = await decodeResponse(response);
  if (!response.ok) {
    throw new RuntimeBridgeError(
      `RuntimeV2 returned HTTP ${response.status}`,
      502,
      runtimeResult,
    );
  }

  return {
    bridge_status: 'FORWARDED',
    mode,
    flow: 'INTENT -> GODMODE_POLICY -> RUNTIME_V2',
    godmode,
    policy_injection: {
      card_id: godmode.card.id,
      constraints_added: godmode.card.twarde.length + godmode.card.nie.length,
      evidence_requirement: godmode.card.minimalnyDowod,
    },
    runtime: runtimeResult,
  };
}
