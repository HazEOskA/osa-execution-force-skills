"""Deterministic builders for bounded native analysis skills.

Every function here is used twice: once by the executor that produces a result,
and once by the engine's mechanical postcondition that independently replays it
and demands byte-exact equality. That double use is the whole design. It means a
builder cannot quietly report something the repository does not contain, because
the replay would not reproduce it.

Three rules hold for every builder:

* **Pure with respect to its inputs.** Same projection in, same dict out. No
  timestamps, no iteration-order dependence, no randomness.
* **Grounded.** Every value comes from a real file, a real Git result or real
  MissionContext state. Nothing is inferred from what a repository of this shape
  usually has.
* **Honest about absence.** Something not found is reported missing. A builder
  never fills a gap with a plausible default.

This module deliberately imports nothing from ``engine``; ``engine`` imports it.
That keeps the dependency one-directional and lets these builders be tested
without constructing a runtime.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import JsonValue


class AnalysisError(ValueError):
    """Real state could not be read. Always fails closed, never degrades to PASS."""


# --- primitives ----------------------------------------------------------


def git_read(cwd: Path, *arguments: str, allow_missing: bool = False) -> str | None:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if completed.returncode != 0:
        if allow_missing:
            return None
        raise AnalysisError(f"Git command failed: {' '.join(arguments)}")
    return completed.stdout.strip()


def git_source_snapshot(repository: str) -> dict[str, JsonValue]:
    requested = Path(repository).expanduser()
    if not requested.is_dir():
        raise AnalysisError(f"Repository path is not a directory: {requested}")
    top_level_raw = git_read(requested, "rev-parse", "--show-toplevel")
    if top_level_raw is None:
        raise AnalysisError("Git top-level is unavailable")
    top_level = Path(top_level_raw).resolve()
    head = git_read(top_level, "rev-parse", "HEAD")
    branch = git_read(top_level, "branch", "--show-current") or "DETACHED"
    status_raw = git_read(top_level, "status", "--short") or ""
    origin = git_read(top_level, "remote", "get-url", "origin", allow_missing=True)
    return {
        "requested_path": str(requested),
        "top_level": str(top_level),
        "branch": branch,
        "head_sha": head,
        "status_short": cast(list[JsonValue], status_raw.splitlines() if status_raw else []),
        "origin": origin,
    }


def _resolved_root(projection: Mapping[str, Any]) -> tuple[Path, dict[str, JsonValue]]:
    repository = projection.get("repository")
    if not isinstance(repository, str) or not repository.strip():
        raise AnalysisError("Analiza wymaga lokalnej ścieżki repozytorium")
    snapshot = git_source_snapshot(repository)
    return Path(cast(str, snapshot["top_level"])), snapshot


def _tracked(root: Path, *pathspec: str) -> list[str]:
    raw = git_read(root, "ls-files", "--", *pathspec) or ""
    return sorted(line for line in raw.splitlines() if line.strip())


def _read_text(root: Path, relative: str) -> str | None:
    path = root / relative
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise AnalysisError(f"Nie można odczytać {relative}: {exc}") from exc


def _read_yaml(root: Path, relative: str) -> Any:
    text = _read_text(root, relative)
    if text is None:
        return None
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise AnalysisError(f"Niepoprawny YAML {relative}: {exc}") from exc


def _requirements(projection: Mapping[str, Any]) -> list[str]:
    return [str(item) for item in (projection.get("requirements") or [])]


def _base(snapshot: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """Source-of-truth header every analysis carries, so an artifact can never be
    read as describing a different repository or commit than it was built from."""
    return {
        "requested_path": snapshot["requested_path"],
        "top_level": snapshot["top_level"],
        "branch": snapshot["branch"],
        "head_sha": snapshot["head_sha"],
    }


_EXECUTION_INTENT = re.compile(
    r"\b("
    r"deploy|deployment|deploying|redeploy|release|releasing|ship|shipping|"
    r"rollout|roll-out|promote|publish|launch|cutover|"
    r"wdroż|wdroz|wypuść|wypusc|opublikuj|uruchom|wykonaj"
    r")\w*\b",
    re.IGNORECASE,
)

_SANDBOX_EXECUTION_INTENT = re.compile(
    r"\b(run|execute|exec|invoke|spawn|shell|command|script|sandbox|uruchom|wykonaj)\w*\b",
    re.IGNORECASE,
)


def _matched_intent(pattern: re.Pattern[str], requirements: list[str]) -> list[JsonValue]:
    matched: list[JsonValue] = []
    for requirement in requirements:
        hits = sorted({item.lower() for item in pattern.findall(requirement)})
        if hits:
            matched.append(cast(JsonValue, {"requirement": requirement, "matched_terms": hits}))
    return matched


# --- systems.architecture ------------------------------------------------

_PYTHON_MODULE_ROOTS = ("app",)


def build_architecture_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Real module/dependency topology plus contradictions against declared config.

    A "contradiction" here is always two real artifacts disagreeing -- never a
    deviation from an architectural ideal this builder invented.
    """
    root, snapshot = _resolved_root(projection)
    pyproject = _read_text(root, "pyproject.toml")
    if pyproject is None:
        raise AnalysisError("Brak pyproject.toml -- topologia byłaby zgadywaniem")

    declared_python = ""
    match = re.search(r'(?m)^requires-python\s*=\s*"([^"]+)"', pyproject)
    if match:
        declared_python = match.group(1)
    declared_deps = sorted(set(re.findall(r'(?m)^\s*"([A-Za-z0-9_.\-]+)\s*[><=!~\[]', pyproject)))
    declared_scripts = sorted(set(re.findall(r"(?m)^([a-z0-9\-]+)\s*=\s*\"app\.", pyproject)))

    modules: list[JsonValue] = []
    for module_root in _PYTHON_MODULE_ROOTS:
        for relative in _tracked(root, module_root):
            if not relative.endswith(".py"):
                continue
            text = _read_text(root, relative)
            if text is None:
                continue
            internal = sorted(
                set(re.findall(r"(?m)^\s*from\s+(app(?:\.[a-z0-9_]+)*)\s+import", text))
                | set(re.findall(r"(?m)^\s*import\s+(app(?:\.[a-z0-9_]+)*)", text))
            )
            modules.append(
                cast(
                    JsonValue,
                    {
                        "module": relative,
                        "line_count": len(text.splitlines()),
                        "internal_imports": cast(list[JsonValue], internal),
                    },
                )
            )

    compose_services: list[str] = []
    compose = _read_yaml(root, "docker-compose.yml")
    if isinstance(compose, dict) and isinstance(compose.get("services"), dict):
        compose_services = sorted(str(item) for item in compose["services"])

    contradictions: list[JsonValue] = []
    dockerfile = _read_text(root, "Dockerfile")
    if dockerfile is not None and declared_python:
        wanted = re.search(r">=\s*(\d+\.\d+)", declared_python)
        image = re.search(r"(?m)^FROM\s+python:(\d+\.\d+)", dockerfile)
        if wanted and image and image.group(1) != wanted.group(1):
            contradictions.append(
                cast(
                    JsonValue,
                    {
                        "id": "python-version-mismatch",
                        "detail": (
                            f"pyproject requires-python {declared_python} vs "
                            f"Dockerfile python:{image.group(1)}"
                        ),
                        "sources": cast(list[JsonValue], ["pyproject.toml", "Dockerfile"]),
                    },
                )
            )
    for script in declared_scripts:
        target = re.search(rf'(?m)^{re.escape(script)}\s*=\s*"app\.([a-z0-9_.]+):', pyproject)
        if target:
            module_path = Path("app") / (target.group(1).replace(".", "/") + ".py")
            if not (root / module_path).is_file():
                contradictions.append(
                    cast(
                        JsonValue,
                        {
                            "id": f"entrypoint-missing:{script}",
                            "detail": f"console_scripts {script} wskazuje na nieistniejący {module_path}",
                            "sources": cast(list[JsonValue], ["pyproject.toml", str(module_path)]),
                        },
                    )
                )

    return _base(snapshot) | {
        "declared_python": declared_python,
        "declared_dependencies": cast(list[JsonValue], declared_deps),
        "declared_entrypoints": cast(list[JsonValue], declared_scripts),
        "module_count": len(modules),
        "modules": cast(list[JsonValue], modules),
        "compose_services": cast(list[JsonValue], compose_services),
        "contradictions": cast(list[JsonValue], contradictions),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zmodyfikowano żadnego pliku ani konfiguracji.",
                "Nie zaproponowano architektury docelowej -- wyłącznie stan zaobserwowany.",
                "Nie oceniono jakości architektury; sprzeczność to rozbieżność dwóch realnych artefaktów.",
            ],
        ),
        "capability_scope": "read_only_architecture_inspection_only",
    }


