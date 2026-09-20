import {
  buildRuntimePayload,
  osagmRuntime,
  type GodmodeRuntimeBridgeInput,
  type RuntimeBridgeMode,
  type RuntimeContextInput,
} from '../../runtime';

export { buildRuntimePayload };
export type { GodmodeRuntimeBridgeInput, RuntimeBridgeMode, RuntimeContextInput };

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
