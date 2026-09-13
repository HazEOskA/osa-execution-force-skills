import { timingSafeEqual } from 'crypto';
import type { NextApiRequest, NextApiResponse } from 'next';
import {
  bridgeGodmodeToRuntime,
  RuntimeBridgeError,
  type GodmodeRuntimeBridgeInput,
} from '../../../lib/runtime-bridge';

function authorized(req: NextApiRequest, expected: string): boolean {
  const authorization = req.headers.authorization ?? '';
  if (!authorization.startsWith('Bearer ')) return false;
  const supplied = authorization.slice(7).trim();
  const left = Buffer.from(supplied);
  const right = Buffer.from(expected);
  return left.length === right.length && timingSafeEqual(left, right);
}

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Użyj POST.' });
  }

  const entryApiKey = (process.env.OSA_EXECUTE_API_KEY ?? '').trim();
  if (!entryApiKey) {
    return res.status(503).json({ error: 'OSA_EXECUTE_API_KEY nie jest skonfigurowany.' });
  }
  if (!authorized(req, entryApiKey)) {
    return res.status(401).json({ error: 'Brak autoryzacji.' });
  }

  const body = req.body as GodmodeRuntimeBridgeInput;
  if (!body || typeof body.query !== 'string' || body.query.trim().length === 0) {
    return res.status(400).json({ error: 'Pole "query" wymagane.' });
  }
  if (body.mode !== undefined && body.mode !== 'resolve' && body.mode !== 'run') {
    return res.status(400).json({ error: 'Pole "mode" musi być "resolve" albo "run".' });
  }

  try {
    const result = await bridgeGodmodeToRuntime(body, {
      runtimeBaseUrl: process.env.OSA_RUNTIME_URL ?? '',
      runtimeApiKey: process.env.OSA_RUNTIME_API_KEY ?? '',
    });
    return res.status(body.mode === 'run' ? 201 : 200).json(result);
  } catch (error) {
    if (error instanceof RuntimeBridgeError) {
      return res.status(error.status).json({
        error: error.message,
        details: error.details,
      });
    }
    return res.status(500).json({ error: 'Błąd bridge OSA-EXECUTE -> RuntimeV2.' });
  }
}