# --- database.data-architecture ------------------------------------------

_DESTRUCTIVE_SQL = (
    "drop table",
    "drop column",
    "drop database",
    "truncate",
    "delete from",
)


def _normalised_source(text: str) -> str:
    """Lowercase and flatten underscores.

    Alembic writes ``op.create_index``; raw SQL writes ``CREATE INDEX``. Both
    describe the same operation, so both must match one pattern -- matching only
    the SQL spelling would silently pass every real Alembic migration.
    """
    return text.lower().replace("_", " ")


def build_data_architecture_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Real schema/migration relationships. Never executes a migration."""
    root, snapshot = _resolved_root(projection)
    migration_files = [item for item in _tracked(root, "migrations") if item.endswith(".py")]
    if not migration_files:
        raise AnalysisError("Brak śledzonych migracji -- analiza schematu byłaby zgadywaniem")

    revisions: list[JsonValue] = []
    down_by_revision: dict[str, str | None] = {}
    for relative in migration_files:
        raw = _read_text(root, relative) or ""
        text = raw
        normalised = _normalised_source(raw)
        # Constrained to a single line on purpose: an unconstrained character
        # class runs past `down_revision = None` and captures the first quoted
        # string further down the file, silently inventing a parent revision.
        revision = re.search(r'(?m)^revision\s*[:=][^"\'\n]*["\']([^"\'\n]+)["\']', text)
        down = re.search(r'(?m)^down_revision\s*[:=][^"\'\n]*["\']([^"\'\n]+)["\']', text)
        destructive = sorted({item for item in _DESTRUCTIVE_SQL if item in normalised})
        has_upgrade = bool(re.search(r"(?m)^def upgrade\(", text))
        has_downgrade = bool(re.search(r"(?m)^def downgrade\(", text))
        revision_id = revision.group(1) if revision else ""
        if revision_id:
            down_by_revision[revision_id] = down.group(1) if down else None
        revisions.append(
            cast(
                JsonValue,
                {
                    "file": relative,
                    "revision": revision_id,
                    "down_revision": down.group(1) if down else None,
                    "defines_upgrade": has_upgrade,
                    "defines_downgrade": has_downgrade,
                    "destructive_statements": cast(list[JsonValue], destructive),
                },
            )
        )

    roots = sorted(rev for rev, down in down_by_revision.items() if down is None)
    dangling = sorted(
        down for down in down_by_revision.values() if down is not None and down not in down_by_revision
    )
    duplicates = sorted(
        {
            item["revision"]
            for item in cast(list[dict[str, Any]], revisions)
            if item["revision"]
            and sum(
                1 for other in cast(list[dict[str, Any]], revisions) if other["revision"] == item["revision"]
            )
            > 1
        }
    )

    tables = sorted(
        set(
            re.findall(
                r'__tablename__\s*=\s*["\']([a-z0-9_]+)["\']',
                _read_text(root, "app/main.py") or "",
            )
        )
    )
    alembic_present = (root / "alembic.ini").is_file()

    findings: list[str] = []
    if len(roots) != 1:
        findings.append(f"migration-roots:{len(roots)}")
    if dangling:
        findings.append("dangling-down-revisions")
    if duplicates:
        findings.append("duplicate-revisions")
    if not alembic_present:
        findings.append("alembic-config-missing")

    return _base(snapshot) | {
        "migration_count": len(revisions),
        "migrations": cast(list[JsonValue], revisions),
        "revision_roots": cast(list[JsonValue], roots),
        "dangling_down_revisions": cast(list[JsonValue], dangling),
        "duplicate_revisions": cast(list[JsonValue], duplicates),
        "orm_tables": cast(list[JsonValue], tables),
        "alembic_config_present": alembic_present,
        "structural_findings": cast(list[JsonValue], sorted(findings)),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zastosowano żadnej migracji -- ten skill inspekcjonuje schemat i nie ma "
                "database.migrate wśród swoich narzędzi.",
                "Nie połączono się z żadną bazą danych.",
                "Nie zmodyfikowano schematu ani modelu ORM.",
            ],
        ),
        "capability_scope": "read_only_schema_inspection_only",
    }


# --- distributed-systems.design ------------------------------------------


def build_distributed_topology_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Real service topology and the failure-boundary controls actually configured."""
    root, snapshot = _resolved_root(projection)
    services: list[JsonValue] = []
    seen_any_compose = False
    for compose_file in ("docker-compose.yml", "docker-compose.production.yml"):
        compose = _read_yaml(root, compose_file)
        if not isinstance(compose, dict) or not isinstance(compose.get("services"), dict):
            continue
        seen_any_compose = True
        for name in sorted(compose["services"]):
            definition = compose["services"][name]
            if not isinstance(definition, dict):
                continue
            services.append(
                cast(
                    JsonValue,
                    {
                        "compose_file": compose_file,
                        "service": name,
                        "image": str(definition.get("image", "")),
                        "depends_on": cast(
                            list[JsonValue],
                            sorted(definition["depends_on"])
                            if isinstance(definition.get("depends_on"), dict | list)
                            else [],
                        ),
                        "declares_healthcheck": "healthcheck" in definition,
                        "restart_policy": str(definition.get("restart", "")),
                        "port_count": len(definition.get("ports") or []),
                    },
                )
            )
    if not seen_any_compose:
        raise AnalysisError("Brak czytelnego pliku compose -- topologia byłaby zgadywaniem")

    main = _read_text(root, "app/main.py") or ""
    boundaries = {
        "declares_request_timeout": bool(re.search(r"timeout\s*=", main)),
        "declares_retry": "retry" in main.lower(),
        "declares_idempotency_key": "idempotency_key" in main,
        "declares_optimistic_version_check": "expected_mission_version" in main,
        "declares_lease_ownership": "resume_lease_owner" in main,
        "declares_rate_limit": "rate_limit" in main.lower(),
        "declares_correlation_id": "correlation" in main.lower(),
    }
    persistence = sorted(set(re.findall(r"(sqlite|postgresql)", main.lower())))

    return _base(snapshot) | {
        "service_count": len(services),
        "services": cast(list[JsonValue], services),
        "failure_boundary_controls": cast(dict[str, JsonValue], boundaries),
        "persistence_backends": cast(list[JsonValue], persistence),
        "services_without_healthcheck": cast(
            list[JsonValue],
            sorted(
                str(item["service"])
                for item in cast(list[dict[str, Any]], services)
                if not item["declares_healthcheck"]
            ),
        ),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie nawiązano połączenia z żadną usługą.",
                "Nie zmierzono opóźnień, przepustowości ani dostępności.",
                "Nie zadeklarowano, że mechanizm odporności działa -- tylko że jest skonfigurowany.",
            ],
        ),
        "capability_scope": "read_only_topology_inspection_only",
    }


