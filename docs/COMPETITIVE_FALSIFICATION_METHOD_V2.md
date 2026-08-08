# Runtime v2 — frozen competitive falsification method

Status: **FROZEN BEFORE FINAL VERDICT**  
Data zamrożenia: 2026-08-08  
Porównywane referencje: `obra/superpowers`, `langchain-ai/langgraph`.

## Cel

Próba obalenia tezy, że OSA jest najlepszym systemem skillsów albo runtime. Porównanie nie zakłada
równoważności projektów: Superpowers jest referencją behavioral skill engineering, LangGraph
referencją trwałej orkiestracji grafowej, a OSA łączy kontrakt skillsów z evidence-aware runtime.

## Zamrożone statusy

- `IMPLEMENTED` — kod istnieje, ale brak wykonanego dowodu;
- `MECHANICALLY_VERIFIED` — exact check został wykonany i ma odtwarzalny rezultat;
- `INDEPENDENTLY_VERIFIED` — inny verifier/process spełnia kontrakt niezależności;
- `UNKNOWN` — dostępne evidence nie rozstrzyga;
- `NOT_COMPARABLE` — wymiar nie należy do odpowiedzialności danego projektu.

Brak funkcji w dokumentacji konkurenta nie jest automatycznie punktem dla OSA. Istnienie funkcji w
dokumentacji OSA nie jest dowodem jej działania. Bez uczciwego executable benchmarku nie powstaje
wspólny wynik liczbowy.

## Wymiary skills system

1. automatic natural-language activation i abstention;
2. behavioral procedures, red flags, stop rules i anti-rationalization;
3. strictness kontraktu, dependencies, conflicts i permission;
4. composition i transition semantics;
5. host integration udowodniona rzeczywistą invocation;
6. anti-shortcut i behavioral evaluation methodology.

## Wymiary runtime

1. persistent mission state i graph execution;
2. human/approval waiting states oraz durable resume;
3. optimistic concurrency, replay i idempotency;
4. evidence authority i auditability;
5. rollback authorization/execution/verification separation;
6. deterministic controls i failure propagation.

## Evidence policy

OSA jest oceniane wyłącznie na podstawie aktualnych testów i artefaktów tego repo. Referencje
zewnętrzne są oceniane przez oficjalny kod/dokumentację; jeśli nie mogą zostać uruchomione w tym
samym środowisku i na tym samym corpusie, wynik jest literature/code comparison, nie benchmark.

Werdykt SOTA może mieć wyłącznie jedną z wartości: `UNSUPPORTED`, `COMPETITIVE`,
`SUPPORTED_BY_CURRENT_EVIDENCE`. Zielona własna suite nie stanowi independent comparison.

## Wynik porównania literature/code (po zamrożeniu metody)

Źródła pierwotne odczytane 2026-08-08:

- Superpowers README i behavioral skills:
  <https://github.com/obra/superpowers>,
  <https://github.com/obra/superpowers/blob/main/skills/systematic-debugging/SKILL.md>,
  <https://github.com/obra/superpowers/blob/main/skills/verification-before-completion/SKILL.md>,
  <https://github.com/obra/superpowers/blob/main/skills/writing-skills/SKILL.md>;
- LangGraph official repository i docs:
  <https://github.com/langchain-ai/langgraph>,
  <https://docs.langchain.com/oss/python/langgraph/overview>,
  <https://docs.langchain.com/oss/python/langgraph/persistence>,
  <https://docs.langchain.com/oss/python/langgraph/interrupts>.

Nie zainstalowano żadnego konkurenta i nie uruchomiono wspólnego model/corpus benchmarku. Poniższe
statusy zewnętrzne są więc najwyżej `IMPLEMENTED` na podstawie oficjalnego kodu/dokumentacji, nigdy
`MECHANICALLY_VERIFIED` w tym środowisku.

| Wymiar | OSA | Superpowers | LangGraph |
|---|---|---|---|
| Specialized behavioral procedures / red flags | `MECHANICALLY_VERIFIED` tylko 3/27 native | `IMPLEMENTED`; szeroka biblioteka procedur i pressure-testing guidance | `NOT_COMPARABLE` |
| Real-session behavioral eval | D `MECHANICALLY_VERIFIED`; A/B/C `NOT_RUN` | `IMPLEMENTED` według repo/release notes, lokalnie `UNKNOWN` | `NOT_COMPARABLE` |
| Strict executable skill contract | `MECHANICALLY_VERIFIED` dla 3 native; 24 legacy | Markdown/frontmatter procedures `IMPLEMENTED`; brak równoważnego local proof | `NOT_COMPARABLE` |
| Natural-language resolver / abstention | regression `MECHANICALLY_VERIFIED`; holdout słaby | host-driven checking `IMPLEMENTED`, automatic quality `UNKNOWN` | `NOT_COMPARABLE` |
| Persistent graph / waiting / resume | `MECHANICALLY_VERIFIED` w ograniczonym Runtime v2 | `NOT_COMPARABLE` | `IMPLEMENTED`; lokalne wykonanie `UNKNOWN` |
| Replay side-effect semantics | jawne at-most-one accepted transition + idempotent response replay | `NOT_COMPARABLE` | docs wymagają idempotentnych efektów przed interrupt; local behavior `UNKNOWN` |
| Evidence authority / rollback separation | `MECHANICALLY_VERIFIED` dla zakresu repo i filesystem restore | brak porównywalnego centralnego ledgeru potwierdzonego lokalnie: `UNKNOWN` | policy aplikacji, nie core runtime: `NOT_COMPARABLE` |

### Gdzie OSA przegrywa

- 24/27 kontraktów nadal nie ma native behavior, podczas gdy Superpowers publikuje wiele
  wyspecjalizowanych procedur z red flags, stop rules, rationalization counters i pressure-test
  methodology.
- OSA nie uruchomiła wariantów A/B/C na rzeczywistych modelach. Superpowers dokumentuje harness
  realnych sesji wielu hostów; jego wynik nie został tu zweryfikowany, ale sam brak równoważnego runu
  OSA jest potwierdzoną luką.
- Holdout resolvera OSA ma top-1 `0.34375` i top-k `0.5625`; syntetyczne `1.0` nie generalizuje.
- LangGraph ma udokumentowane checkpointers, stores, subgraphs, interrupts, time-travel/fault-tolerance
  i szerszy model trwałego runtime. OSA udowodniła tylko węższy mission workflow.

### Gdzie OSA ma lokalnie mocniejszy dowód

- strict manifest/contract drift, permission gate, controlled memory patch, evidence authority oraz
  typed rollback separation mają wykonane lokalne testy adversarialne;
- durable resume wiąże mission version, execution ID, idempotency key, actor/approval oraz append-only
  event chain i jawnie nie rozszerza gwarancji na exactly-once side effects;
- trzeci executor jest odrzucany przy generic success i forged Git snapshot.

To nie dowodzi przewagi nad konkurentami: dla LangGraph część wymiarów jest odpowiedzialnością
aplikacji, a dla Superpowers brakło wspólnego host/model benchmarku. Werdykt SOTA pozostaje
`UNSUPPORTED`.
