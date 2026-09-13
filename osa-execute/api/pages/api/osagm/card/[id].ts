import type { NextApiRequest, NextApiResponse } from 'next';
import { getCardById } from '../../../../../runtime';
export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method !== 'GET') return res.status(405).json({ error: 'Użyj GET.' });
  const API_KEY = process.env.NEXT_PUBLIC_API_KEY;
  if (API_KEY && !req.headers.authorization?.startsWith('Bearer ' + API_KEY)) {
    return res.status(401).json({ error: 'Brak autoryzacji.' });
  }
  const { id } = req.query;
  if (!id) return res.status(400).json({ error: 'ID wymagane.' });
  const card = getCardById(id as string);
  if (!card) return res.status(404).json({ error: `Karta "${id}" nie istnieje.` });
  return res.status(200).json(card);
}