# --- security.application-defense ----------------------------------------


def build_security_posture_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Deterministic checks over real security-relevant source and config.

    Every finding cites the artifact it came from. This is not a vulnerability
    scanner and never reports CVEs -- it has no vulnerability database.
    """
    root, snapshot = _resolved_root(projection)
    security = _read_text(root, "app/security.py")
    main = _read_text(root, "app/main.py")
    if security is None or main is None:
        raise AnalysisError("Brak app/security.py lub app/main.py -- analiza byłaby zgadywaniem")

    controls: list[JsonValue] = []

    def control(control_id: str, present: bool, source: str, detail: str) -> None:
        controls.append(
            cast(
                JsonValue,
                {
                    "id": control_id,
                    "present": present,
                    "source": source,
                    "detail": detail,
                },
            )
        )

    control(
        "constant-time-key-comparison",
        "compare_digest" in security,
        "app/security.py",
        "Porównanie klucza API w stałym czasie (hmac.compare_digest).",
    )
    control(
        "security-headers",
        "X-Content-Type-Options" in security or "X-Content-Type-Options" in main,
        "app/security.py",
        "Jawne nagłówki bezpieczeństwa odpowiedzi.",
    )
    control(
        "explicit-cors-origins",
        "CORSMiddleware" in main and "allow_origins" in main,
        "app/main.py",
        "Jawna lista dozwolonych origin zamiast wildcard.",
    )
    control(
        "rate-limiting",
        "rate_limit" in main.lower() or "rate_limit" in security.lower(),
        "app/main.py",
        "Ograniczanie liczby żądań.",
    )
    control(
        "request-size-limit",
        "max_request" in main.lower() or "content-length" in main.lower(),
        "app/main.py",
        "Limit rozmiaru żądania.",
    )
    control(
        "approval-hmac-binding",
        "hmac" in main.lower() and "approval" in main.lower(),
        "app/main.py",
        "Approval związany HMAC z akcją, środowiskiem i SHA commita.",
    )
    control(
        "no-wildcard-cors",
        'allow_origins=["*"]' not in main,
        "app/main.py",
        "Brak wildcard CORS.",
    )

    secrets_env = sorted(
        set(
            re.findall(
                r"(?m)^([A-Z][A-Z0-9_]*(?:SECRET|KEY|TOKEN|PASSWORD)[A-Z0-9_]*)=",
                _read_text(root, ".env.example") or "",
            )
        )
    )
    committed_env = bool((root / ".env").is_file() and _tracked(root, ".env"))

    findings: list[str] = [
        str(item["id"]) for item in cast(list[dict[str, Any]], controls) if not item["present"]
    ]
    if committed_env:
        findings.append("committed-dotenv")

    return _base(snapshot) | {
        "controls": cast(list[JsonValue], controls),
        "absent_controls": cast(list[JsonValue], sorted(findings)),
        "declared_secret_env_vars": cast(list[JsonValue], secrets_env),
        "dotenv_tracked_in_git": committed_env,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie uruchomiono skanera podatności -- brak bazy CVE w tym repozytorium.",
                "Nie wykonano żadnego testu penetracyjnego ani żądania sieciowego.",
                "Nie zadeklarowano, że aplikacja jest bezpieczna; sprawdzono obecność konkretnych kontroli.",
            ],
        ),
        "capability_scope": "read_only_security_control_inspection_only",
    }


# --- sre.reliability-engineering -----------------------------------------


def build_reliability_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Reliability controls that are actually configured. No uptime or SLO claims."""
    root, snapshot = _resolved_root(projection)
    main = _read_text(root, "app/main.py")
    if main is None:
        raise AnalysisError("Brak app/main.py -- analiza niezawodności byłaby zgadywaniem")

    probes = _tracked(root, "probes")
    compose = _read_yaml(root, "docker-compose.production.yml")
    compose_healthchecks: list[str] = []
    if isinstance(compose, dict) and isinstance(compose.get("services"), dict):
        compose_healthchecks = sorted(
            name
            for name, definition in compose["services"].items()
            if isinstance(definition, dict) and "healthcheck" in definition
        )

    mechanisms = {
        "health_endpoint": "/health" in main,
        "readiness_endpoint": "/ready" in main or "readiness" in main.lower(),
        "resume_lease": "resume_lease_expires_at" in main,
        "lease_generation_fencing": "resume_lease_generation" in main,
        "stale_worker_rejection": "_record_stale_resume_worker" in main,
        "idempotent_resume": "idempotency_key" in main,
        "optimistic_concurrency": "expected_mission_version" in main,
        "forward_only_migrations": (root / "alembic.ini").is_file(),
        "typed_rollback": (root / "app" / "runtime_v2" / "rollback.py").is_file(),
    }
    absent = sorted(key for key, present in mechanisms.items() if not present)

    return _base(snapshot) | {
        "recovery_mechanisms": cast(dict[str, JsonValue], mechanisms),
        "absent_mechanisms": cast(list[JsonValue], absent),
        "probe_definitions": cast(list[JsonValue], probes),
        "compose_healthchecked_services": cast(list[JsonValue], compose_healthchecks),
        "measured_availability": None,
        "measured_slo_compliance": None,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zmierzono dostępności, błędów ani opóźnień -- metrics.read nie należy do "
                "narzędzi tego skilla, a w repozytorium nie ma providera mierzącego te wielkości.",
                "Nie wykonano żadnej sondy health -- health.check jest UNBACKED.",
                "Nie zadeklarowano zgodności z SLO; measured_availability pozostaje null.",
            ],
        ),
        "capability_scope": "read_only_reliability_configuration_inspection_only",
    }


# --- migration.zero-downtime ---------------------------------------------

_BLOCKING_MIGRATION_PATTERNS = {
    "drop table": "Usunięcie tabeli łamie starą wersję aplikacji w trakcie rolloutu.",
    "drop column": "Usunięcie kolumny łamie starą wersję aplikacji w trakcie rolloutu.",
    "alter column": "Zmiana typu kolumny może wymagać przepisania tabeli i długiej blokady.",
    "add column": "Kolumna NOT NULL bez wartości domyślnej blokuje zapisy podczas backfillu.",
    "create index": "Budowa indeksu bez CONCURRENTLY blokuje zapisy do tabeli.",
    "rename": "Zmiana nazwy jest niekompatybilna wstecz w oknie rolloutu.",
}


