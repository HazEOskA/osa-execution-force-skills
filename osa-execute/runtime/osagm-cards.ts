import { KartaOperacyjna } from './osagm-types';
import { A_CARDS } from './cards/A';
import { B_CARDS } from './cards/B';
import { C_CARDS } from './cards/C';
import { D_CARDS } from './cards/D';
import { E_CARDS } from './cards/E';
import { F_CARDS } from './cards/F';
import { G_CARDS } from './cards/G';
import { H_CARDS } from './cards/H';
import { I_CARDS } from './cards/I';
import { J_CARDS } from './cards/J';
import { K_CARDS } from './cards/K';
import { L_CARDS } from './cards/L';
import { M_CARDS } from './cards/M';
import { N_CARDS } from './cards/N';

// Card text is imported from SKILL-5.md (150 source cards).
// SKILL-5.md has no per-card R0-R3 labels; imported cards retain the prototype's
// conservative R2 default until an explicit source-backed risk map is defined.
export const ALL_CARDS: KartaOperacyjna[] = [
  ...A_CARDS,
  ...B_CARDS,
  ...C_CARDS,
  ...D_CARDS,
  ...E_CARDS,
  ...F_CARDS,
  ...G_CARDS,
  ...H_CARDS,
  ...I_CARDS,
  ...J_CARDS,
  ...K_CARDS,
  ...L_CARDS,
  ...M_CARDS,
  ...N_CARDS,
];

export const getCardById = (id: string) => ALL_CARDS.find((card) => card.id === id);
export const getCardsByDomain = (domain: string) => ALL_CARDS.filter((card) => card.domena === domain);
export const ALL_CARD_IDS = ALL_CARDS.map((card) => card.id);
export const TOTAL_CARDS = ALL_CARDS.length;
