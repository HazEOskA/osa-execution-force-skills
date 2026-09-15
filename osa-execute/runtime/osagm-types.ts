export type DrabinaDowodow = 'CLAIMED' | 'ARTIFACT_PRESENT' | 'MECHANICALLY_VERIFIED' | 'INDEPENDENTLY_VERIFIED';
export type PoziomRyzyka = 'R0' | 'R1' | 'R2' | 'R3';
export interface KartaOperacyjna { id: string; domena: string; nazwa: string; gdy: string; twarde: string[]; sprawdz: string[]; nie: string[]; wyjatek: string; minimalnyDowod: string; ryzyko: PoziomRyzyka; }
export interface OsagmQuery { query: string; context?: { git_diff?: string; logs?: string; code?: string; error?: string; env?: Record<string, string>; }; options?: { max_cards?: number; strict?: boolean; }; }
export interface OsagmResponse { query: string; card: KartaOperacyjna; matched_cards?: KartaOperacyjna[]; verdict: string; evidence: string; risk: PoziomRyzyka; blocker?: string; next_step: string; drabinaDowodow: DrabinaDowodow; antiDrift?: { violation?: string; suggestion?: string }; context_used?: string[]; timestamp: number; }
export const DOMAINS = { A: 'Fundament', B: 'Backend', C: 'Dane i Bazy', D: 'Frontend', E: 'Mobile', F: 'Chmura i Infra', G: 'AI i ML', H: 'Bezpieczeństwo', I: 'Praktyka Inżynierska', J: 'Ops i SRE', K: 'Gamedev', L: 'Web3', M: 'Produkt', N: 'Systemy Niskopoziomowe', U: 'UX/UI', V: 'Voice/AI', W: 'WebAssembly', X: 'XR (AR/VR)', Y: 'Low-Code/No-Code', Z: 'Zero Trust' } as const;
export type Domain = keyof typeof DOMAINS;