def build_migration_safety_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Bounded safety analysis of real migration sources. Never applies anything."""
    root, snapshot = _resolved_root(projection)
    files = [item for item in _tracked(root, "migrations") if item.endswith(".py")]
    if not files:
        raise AnalysisError("Brak śledzonych migracji -- analiza bezpieczeństwa byłaby zgadywaniem")

    assessed: list[JsonValue] = []
    unsafe_files: list[str] = []
    for relative in files:
        text = _normalised_source(_read_text(root, relative) or "")
        hazards: list[JsonValue] = []
        for pattern, reason in sorted(_BLOCKING_MIGRATION_PATTERNS.items()):
            if pattern not in text:
                continue
            # Mitigation markers are matched against the same normalised text
            # as the hazard patterns, so they must be written in normalised
            # form too: `server_default` reads as "server default" here.
            mitigated = False
            if pattern == "create index" and "concurrently" in text:
                mitigated = True
            if pattern == "add column" and "server default" in text:
                mitigated = True
            hazards.append(
                cast(
                    JsonValue,
                    {
                        "pattern": pattern,
                        "reason": reason,
                        "mitigation_detected": mitigated,
                    },
                )
            )
        unmitigated = [
            str(item["pattern"])
            for item in cast(list[dict[str, Any]], hazards)
            if not item["mitigation_detected"]
        ]
        if unmitigated:
            unsafe_files.append(relative)
        assessed.append(
            cast(
                JsonValue,
                {
                    "file": relative,
                    "hazards": cast(list[JsonValue], hazards),
                    "unmitigated_patterns": cast(list[JsonValue], sorted(unmitigated)),
                    "defines_downgrade": "def downgrade(" in text,
                },
            )
        )

    return _base(snapshot) | {
        "assessed_migration_count": len(assessed),
        "migrations": cast(list[JsonValue], assessed),
        "migrations_with_unmitigated_hazards": cast(list[JsonValue], sorted(unsafe_files)),
        "execution_capability": "database.migrate",
        # Read from the matrix rather than asserted as a literal: a hardcoded
        # "UNBACKED" here silently became false the moment database.migrate got
        # an executor, and analysis output is evidence.
        "execution_backing": _capability_backing_value("database.migrate"),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zastosowano żadnej migracji -- to analiza źródeł, nie wykonanie; "
                "database.migrate nie należy do narzędzi tego skilla.",
                "Nie zadeklarowano, że rollout jest zero-downtime; to analiza źródeł, nie wykonanie.",
                "Nie połączono się z bazą danych ani nie zmierzono czasu blokad.",
            ],
        ),
        "capability_scope": "read_only_migration_safety_analysis_only",
    }


# --- observability.execution-tracing --------------------------------------


def build_execution_trace_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Reconstruct what the mission's own record actually proves.

    MissionContext carries no event log -- the hash-chained event stream lives on
    the run result, not on the context an executor is given. So this builder does
    not pretend to replay events. It reconstructs the mission's *provenance* from
    the state the context really holds: which skills completed, which failed,
    what evidence and artifacts they left, and what remains unresolved.

    The useful question it answers is the one that matters for trust: is there a
    skill recorded as completed that left no evidence behind? That gap is
    reported, never smoothed over, and never called healthy.
    """
    completed = [str(item) for item in (projection.get("completed_skills") or [])]
    if not completed:
        raise AnalysisError("Brak ukończonych skillsów -- nie ma wykonania do zrekonstruowania")
    failed = [str(item) for item in (projection.get("failed_skills") or [])]
    evidence_refs = [str(item) for item in (projection.get("evidence_refs") or [])]
    decisions = [str(item) for item in (projection.get("decisions") or [])]

    artifacts_raw = projection.get("artifacts") or []
    artifacts: list[JsonValue] = []
    for item in artifacts_raw:
        if not isinstance(item, Mapping):
            raise AnalysisError("Artefakt misji musi być mapą")
        artifacts.append(
            cast(
                JsonValue,
                {
                    "name": str(item.get("name", "")),
                    "sha256": str(item.get("sha256", "") or ""),
                    "produced_by": str(item.get("produced_by", "") or ""),
                },
            )
        )

    def _ids(key: str) -> list[str]:
        return sorted(
            str(entry.get("id", ""))
            for entry in (projection.get(key) or [])
            if isinstance(entry, Mapping) and entry.get("id")
        )

    open_blockers = _ids("blockers")
    open_questions = _ids("open_questions")

    # A completed skill should have left at least one evidence reference
    # mentioning it. Absence is a provenance gap, not a formatting detail.
    per_skill: list[JsonValue] = []
    gaps: list[str] = []
    for skill_id in completed:
        matching = sorted(ref for ref in evidence_refs if skill_id in ref)
        produced = sorted(
            str(row["name"])
            for row in cast(list[dict[str, Any]], artifacts)
            if row["produced_by"] == skill_id
        )
        if not matching:
            gaps.append(skill_id)
        per_skill.append(
            cast(
                JsonValue,
                {
                    "skill_id": skill_id,
                    "evidence_refs": cast(list[JsonValue], matching),
                    "evidence_ref_count": len(matching),
                    "artifacts": cast(list[JsonValue], produced),
                    "has_evidence": bool(matching),
                },
            )
        )

    contradictory = sorted(set(completed) & set(failed))

    findings: list[str] = []
    if gaps:
        findings.append("completed-skill-without-evidence")
    if contradictory:
        findings.append("skill-both-completed-and-failed")
    if open_blockers:
        findings.append("unresolved-blockers")
    if open_questions:
        findings.append("unresolved-questions")

    return {
        "completed_skill_count": len(completed),
        "completed_skills": cast(list[JsonValue], completed),
        "failed_skills": cast(list[JsonValue], sorted(failed)),
        "per_skill_provenance": cast(list[JsonValue], per_skill),
        "evidence_ref_count": len(evidence_refs),
        "artifact_count": len(artifacts),
        "artifacts": cast(list[JsonValue], artifacts),
        "recorded_decision_count": len(decisions),
        "completed_skills_without_evidence": cast(list[JsonValue], sorted(gaps)),
        "skills_both_completed_and_failed": cast(list[JsonValue], contradictory),
        "open_blocker_ids": cast(list[JsonValue], open_blockers),
        "open_question_ids": cast(list[JsonValue], open_questions),
        "trace_findings": cast(list[JsonValue], sorted(findings)),
        "event_stream_available": False,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie odczytano metryk ani tras z systemu zewnętrznego -- metrics.read nie należy do "
                "narzędzi tego skilla i nie ma skonfigurowanego providera zewnętrznego.",
                "Nie odtworzono hash-chain zdarzeń -- MissionContext go nie zawiera i nie jest zmyślany.",
                "Nie zadeklarowano, że tracing jest zdrowy; raportowana jest zawartość realnych rekordów.",
            ],
        ),
        "capability_scope": "read_only_mission_provenance_reconstruction_only",
    }


# --- god-layer.mission-command --------------------------------------------


