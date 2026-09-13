<div align="center">

<img src="../assets/osa-skill-md.png" alt="OSA Execution Force" width="300">

<br>

<img src="../assets/skills-md-godmode-hero.svg" alt="SKILLS.MD // GODMODE — 150 engineering control cards" width="100%">

### Execution governance for AI agents.

**AI agents can code. GODMODE makes them prove the work.**

`INTENT → POLICY → EXECUTION → EVIDENCE → VERIFICATION`

<p>
  <img alt="150 cards" src="https://img.shields.io/badge/GODMODE%20cards-150%2F150-FFC400?style=for-the-badge&labelColor=101014">
  <img alt="14 domains" src="https://img.shields.io/badge/domains-14%2F14-A855F7?style=for-the-badge&labelColor=101014">
  <img alt="HTTP verified" src="https://img.shields.io/badge/HTTP-VERIFIED-22C55E?style=for-the-badge&labelColor=101014">
  <img alt="MCP verified" src="https://img.shields.io/badge/MCP-VERIFIED-22C55E?style=for-the-badge&labelColor=101014">
  <img alt="CI pass" src="https://img.shields.io/badge/CI-PASS-22C55E?style=for-the-badge&labelColor=101014">
</p>

### `CLAIM != PROOF`

</div>

---

## ⚡ 3-second answer

| | Answer |
| --- | --- |
| **WHAT** | An executable engineering-policy layer for AI agents. |
| **WHY** | So an agent cannot treat a claim like `DONE` as proof that the work is actually done. |
| **FOR WHAT** | Coding agents and AI engineering workflows that need routing, evidence, verification and controlled execution. |

**SKILLS.MD // GODMODE** is the policy system.  
**OSA-EXECUTE v3** is the experimental runtime that exposes it through TypeScript, HTTP, MCP and a Python client.

> The goal is not to make an LLM sound smarter. The goal is to make agent execution more controlled, inspectable and falsifiable.

---

## 🧠 What GODMODE does

A task enters as intent. The runtime selects an applicable engineering card, returns its operational rules, carries evidence state, and exposes the same policy catalog through multiple transports.

```text
USER / AGENT
     │
     ▼
SKILLS.MD // GODMODE
150 CARDS · 14 DOMAINS
     │
     ▼
OSA-EXECUTE RUNTIME
 ├─ policy routing
 ├─ card rules
 ├─ risk metadata
 ├─ evidence state
 └─ anti-drift guard
     │
     ├──────── HTTP / Next.js
     ├──────── MCP / stdio
     └──────── Python client
```

The important distinction is simple:

```text
MODEL CLAIM
    ≠
SYSTEM PROOF
```

---

## 🐝 150-card GODMODE catalog

The runtime contains **150/150 cards** sourced from `SKILL-5.md` and split by engineering domain under `runtime/cards/`.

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

Each imported card carries the source fields `Gdy`, `Twarde`, `Sprawdź`, and `Nie`.

`SKILL-5.md` does **not** define a source-backed `R0-R3` value per card. Imported cards therefore use the prototype's conservative `R2` fallback until an explicit risk map exists. That label is runtime metadata, not a claim about the source document.

---

## ✅ Mechanical proof

Verified code SHA:

`62537ee27027d54ac1c347667ecd3828879555bb`

GitHub Actions run:

`34733679289`

All three CI jobs completed successfully:

- `runtime-build` — standalone TypeScript runtime build;
- `build-api` — Next.js production build + live HTTP smoke + Python client E2E;
- `mcp-smoke` — MCP TypeScript check + stdio guard + real client/server protocol smoke.

The verification gate asserts:

- exactly **150 cards**;
- exactly **150 unique IDs**;
- exact domain counts `7/20/10/20/7/17/15/9/12/7/6/6/8/6`;
- boundary coverage through `N06`;
- natural trigger `start roboty na istniejącym systemie` → `A01`;
- explicit `N06` → `N06`;
- empty evidence context stays `CLAIMED`;
- non-empty supported artifact context becomes `ARTIFACT_PRESENT`;
- user input containing `powinno działać?` does not trigger the output anti-drift guard;
- Python client reaches the live HTTP API;
- MCP discovers 3 tools and returns the 150-card catalog through a real stdio client/server session.

CI proof markers:

```text
HTTP_SMOKE_PASS cards=150 unique=150 domains=14 first=A01 last=N06 natural=A01 explicit=N06 evidence=CLAIMED anti_drift=input_safe evidence_empty=CLAIMED evidence_present=ARTIFACT_PRESENT
PYTHON_CLIENT_E2E_PASS card=A01 tail=N06 natural=A01 explicit=N06
MCP_STDIO_GUARD_PASS
MCP_PROTOCOL_SMOKE_PASS tools=3 cards=150 unique=150 card=A01 tail=N06 natural=A01 explicit=N06 evidence=CLAIMED
```

---

## 🔌 Surfaces

```text
runtime/cards/A..N
        │
        ▼
  osagm-cards.ts
        │
        ▼
  osagm-runtime.ts
     ┌──┴──┐
     ▼     ▼
 HTTP     MCP
  │
  ▼
Python
```

One catalog. One runtime. Multiple transports.

---

## 🚧 Known limits

- Routing is deterministic ID/title/trigger-phrase matching, not semantic or embedding-based routing.
- `max_cards`, `strict`, and `matched_cards` are not yet fully enforced by the runtime path.
- There is not yet a complete executable `ALLOW / STOP / APPROVAL_REQUIRED` policy gate in this prototype.
- The MCP package is still pinned to the legacy `@modelcontextprotocol/sdk` line used by the prototype; the smoke proves this checked implementation, not universal host/version compatibility.
- Per-card risk labels are not source-backed yet; imported cards use the documented `R2` fallback.
- `PRODUCTION_READY` is **not claimed**.
- `SOTA_CLAIM` remains **unsupported** until a separate benchmark proves it.

---

## 📊 Evidence status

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

---

<div align="center">

### Agents can execute. **GODMODE asks for proof.**

`CREATE × AUTOMATE × VERIFY`

</div>
