import { OsagmQuery, OsagmResponse, DrabinaDowodow } from './osagm-types';
import { ALL_CARDS, getCardById } from './osagm-cards';

function normalizeText(value: string): string {
  return value
    .toLowerCase()
    .replace(/ł/g, 'l')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9§+./-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function matchCard(query: string): { card: string; score: number }[] {
  const normalized = normalizeText(query);
  const matches: { card: string; score: number }[] = [];

  for (const card of ALL_CARDS) {
    let score = 0;
    const normalizedId = normalizeText(card.id);
    const normalizedTitle = normalizeText(card.nazwa);
    const normalizedWhen = normalizeText(card.gdy);

    if (normalized.includes(normalizedId)) score += 100;
    if (normalizedWhen && normalized.includes(normalizedWhen)) score += 40;
    if (normalizedTitle && normalized.includes(normalizedTitle)) score += 25;

    // `gdy` is source-authored as a compact list of trigger phrases. Matching each
    // phrase independently preserves the source text while allowing natural queries
    // such as "start roboty na istniejącym systemie" to route to A01.
    const triggerPhrases = card.gdy
      .split(/[;,\.]+/)
      .map(normalizeText)
      .filter((phrase) => phrase.length >= 4);

    for (const phrase of triggerPhrases) {
      if (normalized.includes(phrase)) {
        score += 10 + Math.min(10, phrase.split(' ').length);
      }
    }

    if (score > 0) matches.push({ card: card.id, score });
  }

  return matches.sort((a, b) => b.score - a.score || a.card.localeCompare(b.card));
}

function checkAntiDrift(verdict: string): { violation?: string; suggestion?: string } {
  const normalized = verdict.toLowerCase();
  if (/powinno\s+działać/.test(normalized)) {
    return { violation: 'Nigdy "powinno działać" (§0 Refleks 5)', suggestion: 'Użyj: "nieuruchomione" lub podaj dowód.' };
  }
  return {};
}

function hasArtifactContext(context: OsagmQuery['context']): boolean {
  if (!context) return false;
  const textArtifacts = [context.git_diff, context.logs, context.code, context.error];
  if (textArtifacts.some((value) => typeof value === 'string' && value.trim().length > 0)) return true;
  return Boolean(context.env && Object.keys(context.env).length > 0);
}

export function osagmRuntime(input: OsagmQuery): OsagmResponse {
  const { query, context } = input;
  const matchedCards = matchCard(query);
  if (matchedCards.length === 0) {
    return {
      query,
      card: { id: '§0', domena: 'Kontrakt', nazwa: '§0 KONTRAKT', gdy: 'Brak karty', twarde: ['Stosuj §0'], sprawdz: [], nie: [], wyjatek: '', minimalnyDowod: 'Przestrzegaj §0', ryzyko: 'R0' },
      verdict: 'Brak dopasowanej karty. Stosuj §0 KONTRAKT.',
      evidence: 'Sprawdź §0.',
      risk: 'R0',
      next_step: 'Doprecyzuj zapytanie.',
      drabinaDowodow: 'CLAIMED',
      timestamp: Date.now(),
    };
  }
  const card = getCardById(matchedCards[0].card)!;
  const verdict = `${card.ryzyko}: ${card.twarde[0]}`;
  const evidence = `Sprawdź: ${card.sprawdz[0]}`;
  const antiDrift = checkAntiDrift(verdict);
  return {
    query,
    card,
    verdict,
    evidence,
    risk: card.ryzyko,
    next_step: card.minimalnyDowod,
    drabinaDowodow: hasArtifactContext(context) ? 'ARTIFACT_PRESENT' : 'CLAIMED',
    antiDrift: Object.keys(antiDrift).length > 0 ? antiDrift : undefined,
    context_used: context ? Object.keys(context) : [],
    timestamp: Date.now(),
  };
}