def build_mission_command_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Typed coordination read-out over real mission state.

    Deliberately NOT a router. It selects no skill, proposes no next skill and
    ranks no candidate -- RuntimeV2's resolver and DAG remain the sole routing
    authority. This reports the mission's coordination posture only.
    """
    goal = str(projection.get("goal") or "")
    if not goal.strip():
        raise AnalysisError("Brak celu misji -- odczyt koordynacyjny byłby zgadywaniem")
    completed = [str(item) for item in (projection.get("completed_skills") or [])]
    failed = [str(item) for item in (projection.get("failed_skills") or [])]
    blockers = projection.get("blockers") or []
    questions = projection.get("open_questions") or []
    decisions = [str(item) for item in (projection.get("decisions") or [])]

    blocker_ids = sorted(
        str(item.get("id", "")) for item in blockers if isinstance(item, Mapping) and item.get("id")
    )
    question_ids = sorted(
        str(item.get("id", "")) for item in questions if isinstance(item, Mapping) and item.get("id")
    )

    if failed:
        posture = "REMEDIATION_REQUIRED"
    elif blocker_ids:
        posture = "BLOCKED_PENDING_RESOLUTION"
    elif question_ids:
        posture = "AWAITING_USER_INPUT"
    elif completed:
        posture = "PROGRESSING"
    else:
        posture = "NOT_STARTED"

    return {
        "goal": goal,
        "coordination_posture": posture,
        "completed_skill_count": len(completed),
        "completed_skills": cast(list[JsonValue], completed),
        "failed_skills": cast(list[JsonValue], sorted(failed)),
        "open_blocker_ids": cast(list[JsonValue], blocker_ids),
        "open_question_ids": cast(list[JsonValue], question_ids),
        "recorded_decision_count": len(decisions),
        "routing_authority": "runtime_v2.resolver",
        "selects_next_skill": False,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie wybrano następnego skilla -- routing należy wyłącznie do RuntimeV2.",
                "Nie zmieniono grafu DAG, uprawnień ani stanu misji.",
                "Nie rozwiązano żadnego blockera ani pytania -- wyłącznie je zaraportowano.",
            ],
        ),
        "capability_scope": "read_only_mission_coordination_readout_only",
    }


# --- incident.command -----------------------------------------------------

_SEVERITY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "SEV1",
        (
            "data loss",
            "data corruption",
            "utrata danych",
            "production down",
            "produkcja nie dziala",
            "produkcja nie działa",
            "total outage",
            "security breach",
            "naruszenie bezpieczenstwa",
            "naruszenie bezpieczeństwa",
        ),
    ),
    (
        "SEV2",
        (
            "outage",
            "awaria",
            "unavailable",
            "niedostepn",
            "niedostępn",
            "elevated error rate",
            "podwyzszony poziom bledow",
            "podwyższony poziom błędów",
        ),
    ),
    (
        "SEV3",
        ("degraded", "degradacja", "slow", "wolne", "latency", "opoznien", "opóźnien"),
    ),
)


def build_incident_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Deterministic incident classification from explicit inputs.

    Classifies and plans. Never claims a mitigation was carried out -- no
    mitigation capability is backed in this repository.
    """
    requirements = _requirements(projection)
    if not requirements:
        raise AnalysisError("Brak opisu incydentu -- klasyfikacja byłaby zgadywaniem")

    joined = " ".join(requirements).lower()
    severity = "SEV4"
    matched_terms: list[str] = []
    for level, terms in _SEVERITY_RULES:
        hits = sorted({term for term in terms if term in joined})
        if hits:
            severity = level
            matched_terms = hits
            break

    signals = {
        "mentions_customer_impact": any(
            term in joined for term in ("customer", "user", "klient", "uzytkownik", "użytkownik")
        ),
        "mentions_data_integrity": any(
            term in joined
            for term in ("data", "dane", "corrupt", "integrity", "integralnosc", "integralność")
        ),
        "mentions_security": any(
            term in joined for term in ("security", "breach", "bezpieczen", "bezpieczeń", "exploit")
        ),
        "mentions_rollback": any(term in joined for term in ("rollback", "revert", "wycof")),
    }

    plan: list[JsonValue] = []
    for index, requirement in enumerate(requirements):
        plan.append(
            cast(
                JsonValue,
                {
                    "order": index + 1,
                    "reported_symptom": requirement,
                    "required_evidence": "Realny artefakt lub wynik komendy potwierdzający obserwację.",
                    "status": "PLANNED",
                },
            )
        )

    return {
        "severity": severity,
        "severity_matched_terms": cast(list[JsonValue], matched_terms),
        "signals": cast(dict[str, JsonValue], signals),
        "reported_symptom_count": len(requirements),
        "response_plan": cast(list[JsonValue], plan),
        "executed_mitigations": cast(list[JsonValue], []),
        "mitigation_capability_backing": "UNBACKED",
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie wykonano żadnej akcji naprawczej -- każdy krok planu ma status PLANNED.",
                "Nie odczytano metryk ani alertów -- metrics.read nie należy do narzędzi tego skilla.",
                "Nie zadeklarowano, że incydent został rozwiązany.",
            ],
        ),
        "capability_scope": "deterministic_incident_classification_only",
    }


# --- agents.orchestration -------------------------------------------------


def build_orchestration_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Bounded validation of the real registered skill/agent topology.

    Reports what is registered and what is executable. Never routes.
    """
    root, snapshot = _resolved_root(projection)
    registry = _read_yaml(root, "registry/skills.registry.yaml")
    if not isinstance(registry, dict) or not isinstance(registry.get("skills"), list):
        raise AnalysisError("Brak czytelnego registry skillsów -- topologia byłaby zgadywaniem")

    agents: list[JsonValue] = []
    for entry in registry["skills"]:
        if not isinstance(entry, dict) or "id" not in entry:
            raise AnalysisError("Wpis registry wymaga pola 'id'")
        skill_id = str(entry["id"])
        contract_present = (root / "skills" / skill_id / "contract.v2.yaml").is_file()
        agents.append(
            cast(
                JsonValue,
                {
                    "skill_id": skill_id,
                    "permission": str(entry.get("permission", "")),
                    "declared_tools": cast(
                        list[JsonValue], sorted(str(item) for item in (entry.get("tools") or []))
                    ),
                    "native_contract_present": contract_present,
                },
            )
        )

    rows = cast(list[dict[str, Any]], agents)
    without_contract = sorted(str(item["skill_id"]) for item in rows if not item["native_contract_present"])

    return _base(snapshot) | {
        "registered_agent_count": len(agents),
        "agents": cast(list[JsonValue], agents),
        "agents_without_native_contract": cast(list[JsonValue], without_contract),
        "routing_authority": "runtime_v2.resolver",
        "performs_routing": False,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie wybrano ani nie uruchomiono żadnego agenta -- routing należy do RuntimeV2.",
                "Nie zmodyfikowano registry ani żadnego kontraktu.",
                "Nie zadeklarowano, że agent działa poprawnie; sprawdzono wyłącznie rejestrację.",
            ],
        ),
        "capability_scope": "read_only_agent_topology_inspection_only",
    }


# --- cost.token-governance -----------------------------------------------


def build_token_budget_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Exact arithmetic over the mission's real Budget and TokenUsage.

    Token accounting is pure integer arithmetic, so it is reproducible exactly.
    Cost is declared as a float on Budget, so it is converted to integer micros
    once, deterministically, and every later comparison stays integral -- that
    keeps the replay byte-identical instead of depending on float formatting.

    A hard budget violation is reported as a violation. The spec routes
    budget_violations to a mission blocker, so an overrun cannot become PASS.
    """
    budget = projection.get("budget")
    usage = projection.get("token_usage")
    if not isinstance(budget, Mapping) or not isinstance(usage, Mapping):
        raise AnalysisError("Brak budżetu lub zużycia tokenów -- arytmetyka byłaby zgadywaniem")

    def _int(source: Mapping[str, Any], key: str) -> int:
        raw = source.get(key)
        if raw is None:
            return 0
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise AnalysisError(f"Pole {key} musi być liczbą całkowitą, otrzymano {type(raw).__name__}")
        return raw

    maximum_tokens = _int(budget, "maximum_tokens")
    prompt_tokens = _int(usage, "prompt_tokens")
    completion_tokens = _int(usage, "completion_tokens")
    recorded_total = _int(usage, "total_tokens")
    computed_total = prompt_tokens + completion_tokens

    raw_cost = budget.get("maximum_cost")
    if raw_cost is not None and not isinstance(raw_cost, int | float):
        raise AnalysisError("maximum_cost musi być liczbą albo null")
    maximum_cost_micros = None if raw_cost is None else int(round(float(raw_cost) * 1_000_000))

    violations: list[str] = []
    token_remaining: int | None = None
    token_utilisation_ppm: int | None = None
    if maximum_tokens > 0:
        token_remaining = maximum_tokens - computed_total
        token_utilisation_ppm = (computed_total * 1_000_000) // maximum_tokens
        if computed_total > maximum_tokens:
            violations.append("token-budget-exceeded")
    else:
        violations.append("no-enforceable-token-budget")

    # A recorded total that disagrees with prompt+completion means the usage
    # record itself is untrustworthy; it must not be silently normalised away.
    if recorded_total not in {0, computed_total}:
        violations.append("token-usage-total-inconsistent")

    return {
        "maximum_tokens": maximum_tokens,
        "maximum_cost_micros": maximum_cost_micros,
        "cost_budget_configured": maximum_cost_micros is not None,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "computed_total_tokens": computed_total,
        "recorded_total_tokens": recorded_total,
        "token_remaining": token_remaining,
        "token_utilisation_ppm": token_utilisation_ppm,
        "measured_cost_micros": None,
        "budget_violations": cast(list[JsonValue], sorted(set(violations))),
        "arithmetic": "exact_integer",
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zmieniono budżetu ani limitów -- to wyłącznie odczyt i arytmetyka.",
                "Nie zmierzono realnego kosztu USD -- brak backingu rozliczeń; pole pozostaje null.",
                "Nie użyto arytmetyki zmiennoprzecinkowej w porównaniach, żeby replay był dokładny.",
            ],
        ),
        "capability_scope": "deterministic_budget_arithmetic_only",
    }


