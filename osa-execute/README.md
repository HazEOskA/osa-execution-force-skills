<div align="center">

<img src="../assets/osa-skill-md.png" alt="OSA" width="280">

<br>

<img src="../assets/skills-md-godmode-hero.svg" alt="SKILLS.MD // GODMODE — 150 engineering control cards" width="100%">

### OSA-EXECUTE V3 — technical runtime

**GODMODE is the policy/authority layer. RuntimeV2 is downstream execution.**

`TASK → GODMODE V3 → CARD / POLICY → RuntimeV2 → EXECUTION → EVIDENCE`

</div>

---

## Runtime contract

OSA-EXECUTE V3 is the current experimental runtime for the committed 150-card GODMODE catalog.

The canonical authority boundary is intentionally asymmetric:

```text
TASK
  │
  ▼
OSA-EXECUTE V3 / GODMODE
  │
  ├─ select card
  ├─ bind policy
  ├─ bind source_commit_sha
  ├─ bind repository + scope
  └─ bind exact RuntimeV2 payload
  │
  ▼
RuntimeV2
  │
  ├─ resolve/run downstream mission
  ├─ request host action
  └─ verify evidence
  │
  ▼
FINALIZATION
```

RuntimeV2 cannot independently authorize mutation on the V3 project-scoped Claude Code path.

---

## GODMODE catalog

The committed runtime registry contains **150 unique cards across 14 domains** under `runtime/cards/`.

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

The live repository source of truth is the committed card registry and generated runtime catalog. Historical import material that is not committed in this repository is not treated as a live source dependency.

---

## V3 MCP surface

`mcp/osagm-mcp-server.ts` exposes seven tool names:

```text
osagm/runtime
osagm/cards
osagm/card
osagm_runtime
osagm_cards
osagm_card
osagm_authorize
```

The slash and underscore forms preserve the existing read/query surfaces. `osagm_authorize` is the canonical mutation-authority operation.

### `osagm_authorize`

Required inputs:

```text
query
repository
```

Optional authority-binding inputs include:

```text
allowed_scope
target_source_commit_before
goal
environment
requested_operation
context
runtime_context
```

A successful result contains:

```text
authority = OSA-EXECUTE-V3
status = AUTHORIZED
authorization_id
source_commit_sha
repository
allowed_scope
target_source_commit_before
card_id
risk
task_digest
runtime_payload_digest
runtime_payload
policy
next_required_stage = RUNTIME_V2_RUN_MISSION
```

The downstream payload is canonicalized and SHA-256-bound. A host cannot authorize one policy payload and then silently run RuntimeV2 with another.

If routing falls back to `§0`, V3 returns:

```text
status = STOP
reason = NO_GODMODE_CARD
next_required_stage = REFINE_TASK
```

No mutation authority is minted from the fallback contract.

---

## Source provenance

The project launcher is `../claude_hooks/osagm_mcp_launch.py`.

Before starting the V3 MCP server it resolves the checked-out Git HEAD and exports it as:

```text
OSA_SOURCE_COMMIT_SHA=<exact 40-char sha>
```

The MCP authority path rejects missing, malformed or `UNKNOWN` provenance.

This means an authorization identifies the exact runtime source snapshot that minted it.

---

## Project-scoped Claude Code enforcement

The project configuration wires:

```text
.mcp.json
  osa             → claude_hooks/osagm_mcp_launch.py
  osa_runtime_v2  → claude_hooks/osa_runtime_v2_mcp_launch.py
```

and:

```text
.claude/settings.json
  PreToolUse   → claude_hooks/osa_pretooluse_v3.py
  PostToolUse  → claude_hooks/osa_posttooluse_v3.py
  Stop         → claude_hooks/osa_stop_v3.py
```

`osa_v3_state.py` stores the V3 authorization state separately from the legacy RuntimeV2 state and validates:

- live authorization TTL;
- exact source SHA;
- exact card identity;
- task and payload digests;
- repository binding;
- allowed-scope containment;
- source-commit binding;
- downstream RuntimeV2 ordering;
- finalization binding.

---

## Mechanical P0 proof

Dedicated workflow:

`../.github/workflows/osa-v3-authority-proof.yml`

Verified run:

`https://github.com/HazEOskA/osa-execution-force-skills/actions/runs/35260769175`

The workflow checked out the exact PR merge snapshot and exercised the real V3 launcher. Proof marker:

```text
V3_LAUNCHER_PROVENANCE_PASS
source_commit_sha=ad54bfd53e8880bce09a750870cc408d936e6ca4
card=A01
policy_payload=BOUND
```

It also ran:

```text
python -m pytest tests/claude_hooks/test_v3_authority_wiring.py -q
```

Result:

```text
11 passed
```

Those tests mechanically prove the authority-ordering invariants, including direct RuntimeV2 denial before V3, exact payload binding, scope containment, fail-closed provenance, `§0` STOP behavior and V3-bound finalization.

The same implementation snapshot passed the V3 runtime/API/MCP workflow:

`https://github.com/HazEOskA/osa-execution-force-skills/actions/runs/35260769049`

The repository's full RuntimeV2/backend/acceptance/container validation remains a separate merge gate.

---

## Runtime / bridge

Core paths:

```text
runtime/osagm-runtime.ts       deterministic card routing
runtime/osagm-cards.ts         150-card catalog
runtime/runtime-payload.ts     canonical RuntimeV2 payload builder
api/lib/runtime-bridge.ts      GODMODE policy → RuntimeV2 transport
mcp/osagm-mcp-server.ts        MCP query + authority control plane
```

The bridge direction is intentionally:

```text
INTENT → GODMODE_POLICY → RUNTIME_V2
```

not:

```text
HOST → RuntimeV2 → optional GODMODE
```

That ordering is the core P0 invariant.

---

## Evidence model

```text
CLAIMED
   ↓
ARTIFACT_PRESENT
   ↓
MECHANICALLY_VERIFIED
   ↓
INDEPENDENTLY_VERIFIED
```

V3 policy authorization is not equivalent to execution proof. RuntimeV2/evidence verification still determines whether the downstream action can be finalized.

---

## Known limits

- Card routing remains deterministic ID/title/trigger-phrase matching, not semantic or embedding-based routing.
- `max_cards`, `strict`, and `matched_cards` are not fully implemented as a richer multi-card policy engine.
- The proven executable authority gate is the checked project-scoped Claude Code wiring; universal enforcement across every host is not claimed.
- MCP compatibility is proven for the checked implementation and CI protocol smoke, not every MCP host/version combination.
- Per-card risk values remain runtime metadata and are not claimed as an externally validated risk taxonomy.
- **PRODUCTION_READY** is not claimed by P0.
- **SOTA_CLAIM** remains unsupported without a separate benchmark.

---

## Verification rule

```text
CLAIM != PROOF
NO EVIDENCE != PASS
```

P0 answers one precise question: **can the checked Claude Code project path mutate through RuntimeV2 without first obtaining bound GODMODE V3 authority?**

The mechanical gate is designed to make the answer **no**.
