<div align="center">

<img src="assets/osa-skill-md.png" alt="OSA" width="300">

<br>

<img src="assets/skills-md-godmode-hero.svg" alt="SKILLS.MD // GODMODE — 150 engineering control cards" width="100%">

### Execution governance for AI agents

**AI agents can code. GODMODE makes them prove the work.**

`TASK → GODMODE V3 → CARD / POLICY → RuntimeV2 → EXECUTION → EVIDENCE`

<p>
  <img alt="150 GODMODE cards" src="https://img.shields.io/badge/GODMODE%20cards-150%2F150-FFC400?style=for-the-badge&labelColor=101014">
  <img alt="14 domains" src="https://img.shields.io/badge/domains-14%2F14-A855F7?style=for-the-badge&labelColor=101014">
  <img alt="P0 authority proof" src="https://img.shields.io/badge/P0%20authority-PROVEN-22C55E?style=for-the-badge&labelColor=101014">
  <img alt="policy fail closed" src="https://img.shields.io/badge/policy-fail--closed-22C55E?style=for-the-badge&labelColor=101014">
</p>

### `CLAIM != PROOF`

</div>

---

## What is canonical now?

This repository contains two cooperating layers. They are not peers and they do not have equal authority.

| Layer | Canonical role |
| --- | --- |
| **SKILLS.MD // GODMODE** | Policy and authority layer: selects the engineering card, binds policy, repository, scope, source provenance and downstream payload. |
| **OSA-EXECUTE V3** | Current experimental runtime/control plane that exposes GODMODE through TypeScript, HTTP, MCP and project-scoped Claude Code enforcement. |
| **RuntimeV2** | Downstream execution/evidence engine. It cannot independently open a mutation window in the V3 authority path. |

The authority direction is:

```text
TASK
  │
  ▼
GODMODE V3
  │  resolve card + policy
  │  bind repo / scope / payload / source SHA
  ▼
RuntimeV2
  │  execute downstream mission
  ▼
HOST ACTION
  │
  ▼
EVIDENCE / VERIFICATION
```

RuntimeV2 is still important and still independently tested. It is no longer the canonical top-level authority for the project-scoped Claude Code path.

---

## P0 — GODMODE authority wiring

The P0 gate exists specifically to prevent the failure mode where GODMODE code is present in the repository but the host can mutate through a different control plane.

Project wiring now makes V3 the authority surface:

```text
.mcp.json
  ├─ osa              → GODMODE V3 MCP
  └─ osa_runtime_v2   → downstream RuntimeV2 MCP

.claude/settings.json
  ├─ PreToolUse       → V3 authority gate
  ├─ PostToolUse      → authority/evidence state update
  └─ Stop             → incomplete-flow stop guard
```

### Enforced invariants

- A direct RuntimeV2 run before V3 authorization is denied.
- RuntimeV2 state by itself cannot authorize repository mutation.
- V3 authorization is bound to the exact downstream RuntimeV2 payload.
- A modified policy payload is denied.
- Repository and file scope are bound and RuntimeV2 cannot widen them.
- A new V3 authorization invalidates a previously opened downstream action.
- `source_commit_sha` must be an exact 40-character Git SHA; missing/`UNKNOWN` provenance fails closed.
- The `§0` fallback cannot mint live mutation authority.
- Commit/push finalization still requires live V3 authority plus downstream verification.

---

## Mechanical P0 proof

Dedicated workflow: **OSA V3 Authority Proof**

Run:

`https://github.com/HazEOskA/osa-execution-force-skills/actions/runs/35260769175`

The workflow checks out the exact PR merge snapshot and starts the real V3 launcher. The launcher proof emitted:

```text
V3_LAUNCHER_PROVENANCE_PASS
source_commit_sha=ad54bfd53e8880bce09a750870cc408d936e6ca4
card=A01
policy_payload=BOUND
```

It then ran the V3 hook authority suite:

```text
11 passed
```

The same code snapshot also passed the OSA Execute API Build workflow:

`https://github.com/HazEOskA/osa-execution-force-skills/actions/runs/35260769049`

The full repository backend/acceptance/container validation remains a separate merge gate. P0 proof does not replace that gate.

---

## GODMODE catalog

The committed V3 registry contains **150 unique operational cards across 14 engineering domains**.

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

The source available in this repository is the committed card registry under `osa-execute/runtime/cards/` and its generated runtime catalog. Historical import material that is not committed here is not treated as a live repository source of truth.

---

## V3 MCP control plane

The V3 MCP server currently exposes seven tool names:

```text
osagm/runtime
osagm/cards
osagm/card
osagm_runtime
osagm_cards
osagm_card
osagm_authorize
```

`osagm_authorize` is the canonical authority operation. A successful authorization contains the selected GODMODE card, policy, source commit SHA, repository, allowed scope, task digest, exact downstream RuntimeV2 payload and its digest.

A task that resolves only to `§0` returns `STOP` instead of authority.

---

## Evidence ladder

```text
CLAIMED
   ↓
ARTIFACT_PRESENT
   ↓
MECHANICALLY_VERIFIED
   ↓
INDEPENDENTLY_VERIFIED
```

A model saying “tests passed” is not evidence that tests passed. A mutation being possible is not evidence that the correct authority path approved it.

---

## Repository map

```text
osa-execute/
  runtime/
    cards/                 # A..N GODMODE cards
    osagm-runtime.ts       # deterministic policy resolver
    runtime-payload.ts     # canonical downstream payload construction
  mcp/
    osagm-mcp-server.ts    # V3 MCP + osagm_authorize
  api/
    lib/runtime-bridge.ts  # GODMODE policy → RuntimeV2 bridge

claude_hooks/
  osagm_mcp_launch.py              # real V3 launcher + source SHA provenance
  osa_runtime_v2_mcp_launch.py     # downstream RuntimeV2 surface
  osa_pretooluse_v3.py             # mutation authority gate
  osa_posttooluse_v3.py            # authority/evidence ordering
  osa_stop_v3.py                   # incomplete-flow stop guard
  osa_v3_state.py                  # bound V3 authority state

tests/claude_hooks/
  test_v3_authority_wiring.py      # mechanical P0 authority proof
```

For the detailed V3 runtime documentation, see [`osa-execute/README.md`](osa-execute/README.md).

---

## What is not claimed

- **PRODUCTION_READY** is not claimed by P0.
- **SOTA_CLAIM** is not claimed.
- P0 proves the checked, project-scoped Claude Code authority wiring; it is not a claim of universal enforcement across every host or deployment topology.
- Deterministic card matching is not presented as semantic/embedding routing.
- The dedicated P0 workflow does not replace the repository's full backend, acceptance, migration, container and security validation gates.

---

<div align="center">

### Agents can execute. **GODMODE controls the path and asks for proof.**

`CREATE × AUTOMATE × VERIFY`

</div>

## Tools I use

- [Telemetry Tracker](https://telemetry-tracker.com/?ref=ref-fb5af680c668f95384942caa) — open-source error tracking for side projects, self-hostable. *(affiliate link: I earn a commission if you subscribe to a paid plan, at no extra cost to you)*
