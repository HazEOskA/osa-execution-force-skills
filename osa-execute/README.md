# OSA-EXECUTE v3

Experimental OSA-GODMODE control-plane prototype on branch `mistral/osa-execute-v3`.

`CLAIM != PROOF`: this document separates source inventory, mechanically verified behavior, and still-unproven claims.

## 150-card GODMODE catalog

The runtime catalog contains **150/150 cards** sourced from `SKILL-5.md` and split by domain under `runtime/cards/`.

| Domain | Cards |
| --- | ---: |
| A — Fundament | 7 |
| B — Backend | 20 |
| C — Dane i Bazy | 10 |
| D — Frontend | 20 |
| E — Mobile | 7 |
| F — Chmura i Infra | 17 |
| G — AI i ML | 15 |
| H — Bezpieczeństwo | 9 |
| I — Praktyka Inżynierska | 12 |
| J — Ops i SRE | 7 |
| K — Gamedev | 6 |
| L — Web3 | 6 |
| M — Produkt | 8 |
| N — Systemy Niskopoziomowe | 6 |
| **TOTAL** | **150** |

The source card fields `Gdy`, `Twarde`, `Sprawdź`, and `Nie` are represented in the runtime catalog. `SKILL-5.md` does not define a per-card `R0-R3` value, so imported cards currently use the prototype's conservative `R2` fallback. That risk label is runtime metadata, not a source-derived fact.

## Mechanical proof

Verified code SHA:

`62537ee27027d54ac1c347667ecd3828879555bb`

GitHub Actions run:

`34733679289`

All three jobs completed successfully:

- `runtime-build` — standalone TypeScript runtime build;
- `build-api` — Next.js production build + live HTTP smoke + Python client E2E;
- `mcp-smoke` — MCP TypeScript check + stdio guard + real client/server protocol smoke.

The verification gates assert:

- exactly **150 cards**;
- exactly **150 unique IDs**;
- exact domain counts `7/20/10/20/7/17/15/9/12/7/6/6/8/6`;
- boundary cards through `N06` are reachable;
- natural trigger `start roboty na istniejącym systemie` routes to `A01`;
- explicit `N06` routes to `N06`;
- empty evidence context remains `CLAIMED`;
- non-empty supported artifact context promotes to `ARTIFACT_PRESENT`;
- user input containing `powinno działać?` does not trigger the output anti-drift guard;
- Python client reaches the live HTTP API;
- MCP discovers 3 tools and returns the 150-card catalog through a real stdio client/server session.

Proof markers emitted by CI include:

```text
HTTP_SMOKE_PASS cards=150 unique=150 domains=14 first=A01 last=N06 natural=A01 explicit=N06 evidence=CLAIMED anti_drift=input_safe evidence_empty=CLAIMED evidence_present=ARTIFACT_PRESENT
PYTHON_CLIENT_E2E_PASS card=A01 tail=N06 natural=A01 explicit=N06
MCP_STDIO_GUARD_PASS
MCP_PROTOCOL_SMOKE_PASS tools=3 cards=150 unique=150 card=A01 tail=N06 natural=A01 explicit=N06 evidence=CLAIMED
```

## Architecture

```text
runtime/cards/A..N
        |
        v
  osagm-cards.ts
        |
        v
  osagm-runtime.ts
     /       \
    v         v
 HTTP/Next   MCP/stdio
    |
    v
Python client
```

One runtime catalog is surfaced through HTTP and MCP rather than duplicating card logic per transport.

## Known limits

- The router is deterministic ID/title/trigger-phrase matching, not semantic or embedding-based routing.
- `max_cards`, `strict`, and `matched_cards` are not yet fully enforced by the runtime path.
- There is no complete executable `ALLOW / STOP / APPROVAL_REQUIRED` policy gate in this prototype.
- The MCP package is still pinned to the legacy `@modelcontextprotocol/sdk` line used by the prototype; protocol smoke verifies this pinned implementation, not migration to the current MCP SDK generation.
- Per-card risk labels are not source-backed yet; imported cards use `R2` fallback.
- `PRODUCTION_READY` is **not claimed**.
- `SOTA_CLAIM` remains **unsupported** until a separate benchmark/evaluation proves it.

## Evidence status

```text
CARD_COUNT                  ✅ 150/150
CARD_IDS_UNIQUE             ✅ 150/150
DOMAIN_COUNTS               ✅ exact
RUNTIME_BUILD               ✅
API_BUILD                   ✅
API_HTTP                    ✅
PYTHON_CLIENT_E2E           ✅
MCP_TYPES                   ✅
MCP_STDIO                   ✅
MCP_PROTOCOL                ✅
NATURAL_A01_ROUTE           ✅
EXPLICIT_N06_ROUTE          ✅
EVIDENCE_REGRESSION         ✅
ANTI_DRIFT_REGRESSION       ✅

PRODUCTION_READY            ❌
SOTA_CLAIM                  ❌ UNSUPPORTED
```
