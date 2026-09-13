import { KartaOperacyjna, DOMAINS } from './osagm-types';
const A_KARTY: KartaOperacyjna[] = [
  { id: 'A01', domena: DOMAINS.A, nazwa: 'Blokada kontekstu', gdy: 'start roboty na istniejącym systemie', twarde: ['Ustal repo, branch i SHA startowy', 'Sprawdź git status'], sprawdz: ['git rev-parse HEAD'], nie: ['Praca od lokalnego HEAD'], wyjatek: '', minimalnyDowod: 'git rev-parse HEAD', ryzyko: 'R2' },
  { id: 'A07', domena: DOMAINS.A, nazwa: 'Wybór technologii', gdy: 'czego użyć', twarde: ['Kryterium pierwsze: kto to utrzyma'], sprawdz: ['Data ostatniego wydania'], nie: [], wyjatek: '', minimalnyDowod: 'Tabela porównawcza', ryzyko: 'R2' },
];
const B_KARTY: KartaOperacyjna[] = [
  { id: 'B01', domena: DOMAINS.B, nazwa: 'Kontrakt API', gdy: 'nowe API', twarde: ['Zasoby zamiast czasowników'], sprawdz: ['npx @redocly/cli lint'], nie: [], wyjatek: '', minimalnyDowod: 'Spec OpenAPI', ryzyko: 'R2' },
];
export const ALL_CARDS: KartaOperacyjna[] = [...A_KARTY, ...B_KARTY];
export const getCardById = (id: string) => ALL_CARDS.find(c => c.id === id);
export const getCardsByDomain = (domain: string) => ALL_CARDS.filter(c => c.domena === domain);
export const ALL_CARD_IDS = ALL_CARDS.map(c => c.id);
export const TOTAL_CARDS = ALL_CARDS.length;