# --- model.reasoning-router ----------------------------------------------


def build_model_routing_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Deterministic evaluation over explicitly configured model metadata.

    Any property the configuration does not state is UNKNOWN. This builder never
    asserts model quality, latency or capability it has not been given.
    """
    facts = projection.get("known_facts")
    catalogue = facts.get("model.catalogue") if isinstance(facts, Mapping) else None
    if not isinstance(catalogue, list) or not catalogue:
        raise AnalysisError(
            "Brak skonfigurowanego katalogu modeli (known_facts['model.catalogue']) "
            "-- routing modelowy byłby zgadywaniem"
        )

    requirements = _requirements(projection)
    required_caps = sorted(
        {
            token.lower()
            for requirement in requirements
            for token in re.findall(
                r"\b(vision|tools|json|long_context|streaming|reasoning)\b", requirement.lower()
            )
        }
    )

    models: list[JsonValue] = []
    for entry in catalogue:
        if not isinstance(entry, Mapping) or "id" not in entry:
            raise AnalysisError("Wpis katalogu modeli wymaga pola 'id'")
        declared = entry.get("capabilities")
        declared_caps = sorted(str(item).lower() for item in declared) if isinstance(declared, list) else []
        missing = sorted(set(required_caps) - set(declared_caps)) if required_caps else []
        if not isinstance(declared, list):
            eligibility = "UNKNOWN"
        elif missing:
            eligibility = "INELIGIBLE"
        else:
            eligibility = "ELIGIBLE"
        models.append(
            cast(
                JsonValue,
                {
                    "model_id": str(entry["id"]),
                    "declared_capabilities": cast(list[JsonValue], declared_caps),
                    "capabilities_declared": isinstance(declared, list),
                    "missing_required_capabilities": cast(list[JsonValue], missing),
                    "eligibility": eligibility,
                    "measured_quality": None,
                    "measured_latency_ms": None,
                },
            )
        )

    rows = cast(list[dict[str, Any]], models)
    eligible = sorted(str(item["model_id"]) for item in rows if item["eligibility"] == "ELIGIBLE")
    unknown = sorted(str(item["model_id"]) for item in rows if item["eligibility"] == "UNKNOWN")
    findings: list[str] = []
    if required_caps and not eligible:
        findings.append("no-model-satisfies-required-capabilities")
    if unknown:
        findings.append("model-capabilities-undeclared")

    return {
        "required_capabilities": cast(list[JsonValue], required_caps),
        "catalogue_size": len(models),
        "models": cast(list[JsonValue], models),
        "eligible_models": cast(list[JsonValue], eligible),
        "unknown_capability_models": cast(list[JsonValue], unknown),
        "routing_findings": cast(list[JsonValue], sorted(findings)),
        "selection_authority": "runtime_v2.resolver",
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie wywołano żadnego modelu ani API dostawcy.",
                "Nie zadeklarowano jakości ani opóźnienia modelu -- pola pomiarowe pozostają null.",
                "Nie wybrano modelu dla misji; eligibility to filtr deklaracji, nie decyzja routingu.",
            ],
        ),
        "capability_scope": "deterministic_declared_model_metadata_evaluation_only",
    }


# --- prompt.contract-engineering -----------------------------------------

_MODAL_REQUIRED = ("must", "shall", "required", "musi", "wymagane", "należy", "nalezy")
_MODAL_OPTIONAL = ("may", "should", "optional", "może", "moze", "opcjonalnie", "powinien")
_NEGATION = ("must not", "never", "nie może", "nie moze", "zabronione", "forbidden")


def build_prompt_contract_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Deterministic requirement/constraint extraction from explicit inputs.

    Detects contradictions between clauses and requirements that carry no
    acceptance criterion. Extraction is lexical and stated as such.
    """
    requirements = _requirements(projection)
    if not requirements:
        raise AnalysisError("Brak wejściowych klauzul kontraktu -- ekstrakcja byłaby zgadywaniem")

    clauses: list[JsonValue] = []
    for index, requirement in enumerate(requirements):
        lowered = requirement.lower()
        obligation = "UNSPECIFIED"
        if any(term in lowered for term in _NEGATION):
            obligation = "PROHIBITED"
        elif any(term in lowered for term in _MODAL_REQUIRED):
            obligation = "REQUIRED"
        elif any(term in lowered for term in _MODAL_OPTIONAL):
            obligation = "OPTIONAL"
        has_acceptance = bool(
            re.search(
                r"\b(when|then|given|verified|measured|assert|test|kiedy|wtedy|zweryfikowan|zmierzon)\w*\b",
                lowered,
            )
        )
        clauses.append(
            cast(
                JsonValue,
                {
                    "index": index,
                    "clause": requirement,
                    "obligation": obligation,
                    "has_acceptance_criterion": has_acceptance,
                    "subject_terms": cast(
                        list[JsonValue],
                        sorted({item for item in re.findall(r"\b[a-z]{4,}\b", lowered)})[:12],
                    ),
                },
            )
        )

    rows = cast(list[dict[str, Any]], clauses)
    conflicts: list[JsonValue] = []
    for left in rows:
        for right in rows:
            if left["index"] >= right["index"]:
                continue
            shared = sorted(set(left["subject_terms"]) & set(right["subject_terms"]))
            opposed = {left["obligation"], right["obligation"]} == {"REQUIRED", "PROHIBITED"}
            if opposed and shared:
                conflicts.append(
                    cast(
                        JsonValue,
                        {
                            "left_index": left["index"],
                            "right_index": right["index"],
                            "shared_subject_terms": cast(list[JsonValue], shared),
                            "reason": "Jedna klauzula wymaga tego, czego druga zabrania.",
                        },
                    )
                )

    without_acceptance = sorted(int(item["index"]) for item in rows if not item["has_acceptance_criterion"])
    unspecified = sorted(int(item["index"]) for item in rows if item["obligation"] == "UNSPECIFIED")

    findings: list[str] = []
    if conflicts:
        findings.append("conflicting-clauses")
    if without_acceptance:
        findings.append("missing-acceptance-criteria")
    if unspecified:
        findings.append("unspecified-obligation")

    return {
        "clause_count": len(clauses),
        "clauses": cast(list[JsonValue], clauses),
        "conflicts": cast(list[JsonValue], conflicts),
        "clauses_without_acceptance_criterion": cast(list[JsonValue], without_acceptance),
        "clauses_with_unspecified_obligation": cast(list[JsonValue], unspecified),
        "contract_findings": cast(list[JsonValue], sorted(findings)),
        "extraction_method": "lexical_deterministic",
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie przepisano ani nie poprawiono żadnej klauzuli.",
                "Nie wywnioskowano intencji autora -- ekstrakcja jest leksykalna i tak oznaczona.",
                "Nie uznano kontraktu za kompletny; brak kryterium akceptacji jest raportowany.",
            ],
        ),
        "capability_scope": "deterministic_contract_clause_extraction_only",
    }


# --- fail-closed skills ---------------------------------------------------
#
# These three cover capabilities this repository does not have. They are still
# native executors: the analysis they *can* do is real, and the operation they
# cannot do returns an explicit EXECUTOR_MISSING rather than a plausible PASS.
# Whether an invocation is asking for analysis or for execution is decided
# lexically from the requirements, and the decision is recorded in the output so
# it can be audited.


def _capability_backing_value(tool_id: str) -> str:
    """Current backing of one capability, straight from the matrix."""
    from app.capability_backing import capability_backing

    return capability_backing()[tool_id].backing.value


