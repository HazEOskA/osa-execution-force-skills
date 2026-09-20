import type { OsagmQuery, OsagmResponse } from './osagm-types';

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

export function policySnapshot(godmode: OsagmResponse): Record<string, unknown> {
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
