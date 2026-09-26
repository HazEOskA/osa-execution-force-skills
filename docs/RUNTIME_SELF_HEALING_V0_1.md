# RuntimeV2 Self-Healing v0.1

## Cel

RuntimeV2 ma rozpoznawać sytuację, w której awaria nie należy do treści misji, lecz do jego execution substrate, i przygotować ograniczoną naprawę bez tworzenia drugiego routera, registry ani autonomicznej ścieżki omijającej permission/security gates.

## Stan v0.1

**IMPLEMENTED:** deterministyczny decision kernel w `app/runtime_v2/self_healing.py`.

**NOT YET WIRED:** istniejący `RuntimeV2.run()` nadal przechodzi z `EXECUTOR_EXCEPTION` bezpośrednio do terminalnego `FAILED`. v0.1 nie zmienia tego zachowania. Integracja run-loop jest osobnym następnym slice'em i wymaga pełnych testów regresji.

## Klasyfikacja źródła awarii

Każdy `RuntimeIncident` otrzymuje dokładnie jedną klasę:

- `TASK` — problem należy do intencji/żądań misji;
- `REPOSITORY` — problem należy do repozytorium produktu;
- `TOOL` — executor, adapter, host action lub bounded tool;
- `RUNTIME` — kontrakt, state transition, router, registry compiler, verifier;
- `INFRA` — obraz, kontener, OS package, Trivy/CVE, sieć, Cloud Run;
- `SECURITY_GATE` — approval/auth/permission/policy/secret gate;
- `UNKNOWN` — brak wystarczającego evidence.

Self-repair może być rozważany wyłącznie dla `TOOL`, `RUNTIME` i `INFRA`.

`SECURITY_GATE` jest zawsze `BLOCKED`. `UNKNOWN` zawsze `ABSTAIN`.

## Warunki wykonania

Nawet naprawialny incident nie może utworzyć wykonywalnego planu bez:

1. jawnie związanego `MissionContext.repository`;
2. jawnej allowlisty ścieżek, które host może zmienić;
3. izolowanej gałęzi `repair/runtime-<incident>`;
4. maksymalnie jednej próby w v0.1;
5. pełnego zestawu evidence przed resume.

RuntimeV2 nie może sam rozszerzyć allowlist scope.

## Wymagane evidence

- `git-source-snapshot`;
- `repair-diff`;
- `targeted-tests`;
- `full-regression-gates`;
- `security-scan`;
- `repair-postcondition`.

## Twarde zakazy

- direct write do `main`;
- merge bez zielonych gates;
- force-push;
- mutacja sekretów/credentials;
- obejście permission gate;
- obejście security gate;
- utworzenie drugiego routera albo registry.

## Wykonanie

`build_repair_host_action()` produkuje istniejący `HostActionRequest` z operacją `runtime.self-repair`. Sam kernel **nie wykonuje** git write, commit, push, merge ani resume.

Ścieżka wykonawcza pozostaje zgodna z istniejącym kontraktem:

```text
RuntimeIncident
  -> classify_failure_origin
  -> plan_self_repair
  -> HostActionRequest
  -> external bounded host
  -> HostActionResult
  -> independent evidence verification
  -> RuntimeV2 resume decision
```

## Następny slice

Wpiąć kernel w executor boundary przed terminalnym `MissionState.FAILED`:

```text
EXECUTOR_EXCEPTION
  -> incident classifier
  -> if READY: HOST_ACTION_REQUIRED
  -> repair evidence
  -> RESUMING
  -> original mission
  -> otherwise: existing fail-closed path
```

Integracja nie może zmieniać reguły: brak dowodu = `UNKNOWN/BLOCKED`, nigdy wymyślony `PASS`.