def _backing_report(capabilities: tuple[str, ...]) -> dict[str, JsonValue]:
    from app.capability_backing import capability_backing

    matrix = capability_backing()
    rows: list[JsonValue] = []
    missing: list[str] = []
    for tool_id in capabilities:
        entry = matrix[tool_id]
        if not entry.is_backed:
            missing.append(tool_id)
        rows.append(
            cast(
                JsonValue,
                {
                    "capability": tool_id,
                    "backing": entry.backing.value,
                    "implementation": entry.implementation,
                    "rationale": entry.rationale,
                },
            )
        )
    return {
        "required_capabilities": cast(list[JsonValue], rows),
        "missing_capabilities": cast(list[JsonValue], sorted(missing)),
    }


def _release_non_action(missing: list[Any]) -> str:
    """State why no deployment happened without naming a backed capability as absent."""
    if missing:
        names = ", ".join(sorted(str(item) for item in missing))
        return f"Nie wykonano żadnego wdrożenia -- {names} nie ma implementacji."
    return "Nie wykonano żadnego wdrożenia -- ten skill nie wykonuje wdrożeń, tylko analizuje gotowość."


def _release_analysis(
    projection: Mapping[str, Any],
    *,
    capabilities: tuple[str, ...],
    environment: str,
    requires_approval: bool,
) -> dict[str, JsonValue]:
    root, snapshot = _resolved_root(projection)
    requirements = _requirements(projection)
    if not requirements:
        raise AnalysisError("Brak jawnych wymagań wydania -- analiza byłaby zgadywaniem")

    workflow = _read_yaml(root, ".github/workflows/ci.yml")
    workflow_jobs: list[str] = []
    if isinstance(workflow, dict) and isinstance(workflow.get("jobs"), dict):
        workflow_jobs = sorted(str(item) for item in workflow["jobs"])
    dockerfile_present = (root / "Dockerfile").is_file()
    compose_file = f"docker-compose.{environment}.yml"
    compose_present = (root / compose_file).is_file() or (root / "docker-compose.yml").is_file()

    readiness = {
        "ci_workflow_present": bool(workflow_jobs),
        "ci_job_count": len(workflow_jobs),
        "dockerfile_present": dockerfile_present,
        "compose_definition_present": compose_present,
        "migrations_present": bool(_tracked(root, "migrations")),
    }
    readiness_gaps = sorted(key for key, value in readiness.items() if value is False)

    backing = _backing_report(capabilities)
    execution_requested = _matched_intent(_EXECUTION_INTENT, requirements)
    missing = cast(list[Any], backing["missing_capabilities"])

    if execution_requested and missing:
        execution_status = "EXECUTOR_MISSING"
    elif execution_requested:
        execution_status = "REQUIRES_APPROVAL" if requires_approval else "READY"
    else:
        execution_status = "NOT_REQUESTED"

    return _base(snapshot) | {
        "target_environment": environment,
        "ci_jobs": cast(list[JsonValue], workflow_jobs),
        "readiness": cast(dict[str, JsonValue], readiness),
        "readiness_gaps": cast(list[JsonValue], readiness_gaps),
        "execution_requested": cast(list[JsonValue], execution_requested),
        "execution_status": execution_status,
        "requires_approval": requires_approval,
        "deployment_performed": False,
        "deployment_verified": False,
        **backing,
        "blocking_reasons": cast(
            list[JsonValue],
            sorted(f"missing-capability:{item}" for item in missing) if execution_requested else [],
        ),
        "non_actions": cast(
            list[JsonValue],
            [
                # Names only the capabilities that are genuinely missing. Listing
                # every declared capability was wrong: rollback.execute is BACKED,
                # so the production variant of this sentence asserted something
                # false about this repository. Evidence text is evidence too.
                _release_non_action(missing),
                "Nie zweryfikowano żadnego środowiska po wdrożeniu.",
                "deployment_performed i deployment_verified pozostają false i nie mogą być podniesione.",
            ],
        ),
        "capability_scope": "read_only_release_readiness_analysis_only",
    }


def build_preview_release_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Real preview readiness. Deployment execution fails closed -- unbacked."""
    return _release_analysis(
        projection,
        capabilities=("deploy.preview", "health.check"),
        environment="preview",
        requires_approval=False,
    )


def build_production_release_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Real production readiness. Never claims a production deploy occurred."""
    return _release_analysis(
        projection,
        capabilities=("deploy.production", "health.check", "rollback.execute"),
        environment="production",
        requires_approval=True,
    )


# Named separately because it is a durable fact about this repository, not a
# lookup into the capability matrix: no isolation mechanism (namespaces,
# containers, seccomp) is implemented here at all.
_SANDBOX_ISOLATION_GAP = "missing-isolation-backing:sandbox"


