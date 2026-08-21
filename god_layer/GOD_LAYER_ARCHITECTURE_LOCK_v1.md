# OSA GOD LAYER — ARCHITECTURE LOCK v1

Status: LOCKED
Owner: OSA
Lock version: 1.0.0
Runtime baseline before lock: `1b6ff82def27c16590234159abfdd2b636195a08`
Canonical runtime: `RuntimeV2`
Canonical registry: `registry/skills.registry.yaml`

## 1. Locked architecture decision

OSA GOD LAYER is the control architecture for OSA Execution Force. It does not create a new runtime beside RuntimeV2. It defines how operator intent, session mode, routing, evidence, execution, validation, memory and closeout are governed by one canonical runtime.

The body/anatomy model is retained as the semantic model of the agent, while the existing RuntimeV2 skill package remains the physical implementation model.

Therefore:

- anatomy = capability taxonomy and metadata,
- RuntimeV2 = routing/execution authority,
- registry = source of truth for available skills,
- native skill contract = executable behavioral unit,
- evidence = prerequisite for verdict,
- Constitution = always-loaded control policy above routed capabilities.

## 2. Non-negotiable invariants

1. There is one RuntimeV2. No second router, executor, registry or evidence system is permitted.
2. `registry/skills.registry.yaml` remains the canonical list of skills unless explicitly migrated by a separate approved architecture change.
3. The Constitution is loaded before routing and is not optional.
4. `STOP` preempts every workflow and queued action.
5. Truth/evidence and anti-drift are runtime invariants, not presentation conventions.
6. Missing required evidence produces `UNKNOWN` or BLOCKED, never fabricated PASS.
7. A documentation file cannot activate an executable capability.
8. A capability has one canonical owner. Duplicated responsibility is DRIFT.
9. The router chooses the minimum sufficient dependency closure.
10. Risky execution is gated by permissions/security before mutation.
11. Completion is gated by validation/evidence after execution.
12. Production delivery requires a rollback path or an explicit evidence-backed statement that rollback is not applicable.

## 3. Control hierarchy

Effective OSA control flow:

```text
OPERATOR
   ↓
CONSTITUTION / STOP / TRUTH / ANTI-DRIFT
   ↓
OPERATOR INTENT
   ↓
SESSION MODE
   ↓
ACTIVE MISSION
   ↓
RuntimeV2 SKILL ROUTER
   ↓
MINIMAL SELECTED CAPABILITY SET
   ↓
TOOLS / CONNECTORS / AGENTS
   ↓
SECURITY / PERMISSION GATES
   ↓
EXECUTION
   ↓
VALIDATION + EVIDENCE
   ↓
MEMORY / CLOSEOUT
   ↓
OPERATOR REPORT
```

No downstream component may silently mutate the active objective or elevate its own authority.

## 4. Session modes

The locked primary modes are:

- `CONVERSATION`
- `IDEATION`
- `ARCHITECTURE`
- `MISSION`
- `BUILD`
- `DEBUG`
- `AUDIT`
- `EXECUTE`
- `EMERGENCY`

Exactly one primary mode is active. Mission state may remain active while a supporting mode such as DEBUG is primary.

## 5. Anti-drift state model

When MISSION, BUILD, DEBUG or EXECUTE is active, each Operator message is classified as exactly one of:

- `MISSION_INPUT`
- `MISSION_CORRECTION`
- `NEW_PRIORITY`
- `SIDE_IDEA`
- `GARAGE_ITEM`
- `STOP_COMMAND`
- `SESSION_CLOSE`
- `CONVERSATION`

`SIDE_IDEA` and `GARAGE_ITEM` are recorded when a backing storage mechanism exists but cannot replace the mission. New mission activation requires an explicit Operator priority/mission change.

## 6. Body-system model

The body architecture is preserved but is not implemented as nested physical skill directories. Each native skill may declare a primary body system and optional secondary systems.

Examples:

```yaml
skill_id: audit.anti-shortcut
body_system:
  primary: smell
  secondary: [eyes, immune_system]
component_class: verifier
```

```yaml
skill_id: agents.orchestration
body_system:
  primary: nervous_system
  secondary: [brain]
component_class: routing_analysis
```

The complete taxonomy is defined in `BODY_SYSTEM_MAP.yaml`.

## 7. Physical skill package

The existing native RuntimeV2 structure is locked as the default package shape:

```text
skills/<skill_id>/
├── SKILL.md
├── manifest.yaml
└── contract.v2.yaml
```

Optional executable/helper assets may be added only when the native contract explicitly references and validates them.

A native active skill must define, directly or via the RuntimeV2 contract model:

- identity/version/lifecycle,
- activation triggers,
- required context,
- inputs and outputs,
- allowed tools,
- permission level,
- dependencies/conflicts/precedence where applicable,
- invariants,
- stop/failure conditions,
- evidence requirements,
- completion criteria,
- behavioral eval references.

## 8. Skill classes

GOD LAYER distinguishes component type instead of pretending every component is the same kind of skill:

- `system_policy` — always-on invariant, e.g. Constitution.
- `native_skill` — routed behavioral capability with a RuntimeV2 contract.
- `workflow_skill` — ordered composition of native capabilities.
- `runtime_component` — logic that belongs directly to RuntimeV2, e.g. the canonical router.
- `tool_backed_skill` — native skill using existing verified tools.
- `program_skill` — native skill with a bounded executable helper.
- `connector_skill` — native skill using a verified external connector.
- `bridge_skill` — bounded integration between two systems.

Classification does not bypass RuntimeV2; it clarifies ownership and execution semantics.

## 9. Minimal routing

Default routing budget:

