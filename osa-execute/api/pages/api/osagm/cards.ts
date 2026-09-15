import type { NextApiRequest, NextApiResponse } from 'next';
import { ALL_CARDS, getCardsByDomain } from '../../../../runtime';
export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method !== 'GET') return res.status(405).json({ error: 'Użyj GET.' });
  const API_KEY = process.env.NEXT_PUBLIC_API_KEY;
  if (API_KEY && !req.headers.authorization?.startsWith('Bearer ' + API_KEY)) {
    return res.status(401).json({ error: 'Brak autoryzacji.' });
  }
  try {
    const { domain } = req.query;
    let cards = ALL_CARDS;
    if (domain) {
      const filtered = getCardsByDomain(domain as any);
      if (filtered.length === 0) return res.status(404).json({ error: `Domena "${domain}" nie istnieje.` });
      cards = filtered;
    }
    return res.status(200).json(cards);
  } catch {
    return res.status(500).json({ error: 'Błąd serwera.' });
  }
}