def build_sandbox_execution_analysis(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Sandbox posture. Execution always fails closed: no sandbox backing exists.

    Arbitrary shell access is explicitly *not* treated as sandbox backing. A
    sandbox is an isolation guarantee; a shell is the absence of one.
    """
    requirements = _requirements(projection)
    if not requirements:
        raise AnalysisError("Brak jawnego żądania sandboxa -- analiza byłaby zgadywaniem")

    backing = _backing_report(("shell.run",))
    missing = cast(list[Any], backing["missing_capabilities"])
    execution_requested = _matched_intent(_SANDBOX_EXECUTION_INTENT, requirements)

    return {
        "execution_requested": cast(list[JsonValue], execution_requested),
        "sandbox_backing": "UNBACKED",
        "execution_status": "EXECUTOR_MISSING" if execution_requested else "NOT_REQUESTED",
        "isolation_guarantees": cast(list[JsonValue], []),
        "shell_is_not_a_sandbox": True,
        "command_executed": False,
        **backing,
        # The blocking reason here is isolation, not process execution. Backing
        # shell.run makes a process runnable; it does not make it contained, so
        # this reason must survive shell.run becoming BACKED. Deriving the list
        # from missing capabilities alone would let an unrelated capability
        # landing in the matrix silently empty it while execution_status still
        # reads EXECUTOR_MISSING.
        "blocking_reasons": cast(
            list[JsonValue],
            sorted(
                {
                    *(f"missing-capability:{item}" for item in missing),
                    _SANDBOX_ISOLATION_GAP,
                }
            )
            if execution_requested
            else [],
        ),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie uruchomiono żadnej komendy ani skryptu.",
                "Nie utworzono żadnego środowiska izolowanego -- brak implementacji sandboxa.",
                "Dostęp do powłoki nie jest traktowany jako dowód izolacji.",
            ],
        ),
        "capability_scope": "fail_closed_sandbox_posture_only",
    }


# --- spec registry --------------------------------------------------------
#
# Consumed by engine.BoundedAnalysisExecutor and by the mechanical postcondition
# dispatcher. Kept here so that adding a skill is one entry plus one builder,
# and so the engine never needs to know any individual skill's shape.
#
# `blocking_key` names the field whose non-empty value means the analysis found
# something that must not be reported as a clean PASS. That is how a budget
# overrun, a missing deployment capability or a contract contradiction becomes a
# mission blocker instead of a green result.

BOUNDED_ANALYSIS_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "skill_id": "systems.architecture",
        "output_key": "architecture_analysis",
        "builder": build_architecture_analysis,
        "required_paths": ("repository",),
        "command": "git rev-parse --show-toplevel && cat pyproject.toml && git ls-files -- app",
        "decision": "Topologię architektury odczytano z realnych modułów i manifestów.",
        "complete_reason": "Analiza architektury jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "contradictions",
        "blocker_reason": "Sprzeczności między realnymi artefaktami:",
    },
    {
        "skill_id": "database.data-architecture",
        "output_key": "data_architecture_analysis",
        "builder": build_data_architecture_analysis,
        "required_paths": ("repository",),
        "command": "git ls-files -- migrations && cat alembic.ini",
        "decision": "Relacje schematu i migracji odczytano z realnych źródeł.",
        "complete_reason": "Analiza architektury danych jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "structural_findings",
        "blocker_reason": "Strukturalne problemy migracji:",
    },
    {
        "skill_id": "distributed-systems.design",
        "output_key": "distributed_topology_analysis",
        "builder": build_distributed_topology_analysis,
        "required_paths": ("repository",),
        "command": "cat docker-compose.yml docker-compose.production.yml",
        "decision": "Topologię usług odczytano z realnych plików compose.",
        "complete_reason": "Analiza topologii rozproszonej jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "services_without_healthcheck",
        "blocker_reason": "Usługi bez zadeklarowanego healthcheck:",
    },
    {
        "skill_id": "security.application-defense",
        "output_key": "security_posture_analysis",
        "builder": build_security_posture_analysis,
        "required_paths": ("repository",),
        "command": "cat app/security.py app/main.py",
        "decision": "Obecność kontroli bezpieczeństwa sprawdzono w realnym kodzie.",
        "complete_reason": "Analiza kontroli bezpieczeństwa jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "absent_controls",
        "blocker_reason": "Brakujące kontrole bezpieczeństwa:",
    },
    {
        "skill_id": "sre.reliability-engineering",
        "output_key": "reliability_analysis",
        "builder": build_reliability_analysis,
        "required_paths": ("repository",),
        "command": "cat app/main.py && git ls-files -- probes",
        "decision": "Mechanizmy odporności odczytano z realnej konfiguracji.",
        "complete_reason": "Analiza niezawodności jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "absent_mechanisms",
        "blocker_reason": "Brakujące mechanizmy odzyskiwania:",
    },
    {
        "skill_id": "migration.zero-downtime",
        "output_key": "migration_safety_analysis",
        "builder": build_migration_safety_analysis,
        "required_paths": ("repository",),
        "command": "git ls-files -- migrations",
        "decision": "Ryzyko migracji oceniono na podstawie realnych źródeł migracji.",
        "complete_reason": "Analiza bezpieczeństwa migracji jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "migrations_with_unmitigated_hazards",
        "blocker_reason": "Migracje z niezmitygowanym ryzykiem blokady:",
    },
    {
        "skill_id": "observability.execution-tracing",
        "output_key": "execution_trace_analysis",
        "builder": build_execution_trace_analysis,
        "required_paths": ("completed_skills",),
        "command": "runtime_v2:mission-provenance-readout",
        "decision": "Proweniencję misji zrekonstruowano z realnego stanu MissionContext.",
        "complete_reason": "Rekonstrukcja śladu wykonania jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "trace_findings",
        "blocker_reason": "Luki w śladzie wykonania:",
    },
    {
        "skill_id": "god-layer.mission-command",
        "output_key": "mission_command_analysis",
        "builder": build_mission_command_analysis,
        "required_paths": ("goal",),
        "command": "runtime_v2:mission-state-readout",
        "decision": "Postawę koordynacyjną misji odczytano z realnego stanu.",
        "complete_reason": "Odczyt koordynacyjny misji jest kompletny i mechanicznie odtwarzalny.",
        "blocking_key": "open_blocker_ids",
        "blocker_reason": "Otwarte blockery misji:",
    },
    {
        "skill_id": "incident.command",
        "output_key": "incident_analysis",
        "builder": build_incident_analysis,
        "required_paths": ("requirements",),
        "command": "deterministic:incident-classification",
        "decision": "Incydent sklasyfikowano deterministycznie z jawnych objawów.",
        "complete_reason": "Klasyfikacja incydentu i plan odpowiedzi są kompletne.",
        "blocking_key": None,
    },
    {
        "skill_id": "agents.orchestration",
        "output_key": "orchestration_analysis",
        "builder": build_orchestration_analysis,
        "required_paths": ("repository",),
        "command": "cat registry/skills.registry.yaml",
        "decision": "Topologię zarejestrowanych agentów odczytano z realnego registry.",
        "complete_reason": "Walidacja topologii agentów jest kompletna i mechanicznie odtwarzalna.",
        "blocking_key": "agents_without_native_contract",
        "blocker_reason": "Agenci bez natywnego kontraktu:",
    },
    {
        "skill_id": "cost.token-governance",
        "output_key": "token_budget_analysis",
        "builder": build_token_budget_analysis,
        "required_paths": ("budget", "token_usage"),
        "command": "deterministic:integer-budget-arithmetic",
        "decision": "Zużycie budżetu policzono dokładną arytmetyką całkowitoliczbową.",
        "complete_reason": "Rozliczenie budżetu tokenów jest kompletne i dokładne.",
        "blocking_key": "budget_violations",
        "blocker_reason": "Naruszenia budżetu:",
    },
    {
        "skill_id": "model.reasoning-router",
        "output_key": "model_routing_analysis",
        "builder": build_model_routing_analysis,
        "required_paths": ("known_facts",),
        "command": "deterministic:declared-model-metadata-evaluation",
        "decision": "Kwalifikację modeli policzono wyłącznie z zadeklarowanych metadanych.",
        "complete_reason": "Ocena metadanych modeli jest kompletna i deterministyczna.",
        "blocking_key": "routing_findings",
        "blocker_reason": "Problemy kwalifikacji modeli:",
    },
    {
        "skill_id": "prompt.contract-engineering",
        "output_key": "prompt_contract_analysis",
        "builder": build_prompt_contract_analysis,
        "required_paths": ("requirements",),
        "command": "deterministic:lexical-clause-extraction",
        "decision": "Klauzule kontraktu wyekstrahowano deterministycznie z jawnych wejść.",
        "complete_reason": "Ekstrakcja kontraktu promptu jest kompletna i deterministyczna.",
        "blocking_key": "contract_findings",
        "blocker_reason": "Problemy kontraktu:",
    },
    {
        "skill_id": "agents.sandbox-execution",
        "output_key": "sandbox_execution_analysis",
        "builder": build_sandbox_execution_analysis,
        "required_paths": ("requirements",),
        "command": "fail-closed:sandbox-backing-check",
        "decision": "Sprawdzono backing sandboxa; wykonanie pozostaje niemożliwe.",
        "complete_reason": "Ocena postawy sandboxa jest kompletna; wykonanie jest jawnie niemożliwe.",
        "blocking_key": "blocking_reasons",
        "blocker_reason": "Brak backingu wykonania sandboxa:",
    },
    {
        "skill_id": "release.preview",
        "output_key": "preview_release_analysis",
        "builder": build_preview_release_analysis,
        "required_paths": ("repository", "requirements"),
        "command": "cat .github/workflows/ci.yml && fail-closed:deploy-backing-check",
        "decision": "Gotowość preview oceniono z realnej konfiguracji CI i build.",
        "complete_reason": "Analiza gotowości preview jest kompletna; wdrożenie pozostaje niemożliwe.",
        "blocking_key": "blocking_reasons",
        "blocker_reason": "Brak backingu wdrożenia preview:",
    },
    {
        "skill_id": "release.production",
        "output_key": "production_release_analysis",
        "builder": build_production_release_analysis,
        "required_paths": ("repository", "requirements"),
        "command": "cat .github/workflows/ci.yml && fail-closed:deploy-backing-check",
        "decision": "Gotowość produkcji oceniono z realnej konfiguracji CI i build.",
        "complete_reason": "Analiza gotowości produkcji jest kompletna; wdrożenie pozostaje niemożliwe.",
        "blocking_key": "blocking_reasons",
        "blocker_reason": "Brak backingu wdrożenia produkcyjnego:",
    },
)
