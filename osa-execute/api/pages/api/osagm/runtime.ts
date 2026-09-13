import type { NextApiRequest, NextApiResponse } from 'next';
import { osagmRuntime, OsagmQuery } from '../../../../runtime';
export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method !== 'POST') return res.status(405).json({ error: 'Użyj POST.' });
  const API_KEY = process.env.NEXT_PUBLIC_API_KEY;
  if (API_KEY && !req.headers.authorization?.startsWith('Bearer ' + API_KEY)) {
    return res.status(401).json({ error: 'Brak autoryzacji.' });
  }
  try {
    const body: OsagmQuery = req.body;
    if (!body.query) return res.status(400).json({ error: 'Pole "query" wymagane.' });
    const response = osagmRuntime(body);
    return res.status(200).json(response);
  } catch (error) {
    return res.status(500).json({ error: 'Błąd serwera.' });
  }
}