```yaml
max_primary_skills: 3
max_support_skills: 4
max_total_skills: 7
```

The runtime may exceed this only with an explicit justification captured in mission/routing evidence.

Loading the entire library, activating unrelated personas/capabilities, or selecting a skill merely because it exists is forbidden.

## 10. Capability lifecycle

Locked lifecycle:

```text
draft → review → test → active → deprecated → archived
```

Only `active` capabilities are eligible for automatic routing. Draft/review/test capabilities may be invoked only in explicit development/evaluation flows.

No capability reaches `active` without contract validation and behavioral tests.

## 11. Evidence and output contract

Every project operation terminates with the semantic output fields:

```text
STATUS
RESULT
EVIDENCE
CHANGES
VALIDATION
RISKS
ROLLBACK
NEXT CONCRETE STEP
```

The transport format may be JSON/YAML/text depending on the host, but the semantics are fixed.

`READY` or `COMPLETE` is prohibited when a mandatory acceptance claim is UNKNOWN or FAIL.

## 12. Execution ordering

Default execution pipeline:

```text
operator input
→ intent reconstruction
→ mode classification
→ Constitution check
→ mission/anti-drift classification
→ minimal skill routing
→ read-only inspection/evidence collection
→ plan/decision
→ security/permission gate
→ execution
→ deployment/delivery if authorized
→ validation
→ evidence verification
→ memory/update where backing exists
→ operator report
→ session closeout when requested
```

Read-only inspection precedes mutation whenever the required state can be discovered safely first.

## 13. Security boundary

Security is a precondition, not a final review decoration.

GOD LAYER requires:

- least privilege,
- explicit tool allowlists,
- secret redaction,
- input/output boundary checks,
- prompt-injection resistance for external content,
- supply-chain awareness for imported skills/scripts,
- permission gates for YELLOW/RED operations,
- fail-closed behavior when authorization state cannot be proven.

## 14. Upstream skill repositories

External repositories such as Anthropic, Google, Microsoft, Vercel, Builder.io, Hugging Face, Browserbase, Cloudflare and Superpowers may be used as reference material subject to license review.

They are never runtime authority.

Any adopted capability must be:

1. license-reviewed,
2. semantically extracted,
3. deduplicated against existing OSA skills,
4. rewritten/adapted into OSA terminology and contracts where necessary,
5. assigned one canonical owner,
6. given RuntimeV2 backing if executable,
7. tested,
8. evidence-gated.

Upstream `SKILL.md` files are not copied into the host as independent authorities as part of GOD LAYER runtime execution.

## 15. Reconciliation before expansion

The current canonical registry already contains a substantial native skill set. GOD LAYER v1 therefore requires reconciliation before adding the backlog.

For every proposed capability classify it as:

- `EXISTING` — already fully owned by an existing native skill,
- `ENRICH` — existing owner remains; contract/behavior may be improved,
- `SPLIT` — existing owner is too broad and requires a bounded separation,
- `NEW` — no existing owner exists,
- `DEPRECATE` — duplicate/obsolete capability,
- `POLICY` — belongs above routing as an invariant,
- `RUNTIME_COMPONENT` — belongs in RuntimeV2 rather than as a routed skill.

Bulk-creating the backlog is explicitly forbidden.

## 16. P0 architecture lock

The first implementation wave is limited to seven control concerns:

1. Constitution,
2. Operator intent,
3. Session mode,
4. Anti-drift,
5. Skill Router,
6. Truth and evidence,
7. Session closeout.

Their implementation classification is defined in `P0_IMPLEMENTATION_PLAN.yaml`.

P1/P2/P3 features remain backlog until P0 acceptance passes.

## 17. Model independence

GOD LAYER is model-independent. GPT-5.6, Claude, Gemini, local Qwen or future reasoning models may act as hosts/engines only where their adapter honors the same OSA runtime contract.

The model is replaceable. RuntimeV2 contracts, evidence and canonical registry semantics are the stable control surface.

## 18. Definition of Done for GOD LAYER v1

GOD LAYER v1 implementation is COMPLETE only when evidence proves all of the following:

- Constitution is loaded before routing,
- STOP reliably preempts execution,
- Operator intent is classified,
- primary session mode is classified,
- active mission is persisted in runtime state for mission workflows,
- side ideas do not mutate the active mission,
- RuntimeV2 remains the only router,
- the canonical registry remains singular,
- minimal routing limits are enforced,
- duplicate capability ownership is detected,
- risky execution passes permission/security gates,
- completion claims pass evidence/validation gates,
- missing evidence returns UNKNOWN/BLOCKED,
- session closeout produces bounded handoff artifacts,
- external publishing is not claimed without connector evidence,
- all changed contracts/evals pass the regression suite.

Until these claims are mechanically verified, status is `ARCHITECTURE_LOCKED / IMPLEMENTATION_PENDING` rather than READY.

## 19. Change policy

Any future change that introduces a second router, second registry, second evidence authority, bypasses Constitution/STOP/truth gates, or changes the body-system model from metadata into an independent execution hierarchy requires a new architecture lock version.

Minor additions that preserve these invariants may evolve under v1 through normal reviewed contracts and tests.

## 20. Locked conclusion

OSA GOD LAYER v1 is now architecturally defined as:

```text
ONE OPERATOR
ONE CONSTITUTION
ONE ACTIVE MISSION
ONE RuntimeV2
ONE CANONICAL REGISTRY
MINIMAL CAPABILITY ROUTING
SECURITY BEFORE MUTATION
EVIDENCE BEFORE VERDICT
NO DRIFT
```

Implementation begins from the P0 reconciliation plan, not from creating the entire backlog.
