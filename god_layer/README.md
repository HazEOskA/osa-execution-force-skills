# OSA GOD LAYER

Status: Architecture Lock v1
Owner: OSA
Canonical runtime: RuntimeV2
Canonical registry: `registry/skills.registry.yaml`

This directory defines the control-plane architecture for OSA GOD LAYER. It does not replace RuntimeV2, create a second router, or duplicate skill contracts.

## Locked rules

- RuntimeV2 remains the only runtime/router authority.
- `registry/skills.registry.yaml` remains the canonical skill registry.
- The Constitution is an always-loaded system policy, not an optional routed skill.
- STOP, truth/evidence and anti-drift are runtime invariants.
- Body-system anatomy is semantic metadata for capabilities, not a second directory/router hierarchy.
- Native skills keep the existing RuntimeV2 package shape: `SKILL.md`, `manifest.yaml`, `contract.v2.yaml`.
- One capability has one owner. Other skills may extend, require or support it, but may not duplicate responsibility.
- Missing evidence fails closed. UNKNOWN is preferable to invented PASS.
- Production execution requires security, validation, evidence and rollback gates.

## Files

- `GOD_LAYER_ARCHITECTURE_LOCK_v1.md` — authoritative architecture lock.
- `OPERATOR_CONSTITUTION.md` — operator hierarchy, invariants, modes and stop rules.
- `BODY_SYSTEM_MAP.yaml` — body/anatomy taxonomy used as metadata.
- `P0_IMPLEMENTATION_PLAN.yaml` — bounded first implementation wave.

## Non-goal

This lock does not activate new capabilities by documentation alone. A capability becomes active only after a native contract, runtime backing, tests and evidence requirements exist and pass validation.
