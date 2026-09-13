import { OsagmQuery, OsagmResponse, DrabinaDowodow } from './osagm-types';
import { ALL_CARDS, getCardById } from './osagm-cards';
function matchCard(query: string): { card: string; score: number }[] {
  const normalized = query.toLowerCase();
  const matches: { card: string; score: number }[] = [];
  for (const card of ALL_CARDS) {
    let score = 0;
    if (normalized.includes(card.gdy.toLowerCase())) score += 3;
    if (normalized.includes(card.id.toLowerCase())) score += 10;
    if (score > 0) matches.push({ card: card.id, score });
  }
  return matches.sort((a, b) => b.score - a.score);
}
function checkAntiDrift(query: string, verdict: string): { violation?: string; suggestion?: string } {
  const normalized = query.toLowerCase() + verdict.toLowerCase();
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
  const antiDrift = checkAntiDrift(query, verdict);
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
