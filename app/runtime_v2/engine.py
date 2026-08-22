from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Protocol, cast

import yaml
from pydantic import ValidationError

from app.registry_compiler import ManifestSkilla, Registry, RegistryError, compile_registry
from app.runtime_v2.analysis import BOUNDED_ANALYSIS_DEFINITIONS
from app.runtime_v2.contracts import (
    ApprovalGrant,
    AssertionRule,
    Blocker,
    CompletionCriterion,
    EvidenceAuthority,
    EvidencePromotionRequest,
    EvidenceRequirement,
    EvidenceSubmission,
    ExecutionEvent,
    ExecutionMode,
    FailureMode,
    GraphNode,
    HostActionRequest,
    JsonValue,
    MessageClassification,
    MissionContext,
    MissionMemoryPatch,
    MissionResumeCommand,
    MissionRunResult,
    MissionState,
    Permission,
    Prerequisite,
    RankedCandidate,
    ResolveResult,
    ResumeInputKind,
    RollbackExecutionReceipt,
    RollbackRequest,
    RoutingAction,
    SessionMode,
    SkillContractV2,
    SkillGraph,
    SkillResult,
    SkillStatus,
    TokenUsage,
    TransitionContract,
    TransitionIntent,
    TransitionType,
    TriggerRule,
    TruthStatus,
    TypedField,
    VerifiedEvidence,
)
from app.runtime_v2.god_layer import (
    DEFAULT_CONSTITUTION_PATH,
    NATIVE_CONTROL_BY_CHECK,
    NATIVE_CONTROL_SPECS,
    ConstitutionSnapshot,
    GodLayerBackingError,
    NativeControlSpec,
    build_anti_drift,
    build_operator_intent,
    build_session_mode,
    is_stop_command,
    load_locked_constitution,
)
from app.runtime_v2.policy import PolicyInput, RuntimePolicyEngine

PERMISSION_RANK = {
    Permission.GREEN: 0,
    Permission.YELLOW: 1,
    Permission.RED: 2,
    Permission.BLACK: 3,
}
AUTHORITY_RANK = {
    EvidenceAuthority.CLAIMED: 0,
    EvidenceAuthority.ARTIFACT_PRESENT: 1,
    EvidenceAuthority.MECHANICALLY_VERIFIED: 2,
    EvidenceAuthority.INDEPENDENTLY_VERIFIED: 3,
}
ZERO_HASH = "0" * 64
DEFAULT_ROLLBACK_EXECUTOR = object()
PATCH_PATHS = {
    "add_constraints",
    "add_requirements",
    "add_decisions",
    "merge_known_facts",
    "add_artifacts",
    "add_evidence_refs",
    "add_open_questions",
    "add_blockers",
    "resolve_questions",
    "resolve_blockers",
    "set_pending_host_action",
}
STOP_WORDS = {
    "a",
    "an",
    "and",
    "dla",
    "do",
    "i",
    "in",
    "na",
    "of",
    "or",
    "the",
    "to",
    "w",
    "with",
    "z",
}
SEMANTIC_STOP_WORDS = STOP_WORDS | {
    "be",
    "before",
    "can",
    "every",
    "for",
    "from",
    "it",
    "its",
    "me",
    "my",
    "new",
    "one",
    "properly",
    "so",
    "some",
    "that",
    "this",
    "through",
    "while",
    # Common function words / pronouns / auxiliaries that carry no domain
    # content on their own. Without these, a short clause like "define the
    # error budget so we know when it is unacceptable" has its genuine
    # content words ("error", "budget") diluted by grammatical filler
    # ("we", "know", "when", "is") when measuring catalog-vocabulary
    # coverage, which can misfire the unsupported-domain evidence floor on
    # ordinary short sentences instead of only on genuinely off-catalog ones.
    "am",
    "are",
    "he",
    "her",
    "his",
    "know",
    "only",
    "our",
    "she",
    "them",
    "their",
    "there",
    "they",
    "us",
    "was",
    "were",
    "when",
    "where",
    "who",
    "whom",
    "you",
    "your",
}
VAGUE_ACTIONS = {
    "clean",
    "fix",
    "help",
    "improve",
    "make",
    "prepare",
    "solid",
}


class RuntimeV2Error(ValueError):
    """Błąd rygorystycznego kontraktu Runtime v2."""


class CapabilityError(RuntimeV2Error):
    pass


class ContractError(RuntimeV2Error):
    pass


class GraphCompileError(RuntimeV2Error):
    def __init__(self, code: str, details: str) -> None:
        super().__init__(f"{code}: {details}")
        self.code = code
        self.details = details


class MemoryPatchError(RuntimeV2Error):
    pass


class EvidenceError(RuntimeV2Error):
    pass


class StateTransitionError(RuntimeV2Error):
    pass


def _canonical(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


_NEGATION_CONTRACTIONS = {
    "don't": "do not",
    "doesn't": "does not",
    "didn't": "did not",
    "won't": "will not",
    "wouldn't": "would not",
    "can't": "can not",
    "couldn't": "could not",
    "shouldn't": "should not",
    "isn't": "is not",
    "aren't": "are not",
    "wasn't": "was not",
    "weren't": "were not",
    "hasn't": "has not",
    "haven't": "have not",
    "hadn't": "had not",
    "mustn't": "must not",
}
_NEGATION_CONTRACTION_PATTERN = re.compile(
    "|".join(re.escape(item) for item in sorted(_NEGATION_CONTRACTIONS, key=len, reverse=True))
)
# Casual written English frequently drops the apostrophe ("dont", "wont").
# Every one of these spellings is otherwise not an English word, so a plain
# word-boundary match is unambiguous -- unlike "no"/"without"/"skip", which
# collide with legitimate in-catalog vocabulary and are deliberately not
# treated as negation markers.
_APOSTROPHE_LESS_NEGATION_CONTRACTIONS = {
    key.replace("'", ""): value for key, value in _NEGATION_CONTRACTIONS.items()
}
_APOSTROPHE_LESS_NEGATION_TERMS = sorted(_APOSTROPHE_LESS_NEGATION_CONTRACTIONS, key=len, reverse=True)
_APOSTROPHE_LESS_NEGATION_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(item) for item in _APOSTROPHE_LESS_NEGATION_TERMS) + r")\b"
)


def _expand_negation_contractions(value: str) -> str:
    expanded = _NEGATION_CONTRACTION_PATTERN.sub(lambda match: _NEGATION_CONTRACTIONS[match.group(0)], value)
    return _APOSTROPHE_LESS_NEGATION_PATTERN.sub(
        lambda match: _APOSTROPHE_LESS_NEGATION_CONTRACTIONS[match.group(0)], expanded
    )


def _normalise(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    without_marks = _expand_negation_contractions(without_marks)
    return " ".join(re.findall(r"[a-z0-9]+", without_marks))


def _tokens(value: str) -> set[str]:
    return {item for item in _normalise(value).split() if item not in STOP_WORDS and len(item) > 1}


def _semantic_stem(token: str) -> str:
    if len(token) > 6 and token.endswith("ies"):
        return f"{token[:-3]}y"
    for suffix in ("ing", "ers", "tion", "ed", "es", "s"):
        if len(token) - len(suffix) >= 4 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


def _semantic_tokens(value: str) -> set[str]:
    return {
        _semantic_stem(item)
        for item in _normalise(value).split()
        if item not in SEMANTIC_STOP_WORDS and len(item) > 1
    }


def _concept_matches(task: str, task_tokens: set[str], concept: str) -> bool:
    normal_concept = _normalise(concept)
    if normal_concept and f" {normal_concept} " in f" {_normalise(task)} ":
        return True
    concept_tokens = _semantic_tokens(concept)
    overlap = concept_tokens & task_tokens
    return len(concept_tokens) >= 2 and (
        concept_tokens <= task_tokens or len(overlap) >= min(2, len(concept_tokens))
    )


def _strict_concept_matches(task: str, task_tokens: set[str], concept: str) -> bool:
    normal_concept = _normalise(concept)
    if normal_concept and f" {normal_concept} " in f" {_normalise(task)} ":
        return True
    concept_tokens = _semantic_tokens(concept)
    overlap = concept_tokens & task_tokens
    # 0.9 rather than a flat 0.75: several conflict_rule phrase pairs share
    # 3 of 4 words between their "left" and "right" framing (e.g.
    # "merge despite failed gates" vs "block merge failed gates" share
    # merge/fail/gate and differ only in despite-vs-block) -- a description
    # of ordinary correct behavior can satisfy 75% of both sides at once
    # without ever using the one word that makes them a genuine conflict.
    required = max(2, math.ceil(len(concept_tokens) * 0.9))
    return len(concept_tokens) >= 2 and len(overlap) >= required


def _phrase_present(task: str, phrase: str) -> bool:
    normal_phrase = _normalise(phrase)
    return bool(normal_phrase and f" {normal_phrase} " in f" {_normalise(task)} ")


_CLAUSE_CONNECTOR_PATTERN = re.compile(
    # Connector words require actual whitespace (or the string boundary) on
    # both sides, not just a `\b` word boundary: `\b` also fires at a hyphen,
    # which would otherwise shred a hyphenated compound like
    # "expand-and-backfill" or "read-after-write" into meaningless fragments.
    r"(?:(?<=\s)|^)(?:and then|then|before|while|after|plus|oraz|and|also|additionally|next|separately|"
    r"as well as|furthermore|moreover)(?:(?=\s)|$)|[,;+.!?]",
    re.IGNORECASE,
)


def _fine_clauses(task: str) -> tuple[str, ...]:
    """Splits a request into its finest-grained clause units: sentence
    boundaries, list punctuation and coordinating/additive connectors. Both
    negation scoping and multi-intent decomposition are built on this same
    boundary so a negation marker cannot swallow an unrelated later clause
    that decomposition would otherwise treat as independent."""
    clauses = [item.strip(" ,;+.") for item in _CLAUSE_CONNECTOR_PATTERN.split(task)]
    return tuple(item for item in clauses if item)


def _negated_segments(task: str, markers: tuple[str, ...]) -> tuple[str, ...]:
    segments: list[str] = []
    normal_markers = sorted({_normalise(item) for item in markers}, key=len, reverse=True)
    for raw_clause in _fine_clauses(task):
        clause = _normalise(raw_clause)
        for marker in normal_markers:
            match = re.search(rf"\b{re.escape(marker)}\b", clause)
            if not match:
                continue
            tail = clause[match.end() :].strip()
            tail = re.split(r"\b(?:but|however|instead)\b", tail, maxsplit=1)[0].strip()
            if tail:
                segments.append(tail)
    return tuple(dict.fromkeys(segments))


def _intent_clauses(task: str) -> tuple[str, ...]:
    return tuple(item for item in _fine_clauses(task) if len(_semantic_tokens(item)) >= 2)


_DIRECTIVE_OVERRIDE_PATTERN = re.compile(
    r"^(please\s+)?(can|could|would|will)\s+you\b"
    r"|^i\s+(need|want|would like)\s+(you\s+to\b|to\b)"
    r"|^(let us|lets)\b"
    r"|^help me\b"
    r"|^please\b"
    r"|^go ahead and\b"
)
_META_DISCUSSION_OPENER_PATTERN = re.compile(
    r"^(what|why|how|when|who|which|is|are|could|would|should|will|"
    r"list|mention|quote|compare|explain|if)\b"
    # "do"/"does"/"did" open genuine questions ("Do reviewers usually...")
    # but "do not"/"does not"/"did not" open a negated imperative, not a
    # question -- excluded here so real negation isn't misread as discussion.
    r"|^(do|does|did)\b(?!\s+not\b)"
)
_HYPOTHETICAL_MARKER_PHRASES = (
    "hypothetically",
    "in theory",
    "in principle",
    "what if",
    "suppose",
    "supposing",
    "imagine",
    "would it make sense",
    "theoretically",
    "if we were to",
)
_COMPARISON_MARKER_PHRASES = (
    "difference between",
    "which is better",
    "pros and cons",
    "compared to",
    "as opposed to",
)


def _meta_discussion_evidence(task: str) -> tuple[str, ...]:
    """Structural, skill-vocabulary-independent signal that a request is
    discussion, a meta-question about a capability, a hypothetical, or a
    comparison, rather than a real execution request. This does not depend
    on the literal skill id appearing in the text (unlike matching against a
    fixed non_execution phrase list), so it generalises to unseen phrasing
    about any catalog capability. A directive/request-modal opening (e.g.
    'could you deploy this', 'please roll it back') always overrides these
    signals, since genuine requests are sometimes phrased as questions."""
    normal_task = _normalise(task)
    if _DIRECTIVE_OVERRIDE_PATTERN.match(normal_task):
        return ()
    reasons: list[str] = []
    if _META_DISCUSSION_OPENER_PATTERN.match(normal_task):
        reasons.append("discussion-opener")
    for marker in _HYPOTHETICAL_MARKER_PHRASES:
        if _phrase_present(task, marker):
            reasons.append(f"hypothetical:{marker}")
    for marker in _COMPARISON_MARKER_PHRASES:
        if _phrase_present(task, marker):
            reasons.append(f"comparison:{marker}")
    return tuple(reasons)


def _context_value(context: MissionContext, path: str) -> Any:
    current: Any = context.model_dump(mode="python")
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _git_read(cwd: Path, *arguments: str, allow_missing: bool = False) -> str | None:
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
        raise RuntimeV2Error(
            f"Git read failed ({' '.join(arguments)}): {completed.stderr.strip() or completed.returncode}"
        )
    return completed.stdout.strip()


def _git_source_snapshot(repository: str) -> dict[str, JsonValue]:
    requested = Path(repository).expanduser().resolve()
    if not requested.is_dir():
        raise RuntimeV2Error(f"Repository path does not exist: {requested}")
    top_level_raw = _git_read(requested, "rev-parse", "--show-toplevel")
    if top_level_raw is None:
        raise RuntimeV2Error("Git top-level is unavailable")
    top_level = Path(top_level_raw).resolve()
    head = _git_read(top_level, "rev-parse", "HEAD")
    branch = _git_read(top_level, "branch", "--show-current") or "DETACHED"
    status_raw = _git_read(top_level, "status", "--short") or ""
    origin = _git_read(top_level, "remote", "get-url", "origin", allow_missing=True)
    return {
        "requested_path": str(requested),
        "top_level": str(top_level),
        "branch": branch,
        "head_sha": head,
        "status_short": cast(list[JsonValue], status_raw.splitlines() if status_raw else []),
        "origin": origin,
    }


# A path hint is a fragment that looks like a repo-relative path (contains
# at least one slash between path-safe characters), extracted from the raw
# requirement text -- not the tokenised/stop-word-stripped form, since paths
# routinely contain characters _tokens() would discard.
_PATH_HINT_PATTERN = re.compile(r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+")


def _extract_path_hints(text: str) -> list[str]:
    return sorted(set(_PATH_HINT_PATTERN.findall(text)))


def _build_codebase_map(repository: str, requirements: list[str]) -> dict[str, JsonValue]:
    """Real, read-only Git inspection shared by the executor and its
    independent mechanical-postcondition replay. No claim in the returned
    map is ever inferred -- every field is the literal output of a Git
    command against the resolved repository top-level."""
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    diff_stat_raw = _git_read(top_level, "diff", "--stat") or ""
    tracked_raw = _git_read(top_level, "ls-files") or ""
    tracked_file_count = len([line for line in tracked_raw.splitlines() if line.strip()])
    requested_areas: list[JsonValue] = []
    for requirement in requirements:
        hints = _extract_path_hints(str(requirement))
        area_matches: dict[str, JsonValue] = {}
        for hint in hints:
            matched_raw = _git_read(top_level, "ls-files", "--", hint) or ""
            area_matches[hint] = cast(
                list[JsonValue],
                [line for line in matched_raw.splitlines() if line.strip()],
            )
        requested_areas.append(
            cast(
                JsonValue,
                {
                    "requirement": str(requirement),
                    "path_hints": cast(list[JsonValue], hints),
                    "matches_by_hint": area_matches,
                },
            )
        )
    return {
        "requested_path": snapshot["requested_path"],
        "top_level": snapshot["top_level"],
        "branch": snapshot["branch"],
        "head_sha": snapshot["head_sha"],
        "status_short": snapshot["status_short"],
        "diff_stat": cast(list[JsonValue], diff_stat_raw.splitlines() if diff_stat_raw else []),
        "tracked_file_count": tracked_file_count,
        "requested_areas": cast(list[JsonValue], requested_areas),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie zmodyfikowano żadnych plików w repozytorium.",
                "Nie uruchomiono testów.",
                "Nie wykonano żadnej semantycznej analizy kodu poza realnym wynikiem Git.",
            ],
        ),
        "capability_scope": "read_only_inspection_only",
    }


def _git_changed_files(top_level: Path, base_commit: str | None) -> list[str]:
    """Real, independent changed-file inspection -- never trusted from a host
    claim. Unions committed changes since base_commit (if given and distinct
    from HEAD) with the current uncommitted working-tree/index state, so a
    host that committed, staged, or merely edited files is all inspected the
    same way."""
    changed: set[str] = set()
    head = _git_read(top_level, "rev-parse", "HEAD")
    if base_commit and head and base_commit != head:
        diff_raw = _git_read(top_level, "diff", "--name-only", base_commit, "HEAD", allow_missing=True) or ""
        changed.update(line.strip() for line in diff_raw.splitlines() if line.strip())
    status_raw = _git_read(top_level, "status", "--porcelain") or ""
    for line in status_raw.splitlines():
        if not line.strip():
            continue
        # porcelain format: "XY path" or "XY orig -> path" for renames.
        path_part = line[3:]
        path = path_part.split(" -> ")[-1].strip()
        if path:
            changed.add(path)
    return sorted(changed)


def _path_within_scope(path: str, allowed_scope: list[str]) -> bool:
    if not allowed_scope:
        return True
    return any(path == scope or path.startswith(scope.rstrip("/") + "/") for scope in allowed_scope)


def verify_host_action_git_diff(
    repository: str,
    expected_source_commit: str | None,
    allowed_scope: list[str],
    claimed_changed_files: list[str],
) -> dict[str, JsonValue]:
    """Mechanical, independent verification of a HostActionResult's diff claim.
    Never trusts claimed_changed_files -- always re-derives the real changed
    file list from Git and compares. A host claim of "only touched X" fails
    this check the moment Git shows anything else, in scope or not."""
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    actual_changed = _git_changed_files(top_level, expected_source_commit)
    claimed_set = set(claimed_changed_files)
    actual_set = set(actual_changed)
    claim_matches_reality = claimed_set == actual_set
    out_of_scope = sorted(path for path in actual_changed if not _path_within_scope(path, allowed_scope))
    return {
        "repository": str(top_level),
        "expected_source_commit": expected_source_commit,
        "head_sha": snapshot["head_sha"],
        "claimed_changed_files": cast(list[JsonValue], sorted(claimed_set)),
        "actual_changed_files": cast(list[JsonValue], actual_changed),
        "claim_matches_reality": claim_matches_reality,
        "out_of_scope_files": cast(list[JsonValue], out_of_scope),
        "scope_confined": not out_of_scope,
        "passed": claim_matches_reality and not out_of_scope,
    }


class TestsRunError(RuntimeV2Error):
    pass


# The ONLY new real execution primitive this task adds (tests.run V1).
# Deliberately small and closed: argv list only (never a shell string, never
# shell=True), so pipes/redirection/chaining are structurally impossible
# unless an allowlisted program itself interprets a literal argument that
# way -- which the shell-metacharacter check below also rejects.
_TESTS_RUN_ALLOWED_EXECUTABLES: frozenset[str] = frozenset(
    {"pytest", "python", "python3", "npm", "npx", "yarn", "pnpm", "node", "go", "cargo"}
)
_SHELL_METACHARACTERS = frozenset("&|;$`<>\n\r\t")

# tests.run must be able to verify a real project suite, which can take
# minutes -- but "configurable" must never mean "unbounded", or a host could
# park an OSA verification process forever by declaring a huge timeout.
TESTS_RUN_DEFAULT_TIMEOUT_SECONDS = 120
TESTS_RUN_MAX_TIMEOUT_SECONDS = 3600
TESTS_RUN_TIMEOUT_FACT = "backend.platform-engineering.test_timeout_seconds"


def resolve_tests_run_timeout(value: object) -> int:
    """Validate a declared tests.run timeout. Missing means the default; a
    value that is not a plain positive int within the hard cap is rejected
    outright rather than silently coerced."""
    if value is None:
        return TESTS_RUN_DEFAULT_TIMEOUT_SECONDS
    if isinstance(value, bool) or not isinstance(value, int):
        raise TestsRunError(f"tests.run timeout must be an integer number of seconds: {value!r}")
    if value <= 0:
        raise TestsRunError(f"tests.run timeout must be greater than zero: {value}")
    if value > TESTS_RUN_MAX_TIMEOUT_SECONDS:
        raise TestsRunError(
            f"tests.run timeout {value}s exceeds the hard cap of {TESTS_RUN_MAX_TIMEOUT_SECONDS}s"
        )
    return value


def _bounded_output(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"...<truncated {len(text) - limit} chars>"


def tests_run(
    repository: str,
    argv: list[str],
    *,
    timeout_seconds: int = TESTS_RUN_DEFAULT_TIMEOUT_SECONDS,
    max_output_chars: int = 20_000,
) -> dict[str, JsonValue]:
    """Real, sandboxed test execution. Fails closed: any argv outside the
    allowlist, or containing a shell metacharacter, is rejected before a
    process is ever spawned -- no shell=True, no shell string, repo-root cwd
    confinement, bounded-and-validated timeout, bounded output, sanitized
    environment."""
    timeout_seconds = resolve_tests_run_timeout(timeout_seconds)
    if not argv or not all(isinstance(item, str) and item for item in argv):
        raise TestsRunError("tests.run requires a non-empty argv of non-empty strings")
    executable = argv[0]
    if executable not in _TESTS_RUN_ALLOWED_EXECUTABLES:
        raise TestsRunError(f"tests.run: executable not allowlisted: {executable}")
    for token in argv:
        if any(char in _SHELL_METACHARACTERS for char in token):
            raise TestsRunError(f"tests.run: argument contains forbidden shell metacharacter: {token!r}")
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    sanitized_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", os.environ.get("USERPROFILE", "/tmp")),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "CI": "1",
    }
    if os.name == "nt":
        # CPython and Winsock require these OS locations even for a local test
        # process. Keep a closed platform allowlist; do not forward the caller's
        # environment wholesale (which could leak credentials into tests).
        for variable in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            value = os.environ.get(variable)
            if value:
                sanitized_env[variable] = value
    # Console-script shims are not guaranteed to survive a deliberately
    # sanitized PATH (Windows venvs are the common case).  A requested,
    # allowlisted pytest invocation is therefore bound to the already-running
    # trusted interpreter without widening the user-controlled executable
    # surface.  Evidence retains the original argv below.
    if executable == "pytest":
        execution_argv = [sys.executable, "-m", "pytest", *argv[1:]]
    elif executable in {"python", "python3"}:
        execution_argv = [sys.executable, *argv[1:]]
    else:
        execution_argv = argv
    started = time.monotonic()
    try:
        completed = subprocess.run(
            execution_argv,
            cwd=top_level,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
            env=sanitized_env,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        duration_seconds = time.monotonic() - started
        raw_stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        raw_stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        return {
            "command": list(argv),
            "cwd": str(top_level),
            "exit_code": None,
            "duration_seconds": duration_seconds,
            "stdout": _bounded_output(raw_stdout, max_output_chars),
            "stderr": _bounded_output(raw_stderr, max_output_chars),
            "status": "FAIL",
            "timed_out": True,
        }
    duration_seconds = time.monotonic() - started
    return {
        "command": list(argv),
        "cwd": str(top_level),
        "exit_code": completed.returncode,
        "duration_seconds": duration_seconds,
        "stdout": _bounded_output(completed.stdout, max_output_chars),
        "stderr": _bounded_output(completed.stderr, max_output_chars),
        "status": "PASS" if completed.returncode == 0 else "FAIL",
        "timed_out": False,
    }


@dataclass(frozen=True)
class ResolverSkillProfile:
    outcome_phrases: tuple[str, ...]
    negative_phrases: tuple[str, ...]
    actionable_operations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResolverClarificationRule:
    rule_id: str
    signals: tuple[str, ...]
    disambiguators: tuple[str, ...]
    conflict_phrases: tuple[str, ...]
    candidate_skills: tuple[str, ...]
    strict_signals: bool = False

    def matches(self, task: str, task_tokens: set[str]) -> bool:
        # strict_signals (per-rule, contract-declared) uses the proportional
        # overlap bar: a 3+ word signal like "design data service" must not
        # fire on any 2 of its words when the one word that actually carries
        # the concept's meaning ("data") is the word missing. Left as an
        # opt-in rather than a blanket default because some existing signals
        # ("client server mismatch") are deliberately loose to catch a
        # synonym of one word ("inconsistent behavior" for "mismatch")
        # while still anchoring on the other, more specific words.
        signal_matcher = _strict_concept_matches if self.strict_signals else _concept_matches
        if not any(signal_matcher(task, task_tokens, signal) for signal in self.signals):
            return False
        if self.conflict_phrases:
            return any(_concept_matches(task, task_tokens, phrase) for phrase in self.conflict_phrases)
        return not any(
            _concept_matches(task, task_tokens, disambiguator) for disambiguator in self.disambiguators
        )


@dataclass(frozen=True)
class ResolverConflictRule:
    rule_id: str
    left_phrases: tuple[str, ...]
    right_phrases: tuple[str, ...]
    candidate_skills: tuple[str, ...]
    action: RoutingAction

    def matches(self, task: str, task_tokens: set[str]) -> bool:
        return any(
            _strict_concept_matches(task, task_tokens, phrase) for phrase in self.left_phrases
        ) and any(_strict_concept_matches(task, task_tokens, phrase) for phrase in self.right_phrases)


@dataclass(frozen=True)
class ResolverOntology:
    profiles: dict[str, ResolverSkillProfile]
    unsupported_domain_phrases: tuple[str, ...]
    non_execution_phrases: tuple[str, ...]
    negation_markers: tuple[str, ...]
    incomplete_action_terms: tuple[str, ...]
    clarification_rules: tuple[ResolverClarificationRule, ...]
    conflict_rules: tuple[ResolverConflictRule, ...]
    inverse_document_frequency: dict[str, float]

    @classmethod
    def load(cls, path: Path, skill_ids: set[str]) -> ResolverOntology:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise CapabilityError(f"Nie można odczytać resolver ontology: {exc}") from exc
        if not isinstance(source, dict) or source.get("schema_version") != "2.0":
            raise CapabilityError("Resolver ontology wymaga schema_version 2.0")
        raw_profiles = source.get("profiles")
        if not isinstance(raw_profiles, dict) or set(raw_profiles) != skill_ids:
            missing = sorted(skill_ids - set(raw_profiles or {}))
            unknown = sorted(set(raw_profiles or {}) - skill_ids)
            raise CapabilityError(
                f"Resolver profiles muszą pokrywać katalog; missing={missing}, unknown={unknown}"
            )
        profiles: dict[str, ResolverSkillProfile] = {}
        document_frequency: dict[str, int] = {}
        for skill_id, raw_profile in sorted(raw_profiles.items()):
            if not isinstance(raw_profile, dict):
                raise CapabilityError(f"Niepoprawny resolver profile: {skill_id}")
            if set(raw_profile) - {
                "outcome_phrases",
                "negative_phrases",
                "actionable_operations",
            }:
                raise CapabilityError(f"Nieznane pola resolver profile: {skill_id}")
            outcomes = raw_profile.get("outcome_phrases", [])
            negatives = raw_profile.get("negative_phrases", [])
            actionable_operations = raw_profile.get("actionable_operations", [])
            if (
                not isinstance(outcomes, list)
                or len(outcomes) < 2
                or not all(isinstance(item, str) and item.strip() for item in outcomes)
                or not isinstance(negatives, list)
                or not all(isinstance(item, str) and item.strip() for item in negatives)
                or not isinstance(actionable_operations, list)
                or not all(isinstance(item, str) and item.strip() for item in actionable_operations)
            ):
                raise CapabilityError(f"Niepoprawne phrases resolver profile: {skill_id}")
            profiles[skill_id] = ResolverSkillProfile(
                tuple(outcomes),
                tuple(negatives),
                tuple(actionable_operations),
            )
            profile_tokens: set[str] = set()
            for outcome in outcomes:
                profile_tokens.update(_semantic_tokens(outcome))
            for token in profile_tokens:
                document_frequency[token] = document_frequency.get(token, 0) + 1

        unsupported = source.get("unsupported_domain_phrases", [])
        if not isinstance(unsupported, list) or not all(
            isinstance(item, str) and item.strip() for item in unsupported
        ):
            raise CapabilityError("Niepoprawne unsupported_domain_phrases")
        string_policy_fields: dict[str, tuple[str, ...]] = {}
        for field_name in (
            "non_execution_phrases",
            "negation_markers",
            "incomplete_action_terms",
        ):
            values = source.get(field_name, [])
            if (
                not isinstance(values, list)
                or not values
                or not all(isinstance(item, str) and item.strip() for item in values)
            ):
                raise CapabilityError(f"Niepoprawne {field_name}")
            string_policy_fields[field_name] = tuple(values)
        raw_rules = source.get("clarification_rules", [])
        if not isinstance(raw_rules, list):
            raise CapabilityError("Niepoprawne clarification_rules")
        rules: list[ResolverClarificationRule] = []
        seen_rule_ids: set[str] = set()
        for raw_rule in raw_rules:
            if not isinstance(raw_rule, dict):
                raise CapabilityError("Niepoprawny clarification rule")
            allowed = {
                "id",
                "signals",
                "disambiguators",
                "conflict_phrases",
                "candidate_skills",
                "strict_signals",
            }
            if set(raw_rule) - allowed:
                raise CapabilityError("Nieznane pole clarification rule")
            rule_id = raw_rule.get("id")
            signals = raw_rule.get("signals", [])
            disambiguators = raw_rule.get("disambiguators", [])
            conflicts = raw_rule.get("conflict_phrases", [])
            candidates = raw_rule.get("candidate_skills", [])
            strict_signals = raw_rule.get("strict_signals", False)
            if (
                not isinstance(rule_id, str)
                or rule_id in seen_rule_ids
                or not isinstance(signals, list)
                or not signals
                or not all(isinstance(item, str) for item in signals)
                or not isinstance(disambiguators, list)
                or not all(isinstance(item, str) for item in disambiguators)
                or not isinstance(conflicts, list)
                or not all(isinstance(item, str) for item in conflicts)
                or not isinstance(candidates, list)
                or not candidates
                or not all(isinstance(item, str) for item in candidates)
                or not set(candidates) <= skill_ids
                or not isinstance(strict_signals, bool)
            ):
                raise CapabilityError(f"Niepoprawny clarification rule: {rule_id}")
            seen_rule_ids.add(rule_id)
            rules.append(
                ResolverClarificationRule(
                    rule_id=rule_id,
                    signals=tuple(signals),
                    disambiguators=tuple(disambiguators),
                    conflict_phrases=tuple(conflicts),
                    candidate_skills=tuple(candidates),
                    strict_signals=strict_signals,
                )
            )
        raw_conflict_rules = source.get("conflict_rules", [])
        if not isinstance(raw_conflict_rules, list):
            raise CapabilityError("Niepoprawne conflict_rules")
        conflict_rules: list[ResolverConflictRule] = []
        seen_conflict_ids: set[str] = set()
        for raw_rule in raw_conflict_rules:
            if not isinstance(raw_rule, dict) or set(raw_rule) != {
                "id",
                "left_phrases",
                "right_phrases",
                "candidate_skills",
                "action",
            }:
                raise CapabilityError("Niepoprawny conflict rule")
            rule_id = raw_rule.get("id")
            left = raw_rule.get("left_phrases")
            right = raw_rule.get("right_phrases")
            candidates = raw_rule.get("candidate_skills")
            action_value = raw_rule.get("action")
            if not isinstance(action_value, str):
                raise CapabilityError(f"Niepoprawna akcja conflict rule: {rule_id}")
            try:
                action = RoutingAction(action_value)
            except ValueError as exc:
                raise CapabilityError(f"Niepoprawna akcja conflict rule: {rule_id}") from exc
            if (
                not isinstance(rule_id, str)
                or not rule_id
                or rule_id in seen_conflict_ids
                or not isinstance(left, list)
                or not left
                or not all(isinstance(item, str) and item.strip() for item in left)
                or not isinstance(right, list)
                or not right
                or not all(isinstance(item, str) and item.strip() for item in right)
                or not isinstance(candidates, list)
                or not candidates
                or not all(isinstance(item, str) for item in candidates)
                or not set(candidates) <= skill_ids
                or action not in {RoutingAction.ASK_USER, RoutingAction.ABSTAIN}
            ):
                raise CapabilityError(f"Niepoprawny conflict rule: {rule_id}")
            seen_conflict_ids.add(rule_id)
            conflict_rules.append(
                ResolverConflictRule(
                    rule_id=rule_id,
                    left_phrases=tuple(left),
                    right_phrases=tuple(right),
                    candidate_skills=tuple(candidates),
                    action=action,
                )
            )
        count = len(profiles)
        inverse_document_frequency = {
            token: math.log((count + 1) / (frequency + 1)) + 1.0
            for token, frequency in document_frequency.items()
        }
        return cls(
            profiles=profiles,
            unsupported_domain_phrases=tuple(unsupported),
            non_execution_phrases=string_policy_fields["non_execution_phrases"],
            negation_markers=string_policy_fields["negation_markers"],
            incomplete_action_terms=string_policy_fields["incomplete_action_terms"],
            clarification_rules=tuple(rules),
            conflict_rules=tuple(conflict_rules),
            inverse_document_frequency=inverse_document_frequency,
        )


@dataclass(frozen=True)
class CapabilityIndex:
    aliases_by_path: dict[str, tuple[str, ...]]
    skills_by_path: dict[str, tuple[str, ...]]
    paths_by_skill: dict[str, tuple[str, ...]]

    @classmethod
    def load(cls, path: Path, skill_ids: set[str]) -> CapabilityIndex:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise CapabilityError(f"Nie można odczytać capability tree: {exc}") from exc
        if not isinstance(source, dict) or source.get("schema_version") != "2.0":
            raise CapabilityError("Capability tree wymaga schema_version 2.0")
        root = source.get("root")
        if not isinstance(root, dict):
            raise CapabilityError("Capability tree nie ma korzenia")

        aliases: dict[str, tuple[str, ...]] = {}
        skills: dict[str, tuple[str, ...]] = {}
        paths: dict[str, list[str]] = {skill_id: [] for skill_id in skill_ids}

        def walk(node: dict[str, Any], prefix: tuple[str, ...]) -> None:
            node_id = node.get("id")
            if not isinstance(node_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", node_id):
                raise CapabilityError("Niepoprawne ID capability")
            current = (*prefix, node_id)
            capability_path = ".".join(current)
            if capability_path in aliases:
                raise CapabilityError(f"Zduplikowana capability: {capability_path}")
            raw_aliases = node.get("aliases", [])
            raw_skills = node.get("skills", [])
            if not isinstance(raw_aliases, list) or not all(isinstance(item, str) for item in raw_aliases):
                raise CapabilityError(f"Niepoprawne aliasy capability: {capability_path}")
            if not isinstance(raw_skills, list) or not all(isinstance(item, str) for item in raw_skills):
                raise CapabilityError(f"Niepoprawne skills capability: {capability_path}")
            unknown = sorted(set(raw_skills) - skill_ids)
            if unknown:
                raise CapabilityError(f"Nieznane skills capability {capability_path}: {unknown}")
            aliases[capability_path] = tuple(raw_aliases)
            skills[capability_path] = tuple(raw_skills)
            for skill_id in raw_skills:
                paths[skill_id].append(capability_path)
            children = node.get("children", [])
            if not isinstance(children, list) or not all(isinstance(child, dict) for child in children):
                raise CapabilityError(f"Niepoprawne dzieci capability: {capability_path}")
            for child in children:
                walk(child, current)

        walk(root, ())
        missing = sorted(skill_id for skill_id, values in paths.items() if not values)
        if missing:
            raise CapabilityError(f"Aktywne skills bez capability: {missing}")
        return cls(
            aliases_by_path=aliases,
            skills_by_path=skills,
            paths_by_skill={key: tuple(value) for key, value in paths.items()},
        )


class ContractCatalog:
    def __init__(
        self,
        registry: Registry,
        capabilities: CapabilityIndex,
        skills_directory: Path = Path("skills"),
    ) -> None:
        self.registry = registry
        self.capabilities = capabilities
        self.contracts: dict[str, SkillContractV2] = {}
        for skill_id, package in sorted(registry.pakiety.items()):
            contract_path = skills_directory / skill_id / "contract.v2.yaml"
            if contract_path.is_file():
                contract = self._load_native(contract_path)
            else:
                contract = self._legacy_contract(package.manifest)
            self._check_manifest_compatibility(contract, package.manifest)
            self.contracts[skill_id] = self._with_hash(contract)
        self._check_references()

    def __getitem__(self, skill_id: str) -> SkillContractV2:
        try:
            return self.contracts[skill_id]
        except KeyError as exc:
            raise ContractError(f"Nieznany SkillContractV2: {skill_id}") from exc

    def _load_native(self, path: Path) -> SkillContractV2:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
            return SkillContractV2.model_validate(source)
        except (OSError, UnicodeError, yaml.YAMLError, ValidationError) as exc:
            raise ContractError(f"Niepoprawny kontrakt v2 {path}: {exc}") from exc

    def _legacy_contract(self, manifest: ManifestSkilla) -> SkillContractV2:
        capability_paths = list(self.capabilities.paths_by_skill[manifest.id])
        phrases = [manifest.nazwa, manifest.id.replace(".", " ")]
        for capability_path in capability_paths:
            phrases.extend(self.capabilities.aliases_by_path[capability_path])
        return SkillContractV2(
            schema_version="2.0",
            skill_id=manifest.id,
            version=manifest.wersja,
            execution_mode=ExecutionMode.LEGACY_DESCRIPTOR,
            capabilities=capability_paths,
            positive_triggers=[TriggerRule(id="legacy-capability-aliases", phrases=sorted(set(phrases)))],
            required_context=["goal"],
            inputs=[
                TypedField(
                    name="repository",
                    type="string",
                    required=True,
                    description="Repozytorium z manifestu v1.",
                )
            ],
            outputs=[
                TypedField(
                    name="validation_report",
                    type="object",
                    description="Legacy validation report; nie jest behavioral proof.",
                )
            ],
            allowed_tools=manifest.narzedzia,
            permission=Permission(manifest.uprawnienie),
            dependencies=manifest.zaleznosci,
            invariants=[
                AssertionRule(
                    id="legacy-no-behavioral-claim",
                    description="Legacy descriptor nie może deklarować behavioral integration.",
                )
            ],
            stop_conditions=[
                AssertionRule(
                    id="legacy-missing-executor",
                    description="Brak executora v2 zatrzymuje wykonanie.",
                )
            ],
            failure_modes=[
                FailureMode(
                    code="LEGACY_DESCRIPTOR_ONLY",
                    description="Skill ma wyłącznie kontrakt dystrybucyjny v1.",
                    transition=TransitionType.ABORT,
                    recoverable=False,
                )
            ],
            evidence_requirements=[
                EvidenceRequirement(
                    check_id="legacy.descriptor.present",
                    exact_assertion="Manifest i SKILL.md są obecne; zachowanie pozostaje UNKNOWN.",
                    minimum_authority=EvidenceAuthority.ARTIFACT_PRESENT,
                )
            ],
            allowed_transitions=[TransitionType.ASK_USER, TransitionType.ABORT],
            completion_criteria=[
                CompletionCriterion(
                    check_id="legacy.behavioral.integration",
                    exact_assertion="Behavioral integration została zweryfikowana.",
                    minimum_authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                )
            ],
        )

    def _check_manifest_compatibility(self, contract: SkillContractV2, manifest: ManifestSkilla) -> None:
        mismatches = []
        if contract.skill_id != manifest.id:
            mismatches.append("skill_id")
        if contract.version != manifest.wersja:
            mismatches.append("version")
        if set(contract.allowed_tools) != set(manifest.narzedzia):
            mismatches.append("allowed_tools")
        if contract.permission.value != manifest.uprawnienie:
            mismatches.append("permission")
        if mismatches:
            raise ContractError(f"DRIFT manifest/contract {manifest.id}: {sorted(mismatches)}")

    def _with_hash(self, contract: SkillContractV2) -> SkillContractV2:
        payload = contract.model_dump(mode="json")
        supplied = payload["contract_hash"]
        payload["contract_hash"] = ZERO_HASH
        calculated = _sha(payload)
        if supplied not in {"AUTO", calculated}:
            raise ContractError(f"Błędny contract_hash: {contract.skill_id}")
        return contract.model_copy(update={"contract_hash": calculated})

    def _check_references(self) -> None:
        skill_ids = set(self.contracts)
        owners_by_capability: dict[str, list[str]] = {}
        for contract in self.contracts.values():
            for capability in contract.capabilities:
                owners_by_capability.setdefault(capability, []).append(contract.skill_id)
            references = (
                set(contract.dependencies)
                | set(contract.conflicts)
                | set(contract.required_companion_skills)
                | set(contract.optional_companion_skills)
                | {rule.target_skill for rule in contract.precedence}
            )
            unknown = sorted(references - skill_ids)
            if unknown:
                raise ContractError(f"Nieznane referencje {contract.skill_id}: {unknown}")
            unknown_capabilities = sorted(
                set(contract.capabilities) - self.capabilities.aliases_by_path.keys()
            )
            if unknown_capabilities:
                raise ContractError(f"Nieznane capabilities {contract.skill_id}: {unknown_capabilities}")
            invalid_paths = sorted(set(contract.context_write_paths) - PATCH_PATHS)
            if invalid_paths:
                raise ContractError(f"Niedozwolone context_write_paths: {invalid_paths}")
        duplicate_owners = {
            capability: sorted(owners)
            for capability, owners in owners_by_capability.items()
            if len(owners) > 1
        }
        if duplicate_owners:
            raise ContractError(f"DRIFT duplicate capability owners: {duplicate_owners}")


def _matches_rule(
    rule: TriggerRule,
    normal_task: str,
    task_tokens: set[str],
    environment: str,
    requested_operation: str | None,
) -> bool:
    if rule.environments and environment not in rule.environments:
        return False
    if rule.requested_operations and requested_operation not in rule.requested_operations:
        return False
    padded_task = f" {normal_task} "
    phrase_match = any(
        f" {_normalise(phrase)} " in padded_task for phrase in rule.phrases if _normalise(phrase)
    )
    all_match = bool(rule.all_terms) and _tokens(" ".join(rule.all_terms)) <= task_tokens
    any_match = bool(rule.any_terms) and bool(_tokens(" ".join(rule.any_terms)) & task_tokens)
    operation_match = bool(rule.requested_operations) and requested_operation in rule.requested_operations
    return phrase_match or all_match or any_match or operation_match


def _rule_strength(
    rule: TriggerRule,
    normal_task: str,
    task_tokens: set[str],
    environment: str,
    requested_operation: str | None,
) -> float:
    if rule.environments and environment not in rule.environments:
        return 0.0
    if rule.requested_operations and requested_operation not in rule.requested_operations:
        return 0.0
    padded_task = f" {normal_task} "
    if any(f" {_normalise(phrase)} " in padded_task for phrase in rule.phrases if _normalise(phrase)):
        return rule.weight * 1.5
    all_tokens = _tokens(" ".join(rule.all_terms))
    if all_tokens and all_tokens <= task_tokens:
        return rule.weight * 1.2
    any_tokens = _tokens(" ".join(rule.any_terms))
    any_overlap = len(any_tokens & task_tokens)
    if any_overlap:
        ratio = any_overlap / max(1, len(any_tokens))
        return min(rule.weight * (0.25 + ratio), rule.weight)
    if rule.requested_operations and requested_operation in rule.requested_operations:
        return rule.weight * 1.5
    return 0.0


@dataclass(frozen=True)
class ResolverCandidateSignals:
    score: float
    strong: bool
    matched_positive: tuple[str, ...]
    matched_negative: tuple[str, ...]
    semantic_token_count: int
    exact_match: bool
    single_common_word_alias_only: bool = False


class SkillResolver:
    def __init__(self, catalog: ContractCatalog, ontology: ResolverOntology) -> None:
        self.catalog = catalog
        self.ontology = ontology
        self._catalog_vocabulary = self._build_catalog_vocabulary()

    def _build_catalog_vocabulary(self) -> set[str]:
        """Union of every semantic token the catalog itself considers
        in-domain: profile outcome phrases, capability paths/aliases, skill
        ids and contract trigger vocabulary. Used as a positive evidence
        floor for unsupported-domain fail-closed routing instead of growing
        an enumerable list of excluded external domains."""
        vocabulary: set[str] = set(self.ontology.inverse_document_frequency)
        for capability_path, aliases in self.catalog.capabilities.aliases_by_path.items():
            vocabulary.update(_semantic_tokens(capability_path))
            for alias in aliases:
                vocabulary.update(_semantic_tokens(alias))
        for skill_id, contract in self.catalog.contracts.items():
            vocabulary.update(_semantic_tokens(skill_id))
            for rule in contract.positive_triggers:
                vocabulary.update(_semantic_tokens(" ".join(rule.phrases)))
                vocabulary.update(_semantic_tokens(" ".join(rule.all_terms)))
                vocabulary.update(_semantic_tokens(" ".join(rule.any_terms)))
        return vocabulary

    def _profile_signal(
        self,
        task: str,
        task_tokens: set[str],
        profile: ResolverSkillProfile,
    ) -> tuple[float, list[str], int, bool]:
        matches: list[tuple[float, str, set[str], bool]] = []
        normal_task = _normalise(task)
        for phrase in profile.outcome_phrases:
            phrase_tokens = _semantic_tokens(phrase)
            overlap = phrase_tokens & task_tokens
            exact = bool(_normalise(phrase) and f" {_normalise(phrase)} " in f" {normal_task} ")
            if not exact and len(overlap) < min(2, len(phrase_tokens)):
                continue
            token_score = sum(self.ontology.inverse_document_frequency.get(token, 1.0) for token in overlap)
            coverage = len(overlap) / max(1, len(phrase_tokens))
            score = token_score * 0.72 + coverage * 1.25 + (2.5 if exact else 0.0)
            matches.append((score, phrase, overlap, exact))
        matches.sort(key=lambda item: (-item[0], item[1]))
        if not matches:
            return 0.0, [], 0, False
        unique_tokens = set().union(*(item[2] for item in matches[:3]))
        score = matches[0][0] + sum(item[0] * 0.25 for item in matches[1:3])
        return (
            score,
            [f"semantic:{item[1]}" for item in matches[:3]],
            len(unique_tokens),
            any(item[3] for item in matches),
        )

    @staticmethod
    def _negative_profile_matches(
        task: str,
        task_tokens: set[str],
        profile: ResolverSkillProfile,
    ) -> list[str]:
        matches: list[str] = []
        normal_task = _normalise(task)
        for phrase in profile.negative_phrases:
            normal_phrase = _normalise(phrase)
            phrase_tokens = _semantic_tokens(phrase)
            overlap = phrase_tokens & task_tokens
            exact = bool(normal_phrase and f" {normal_phrase} " in f" {normal_task} ")
            required_overlap = max(2, math.ceil(len(phrase_tokens) * 0.75))
            if exact or (len(phrase_tokens) >= 2 and len(overlap) >= required_overlap):
                matches.append(f"semantic-negative:{phrase}")
        return matches

    def _candidate_negation_matches(
        self,
        skill_id: str,
        contract: SkillContractV2,
        segments: tuple[str, ...],
    ) -> list[str]:
        if not segments:
            return []
        aliases = [
            alias
            for capability_path in contract.capabilities
            for alias in self.catalog.capabilities.aliases_by_path[capability_path]
        ]
        anchor_tokens = _semantic_tokens(" ".join([skill_id, *aliases]))
        matches: list[str] = []
        for segment in segments:
            exact_anchor = any(
                _phrase_present(segment, phrase)
                for phrase in (skill_id, *aliases)
                if len(_normalise(phrase)) >= 3
            )
            overlap = anchor_tokens & _semantic_tokens(segment)
            if exact_anchor or overlap:
                matches.append(f"scoped-negation:{segment}")
        return matches

    def resolve(
        self,
        task: str,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
        *,
        _allow_decomposition: bool = True,
    ) -> ResolveResult:
        normal_task = _normalise(task)
        task_tokens = _tokens(task)
        semantic_task_tokens = _semantic_tokens(task)
        negated_segments = _negated_segments(task, self.ontology.negation_markers)
        explicit_skill_mentions = [
            skill_id for skill_id in self.catalog.contracts if _phrase_present(task, skill_id)
        ]
        non_execution_matches = [
            phrase for phrase in self.ontology.non_execution_phrases if _phrase_present(task, phrase)
        ]
        meta_skill_question = bool(
            explicit_skill_mentions
            and re.match(r"^(what|why|is|list|mention|compare|quote|if|could)\b", normal_task)
        )
        meta_discussion_evidence = _meta_discussion_evidence(task)
        ranked: list[RankedCandidate] = []
        signals_by_skill: dict[str, ResolverCandidateSignals] = {}
        for skill_id, contract in self.catalog.contracts.items():
            positive_strengths = {
                rule.id: _rule_strength(
                    rule,
                    normal_task,
                    task_tokens,
                    environment,
                    requested_operation,
                )
                for rule in contract.positive_triggers
            }
            negative_strengths = {
                rule.id: _rule_strength(
                    rule,
                    normal_task,
                    task_tokens,
                    environment,
                    requested_operation,
                )
                for rule in contract.negative_triggers
            }
            positive = sorted(rule_id for rule_id, score in positive_strengths.items() if score > 0)
            negative = sorted(rule_id for rule_id, score in negative_strengths.items() if score > 0)
            alias_score = 0.0
            exact_alias = False
            distinct_alias_hits: set[str] = set()
            for capability_path in contract.capabilities:
                for alias in self.catalog.capabilities.aliases_by_path[capability_path]:
                    normal_alias = _normalise(alias)
                    alias_tokens = _tokens(alias)
                    if normal_alias and f" {normal_alias} " in f" {normal_task} ":
                        alias_score = max(alias_score, 4.0)
                        exact_alias = True
                        distinct_alias_hits.add(normal_alias)
                    elif alias_tokens:
                        overlap = len(alias_tokens & task_tokens) / len(alias_tokens)
                        if len(alias_tokens & task_tokens) >= min(2, len(alias_tokens)):
                            alias_score = max(alias_score, overlap * 1.5)
            # A match resting on a single common one-word alias ("service",
            # "release", "api") is weaker, on its own, than a multi-word
            # alias or several independent alias hits -- it is exactly the
            # kind of coincidental vocabulary overlap this task's brief warns
            # against. Track it so downstream confidence gating (real_top
            # suppression of unrelated clarification rules) can tell a lone
            # generic word apart from a genuinely specific or reinforced hit.
            single_common_word_alias_only = bool(
                exact_alias
                and len(distinct_alias_hits) == 1
                and len(_tokens(next(iter(distinct_alias_hits)))) == 1
            )
            profile = self.ontology.profiles[skill_id]
            semantic_score, semantic_matches, semantic_count, exact_semantic = self._profile_signal(
                task,
                semantic_task_tokens,
                profile,
            )
            semantic_negatives = self._negative_profile_matches(
                task,
                semantic_task_tokens,
                profile,
            )
            scoped_negatives = self._candidate_negation_matches(
                skill_id,
                contract,
                negated_segments,
            )
            positive.extend(semantic_matches)
            negative.extend(semantic_negatives)
            negative.extend(scoped_negatives)
            manifest = self.catalog.registry.pakiety[skill_id].manifest
            lexical_tokens = _tokens(f"{skill_id} {manifest.nazwa} {manifest.opis}")
            lexical_overlap = lexical_tokens & task_tokens
            lexical_score = (
                len(lexical_overlap) * 0.3 if len(lexical_overlap) >= 2 else (0.1 if lexical_overlap else 0.0)
            )
            missing_context = sum(
                1 for path in contract.required_context if not _context_value(context, path)
            )
            raw_score = (
                sum(positive_strengths.values())
                + max(positive_strengths.values(), default=0.0) * 0.5
                + alias_score
                + semantic_score
                + lexical_score
                - sum(negative_strengths.values()) * 1.5
                - len(semantic_negatives) * 6.0
                - len(scoped_negatives) * 8.0
                - missing_context * 0.05
            )
            confidence = max(0.0, min(1.0, raw_score / 8.0))
            precedence = [f"{rule.relation}:{rule.target_skill}" for rule in contract.precedence]
            ranked.append(
                RankedCandidate(
                    skill_id=skill_id,
                    score=round(raw_score, 6),
                    confidence=round(confidence, 6),
                    matched_positive=positive,
                    matched_negative=negative,
                    capability_paths=contract.capabilities,
                    dependencies=contract.dependencies,
                    conflicts=contract.conflicts,
                    precedence=precedence,
                    effective_permission=contract.permission,
                    execution_mode=contract.execution_mode,
                )
            )
            strong = bool(
                raw_score >= 3.2
                and (
                    semantic_count >= 2
                    or exact_alias
                    or exact_semantic
                    or any(score >= 2.5 for score in positive_strengths.values())
                )
                and not negative
            )
            # A lone one-word alias hit ("service", "api", "release") is
            # weaker, on its own, than a multi-word alias or a corroborated
            # hit -- but it is still enough to legitimately invoke a skill in
            # a short, direct command ("Repair the application service",
            # "Implement the API contract"). It is deliberately used only to
            # gate whether an unrelated clarification rule should be allowed
            # to override this candidate (see real_top_confident below), not
            # to blanket-suppress `strong` itself, which regressed genuine
            # short-form invocations across the existing regression corpora.
            single_common_word_alias_only = bool(
                single_common_word_alias_only
                and semantic_count < 2
                and not any(score >= 2.5 for score in positive_strengths.values())
            )
            signals_by_skill[skill_id] = ResolverCandidateSignals(
                score=raw_score,
                strong=strong,
                matched_positive=tuple(positive),
                matched_negative=tuple(negative),
                semantic_token_count=semantic_count,
                exact_match=exact_alias or exact_semantic,
                single_common_word_alias_only=single_common_word_alias_only,
            )
        ranked.sort(key=lambda item: (-item.score, item.skill_id))
        ranked = [item for item in ranked if item.score > 0 or item.matched_positive or item.matched_negative]
        # The strongest candidate by real, unforced score/evidence -- captured
        # before clarification/conflict candidates are spliced to the front of
        # `ranked` below. A clarification rule about an unrelated topic must
        # not out-rank a confident, exact-match candidate that has nothing to
        # do with that rule's own candidate set.
        real_top = ranked[0] if ranked else None
        real_top_confident = bool(
            real_top is not None
            and signals_by_skill[real_top.skill_id].strong
            and signals_by_skill[real_top.skill_id].exact_match
            and not signals_by_skill[real_top.skill_id].single_common_word_alias_only
        )
        matched_clarification_rules = [
            rule
            for rule in self.ontology.clarification_rules
            if rule.matches(task, semantic_task_tokens)
            and not (
                real_top_confident and real_top is not None and real_top.skill_id not in rule.candidate_skills
            )
        ]
        matched_conflict_rules = [
            rule for rule in self.ontology.conflict_rules if rule.matches(task, semantic_task_tokens)
        ]
        clarification_candidates = {
            skill_id for rule in matched_clarification_rules for skill_id in rule.candidate_skills
        }
        conflict_candidates = {
            skill_id for rule in matched_conflict_rules for skill_id in rule.candidate_skills
        }
        forced_candidates = clarification_candidates | conflict_candidates
        if forced_candidates:
            present = {item.skill_id for item in ranked}
            for skill_id in sorted(forced_candidates - present):
                contract = self.catalog[skill_id]
                ranked.append(
                    RankedCandidate(
                        skill_id=skill_id,
                        score=2.0,
                        confidence=0.25,
                        matched_positive=["clarification-candidate"],
                        capability_paths=contract.capabilities,
                        dependencies=contract.dependencies,
                        conflicts=contract.conflicts,
                        precedence=[f"{rule.relation}:{rule.target_skill}" for rule in contract.precedence],
                        effective_permission=contract.permission,
                        execution_mode=contract.execution_mode,
                    )
                )
            ranked.sort(
                key=lambda item: (
                    0 if item.skill_id in forced_candidates else 1,
                    -item.score,
                    item.skill_id,
                )
            )
        top = ranked[0] if ranked else None
        second = ranked[1] if len(ranked) > 1 else None
        candidate_clauses = _intent_clauses(task)
        multi_connector = bool(len(candidate_clauses) >= 2 and len(semantic_task_tokens) >= 5)
        ambiguous = bool(
            top
            and second
            and signals_by_skill[top.skill_id].strong
            and signals_by_skill[second.skill_id].strong
            and top.score - second.score < 0.65
            and not multi_connector
        )
        unsupported_matches = [
            phrase
            for phrase in self.ontology.unsupported_domain_phrases
            if _concept_matches(task, semantic_task_tokens, phrase)
        ]
        contradicted = bool(top and top.matched_negative)
        strong_top = bool(top and signals_by_skill[top.skill_id].strong)
        catalog_overlap = semantic_task_tokens & self._catalog_vocabulary
        off_catalog_evidence = bool(
            strong_top
            and top is not None
            and not signals_by_skill[top.skill_id].exact_match
            and len(semantic_task_tokens) >= 4
            and (len(catalog_overlap) / len(semantic_task_tokens)) <= 0.3
        )
        vague = bool(
            len(semantic_task_tokens) <= 5 and bool(semantic_task_tokens & VAGUE_ACTIONS) and not strong_top
        )
        incomplete_action_tokens = _semantic_tokens(" ".join(self.ontology.incomplete_action_terms))
        actionable_target_resolved = bool(
            top
            and strong_top
            and any(
                _phrase_present(task, operation)
                for operation in self.ontology.profiles[top.skill_id].actionable_operations
            )
        )
        incomplete_context = bool(
            len(semantic_task_tokens) <= 3
            and semantic_task_tokens & incomplete_action_tokens
            and (top or forced_candidates)
            and not actionable_target_resolved
        )
        # Extra-skill suppression: semantic relation to the overall utterance
        # is not, by itself, execution evidence for a capability. A second
        # or third skill is only ever selected when a distinct clause of the
        # request independently reached INVOKE for it (decomposed_skills
        # below). The single-intent path never widens past its own top
        # candidate merely because another profile scores nearby.
        decomposed_skills: list[str] = []
        decomposed_models: dict[str, RankedCandidate] = {}
        decomposition_evidence: list[str] = []
        if (
            _allow_decomposition
            and multi_connector
            and not unsupported_matches
            and not non_execution_matches
            and not meta_skill_question
            and not meta_discussion_evidence
            and not matched_conflict_rules
        ):
            for clause in candidate_clauses:
                clause_result = self.resolve(
                    clause,
                    context,
                    environment=environment,
                    requested_operation=requested_operation,
                    _allow_decomposition=False,
                )
                if clause_result.routing_action != RoutingAction.INVOKE:
                    continue
                for skill_id in clause_result.selected_starting_skills:
                    # A clause fragment can accidentally satisfy a skill's
                    # positive triggers (e.g. a single shared word) while the
                    # full, undivided request contains vocabulary that skill's
                    # own negative_phrases flag as a look-alike collision.
                    # Fragmenting the sentence must not let a skill escape
                    # evidence that was only visible using the whole request.
                    if self._negative_profile_matches(
                        task,
                        semantic_task_tokens,
                        self.ontology.profiles[skill_id],
                    ):
                        continue
                    if skill_id not in decomposed_skills:
                        decomposed_skills.append(skill_id)
                    candidate = next(
                        (item for item in clause_result.ranked_candidates if item.skill_id == skill_id),
                        None,
                    )
                    if candidate is not None:
                        decomposed_models[skill_id] = candidate
                    decomposition_evidence.append(f"decomposed:{skill_id}:{_normalise(clause)}")
        if decomposed_skills:
            composition_pool = decomposed_skills[:3]
        elif top is not None and strong_top:
            composition_pool = [top.skill_id]
        else:
            composition_pool = []
        contract_conflict_pairs = sorted(
            {
                tuple(sorted((left, right)))
                for index, left in enumerate(composition_pool)
                for right in composition_pool[index + 1 :]
                if right in self.catalog[left].conflicts or left in self.catalog[right].conflicts
            }
        )
        conflict_action = (
            RoutingAction.ABSTAIN
            if any(rule.action == RoutingAction.ABSTAIN for rule in matched_conflict_rules)
            else RoutingAction.ASK_USER
        )
        if unsupported_matches or non_execution_matches or meta_skill_question or meta_discussion_evidence:
            routing_action = RoutingAction.ABSTAIN
        elif (
            off_catalog_evidence
            and not decomposed_skills
            and not matched_conflict_rules
            and not matched_clarification_rules
        ):
            # The top candidate only cleared the strong bar through a loose
            # (non-exact) match, and the request's own vocabulary is mostly
            # outside anything the catalog declares -- a positive evidence
            # floor for supported execution intent, rather than growing the
            # unsupported_domain_phrases exclusion list further. Yields to a
            # matched conflict/clarification rule: those are precise,
            # contract-declared signals and a stronger basis for ASK_USER
            # than this coarse vocabulary-coverage ratio.
            routing_action = RoutingAction.ABSTAIN
        elif contradicted and not decomposed_skills:
            # A negative signal on the whole-utterance top candidate must not
            # suppress a genuinely independent, unnegated clause elsewhere in
            # the same request; negation scope is already re-checked inside
            # each clause's own recursive resolve() call above.
            routing_action = RoutingAction.ABSTAIN
        elif matched_conflict_rules:
            routing_action = conflict_action
        elif contract_conflict_pairs:
            routing_action = RoutingAction.ASK_USER
        elif matched_clarification_rules or ambiguous or vague or incomplete_context:
            routing_action = RoutingAction.ASK_USER
        elif strong_top or decomposed_skills:
            routing_action = RoutingAction.INVOKE
        else:
            routing_action = RoutingAction.ABSTAIN
        abstain = routing_action != RoutingAction.INVOKE
        self._readmit_decomposed_candidates(ranked, composition_pool, decomposed_models)
        selected = self._select_skills(routing_action, composition_pool, top, ranked)
        selected_candidates = [item for item in ranked if item.skill_id in selected]
        effective_permission = max(
            (item.effective_permission for item in selected_candidates),
            key=PERMISSION_RANK.__getitem__,
            default=Permission.GREEN,
        )
        reason = (
            "ASK_USER: kontraktowy konflikt albo wymagany kontekst nie są rozstrzygnięte"
            if routing_action == RoutingAction.ASK_USER
            else (
                "ABSTAIN / UNKNOWN: unsupported lub non-execution intent, negacja albo za słaby signal"
                if routing_action == RoutingAction.ABSTAIN
                else "Wybrano deterministyczny ranking kontraktów i outcome profiles."
            )
        )
        return ResolveResult(
            ranked_candidates=ranked,
            selected_starting_skills=selected,
            capability_paths=sorted({path for item in selected_candidates for path in item.capability_paths}),
            dependencies=sorted({value for item in selected_candidates for value in item.dependencies}),
            conflicts=sorted({value for item in selected_candidates for value in item.conflicts}),
            precedence=sorted({value for item in selected_candidates for value in item.precedence}),
            effective_permission=effective_permission,
            routing_action=routing_action,
            abstain=abstain,
            reason=reason,
            routing_evidence=[
                *[f"clarification:{rule.rule_id}" for rule in matched_clarification_rules],
                *[f"conflict:{rule.rule_id}:{rule.action.value}" for rule in matched_conflict_rules],
                *[f"contract-conflict:{left}:{right}" for left, right in contract_conflict_pairs],
                *[f"unsupported:{phrase}" for phrase in unsupported_matches],
                *[f"non-execution:{phrase}" for phrase in non_execution_matches],
                *[f"meta-discussion:{reason}" for reason in meta_discussion_evidence],
                *[f"negated:{segment}" for segment in negated_segments],
                *decomposition_evidence,
                *[f"{item.skill_id}:score={item.score}:confidence={item.confidence}" for item in ranked[:5]],
            ],
        )

    @staticmethod
    def _readmit_decomposed_candidates(
        ranked: list[RankedCandidate],
        composition_pool: list[str],
        decomposed_models: dict[str, RankedCandidate],
    ) -> None:
        """Put clause-derived candidates back into the ranking, in place.

        A skill can be selected because one clause of a compound request
        clearly asked for it while the undivided request never scored it at
        all. Leaving it out of `ranked` would produce a mission whose audit
        trail cannot explain its own selection, so it is re-admitted with a
        deliberately negligible score and a `decomposed-clause` marker -- it
        must never outrank a candidate the whole request actually supported.
        """
        present = {item.skill_id for item in ranked}
        for skill_id in composition_pool:
            if skill_id in present or skill_id not in decomposed_models:
                continue
            candidate = decomposed_models[skill_id]
            ranked.append(
                candidate.model_copy(
                    update={
                        "score": 0.01,
                        "confidence": 0.01,
                        "matched_positive": [*candidate.matched_positive, "decomposed-clause"],
                    }
                )
            )

    def _select_skills(
        self,
        routing_action: RoutingAction,
        composition_pool: list[str],
        top: RankedCandidate | None,
        ranked: list[RankedCandidate],
    ) -> list[str]:
        """Skills the mission will actually start with.

        Only INVOKE selects anything at all. The composition pool is the
        normal answer; the fallback to the top candidate exists so that an
        INVOKE can never resolve to an empty selection, which would compile to
        an empty graph and abort a mission the resolver had just accepted.
        """
        if routing_action != RoutingAction.INVOKE:
            return []
        selected = list(composition_pool)
        if not selected and top is not None:
            selected = [top.skill_id]
        return self._remove_conflicts(selected, ranked)

    def _remove_conflicts(self, selected: list[str], ranked: list[RankedCandidate]) -> list[str]:
        rank = {item.skill_id: index for index, item in enumerate(ranked)}
        result: list[str] = []
        for skill_id in sorted(selected, key=rank.__getitem__):
            contract = self.catalog[skill_id]
            if any(
                existing in contract.conflicts or skill_id in self.catalog[existing].conflicts
                for existing in result
            ):
                continue
            result.append(skill_id)
        return result


class SkillGraphCompiler:
    def __init__(self, catalog: ContractCatalog) -> None:
        self.catalog = catalog

    def compile(self, selected: Iterable[str], context: MissionContext) -> SkillGraph:
        selected_list = list(dict.fromkeys(selected))
        included: set[str] = set()

        def include(skill_id: str) -> None:
            if skill_id not in self.catalog.contracts:
                raise GraphCompileError("MISSING_DEPENDENCY", skill_id)
            if skill_id in included:
                return
            included.add(skill_id)
            contract = self.catalog[skill_id]
            for dependency in (*contract.dependencies, *contract.required_companion_skills):
                include(dependency)

        for skill_id in selected_list:
            include(skill_id)
        if not included:
            raise GraphCompileError("EMPTY_GRAPH", "Resolver nie wybrał skilla")
        selected_set = set(selected_list)
        support_set = included - selected_set
        routing_counts = {
            "primary_skills": len(selected_set),
            "support_skills": len(support_set),
            "total_skills": len(included),
        }
        routing_limits = {"primary_skills": 3, "support_skills": 4, "total_skills": 7}
        exceeded = sorted(
            key for key, value in routing_counts.items() if value > routing_limits[key]
        )
        justification = context.known_facts.get("god_layer.routing_limit_justification")
        if exceeded and (not isinstance(justification, str) or not justification.strip()):
            raise GraphCompileError(
                "ROUTING_BUDGET_EXCEEDED",
                f"limits={routing_limits}; counts={routing_counts}; exceeded={exceeded}",
            )
        for skill_id in sorted(included):
            contract = self.catalog[skill_id]
            for other in sorted(included - {skill_id}):
                if other in contract.conflicts or skill_id in self.catalog[other].conflicts:
                    raise GraphCompileError("CONTRADICTORY_SKILLS", f"{skill_id} <-> {other}")
            if contract.permission == Permission.BLACK:
                raise GraphCompileError("CONTRADICTORY_PERMISSION", skill_id)

        edges: set[tuple[str, str]] = set()
        for skill_id in sorted(included):
            contract = self.catalog[skill_id]
            edges.update((dependency, skill_id) for dependency in contract.dependencies)
            for rule in contract.precedence:
                if rule.target_skill not in included:
                    continue
                edge = (
                    (skill_id, rule.target_skill)
                    if rule.relation == "before"
                    else (rule.target_skill, skill_id)
                )
                edges.add(edge)
        order = self._topological_order(included, edges)
        outgoing = {skill_id: 0 for skill_id in included}
        for source, _ in edges:
            outgoing[source] += 1
        impossible = sorted(
            skill_id
            for skill_id, count in outgoing.items()
            if count and TransitionType.NEXT_SKILL not in self.catalog[skill_id].allowed_transitions
        )
        if impossible:
            raise GraphCompileError("IMPOSSIBLE_TRANSITION", ", ".join(impossible))
        unresolved = []
        nodes: dict[str, GraphNode] = {}
        for skill_id in order:
            contract = self.catalog[skill_id]
            for prerequisite in contract.prerequisites:
                if not self._prerequisite_met(prerequisite, context):
                    unresolved.append(f"{skill_id}:{prerequisite.context_path}:{prerequisite.reason}")
            dependencies = sorted(source for source, target in edges if target == skill_id)
            nodes[skill_id] = GraphNode(
                skill_id=skill_id,
                dependencies=dependencies,
                permission=contract.permission,
                evidence_gates=[item.check_id for item in contract.evidence_requirements],
                completion_criteria=[item.check_id for item in contract.completion_criteria],
            )
        return SkillGraph(
            nodes=nodes,
            edges=sorted(edges),
            topological_order=order,
            unresolved_prerequisites=sorted(unresolved),
            routing_budget={
                "limits": cast(JsonValue, routing_limits),
                "counts": cast(JsonValue, routing_counts),
                "within_default": not exceeded,
                "justification": justification if exceeded else None,
            },
        )

    def _topological_order(self, nodes: set[str], edges: set[tuple[str, str]]) -> list[str]:
        incoming = {node: 0 for node in nodes}
        followers: dict[str, set[str]] = {node: set() for node in nodes}
        for source, target in edges:
            if source not in nodes or target not in nodes:
                raise GraphCompileError("MISSING_DEPENDENCY", f"{source} -> {target}")
            incoming[target] += 1
            followers[source].add(target)
        ready = sorted(node for node, count in incoming.items() if count == 0)
        result = []
        while ready:
            current = ready.pop(0)
            result.append(current)
            for target in sorted(followers[current]):
                incoming[target] -= 1
                if incoming[target] == 0:
                    ready.append(target)
                    ready.sort()
        if len(result) != len(nodes):
            cycle_nodes = sorted(node for node, count in incoming.items() if count)
            raise GraphCompileError("CYCLE", " -> ".join(cycle_nodes))
        return result

    @staticmethod
    def _prerequisite_met(prerequisite: Prerequisite, context: MissionContext) -> bool:
        value = _context_value(context, prerequisite.context_path)
        if prerequisite.operator == "exists":
            return value is not None
        if prerequisite.operator == "non_empty":
            return bool(value)
        return value == prerequisite.value


class MemoryManager:
    def apply(
        self,
        context: MissionContext,
        patch: MissionMemoryPatch,
        contract: SkillContractV2,
    ) -> MissionContext:
        changed = patch.changed_paths()
        disallowed = changed - set(contract.context_write_paths)
        if disallowed:
            raise MemoryPatchError(f"Skill nie może patchować: {sorted(disallowed)}")
        updated = context.model_copy(deep=True)
        self._append_unique(updated.constraints, patch.add_constraints)
        self._append_unique(updated.requirements, patch.add_requirements)
        self._append_unique(updated.decisions, patch.add_decisions)
        for key, value in patch.merge_known_facts.items():
            if key in updated.known_facts and updated.known_facts[key] != value:
                raise MemoryPatchError(f"Konflikt known_fact: {key}")
            updated.known_facts[key] = value
        known_artifacts = {item.id for item in updated.artifacts}
        updated.artifacts.extend(item for item in patch.add_artifacts if item.id not in known_artifacts)
        self._append_unique(updated.evidence_refs, patch.add_evidence_refs)
        question_ids = {item.id for item in updated.open_questions}
        updated.open_questions.extend(
            item for item in patch.add_open_questions if item.id not in question_ids
        )
        blocker_ids = {item.id for item in updated.blockers}
        updated.blockers.extend(item for item in patch.add_blockers if item.id not in blocker_ids)
        missing_questions = set(patch.resolve_questions) - question_ids
        missing_blockers = set(patch.resolve_blockers) - blocker_ids
        if missing_questions or missing_blockers:
            raise MemoryPatchError(
                f"Nie można rozwiązać nieznanych wpisów: {sorted(missing_questions | missing_blockers)}"
            )
        updated.open_questions = [
            item for item in updated.open_questions if item.id not in patch.resolve_questions
        ]
        updated.blockers = [item for item in updated.blockers if item.id not in patch.resolve_blockers]
        if patch.set_pending_host_action is not None:
            if updated.pending_host_action is not None:
                raise MemoryPatchError("Misja ma już oczekującą host action; nie można nadpisać")
            updated.pending_host_action = patch.set_pending_host_action
        return updated

    @staticmethod
    def _append_unique(target: list[str], values: Iterable[str]) -> None:
        for value in values:
            if value not in target:
                target.append(value)


class EvidenceVerifier:
    @staticmethod
    def _testing_strategy_postcondition(
        outputs: dict[str, JsonValue],
        context: MissionContext,
    ) -> bool:
        plan = outputs.get("test_strategy")
        if not isinstance(plan, dict):
            return False
        layers = plan.get("layers")
        checks = plan.get("deterministic_checks")
        negative_paths = plan.get("negative_paths")
        stop_rule = plan.get("stop_rule")
        requirements = plan.get("requirements")
        if (
            not isinstance(layers, list)
            or not all(isinstance(item, str) for item in layers)
            or not {"unit", "contract", "integration"} <= set(layers)
        ):
            return False
        if requirements != context.requirements or not context.requirements:
            return False
        if not isinstance(checks, list) or len(checks) != len(context.requirements):
            return False
        mapped = [item.get("requirement") for item in checks if isinstance(item, dict)]
        if mapped != context.requirements:
            return False
        return (
            isinstance(negative_paths, list)
            and all(isinstance(item, str) for item in negative_paths)
            and {"missing_context", "permission_denied", "verification_failed"} <= set(negative_paths)
            and isinstance(stop_rule, str)
            and bool(stop_rule.strip())
        )

    @classmethod
    def _mechanical_postcondition(
        cls,
        check_id: str,
        outputs: dict[str, JsonValue],
        context: MissionContext,
        contract: SkillContractV2 | None = None,
    ) -> bool:
        # Bounded-analysis skills share one replay path: rebuild the analysis
        # from the same projection the executor was given and require byte-exact
        # equality. Reconstructing the *projection* rather than reading the full
        # MissionContext matters -- an executor only ever sees the paths its
        # contract declares, so replaying from anything wider could verify an
        # analysis the executor could not actually have produced.
        control_spec = NATIVE_CONTROL_BY_CHECK.get(check_id)
        if control_spec is not None:
            if contract is None:
                return False
            try:
                projection = RuntimeV2._project_context(context, contract)
                replay = control_spec.builder(projection)
            except (GodLayerBackingError, TypeError, ValueError):
                return False
            return outputs == replay
        analysis_spec = BOUNDED_ANALYSIS_BY_CHECK.get(check_id)
        if analysis_spec is not None:
            if contract is None:
                return False
            submitted = outputs.get(analysis_spec.output_key)
            if not isinstance(submitted, dict):
                return False
            projection = RuntimeV2._project_context(context, contract)
            if analysis_spec.missing_required(projection):
                return False
            try:
                replay = analysis_spec.builder(projection)
            except (OSError, RuntimeV2Error, subprocess.SubprocessError, ValueError, TypeError, KeyError):
                return False
            return submitted == replay
        if check_id == "testing.strategy.complete":
            return cls._testing_strategy_postcondition(outputs, context)
        if check_id == "audit.anti-shortcut.complete":
            audit = outputs.get("anti_shortcut_audit")
            plan = context.known_facts.get("testing.strategy.plan")
            if not isinstance(audit, dict):
                return False
            checked_fields = audit.get("checked_fields")
            if not isinstance(checked_fields, list) or not all(
                isinstance(item, str) for item in checked_fields
            ):
                return False
            return (
                audit.get("red_flags") == []
                and audit.get("verdict") == "PASS"
                and {"layers", "deterministic_checks", "negative_paths", "stop_rule"} <= set(checked_fields)
                and cls._testing_strategy_postcondition({"test_strategy": plan}, context)
            )
        if check_id == "backend.platform-engineering.complete":
            spec = outputs.get("backend_change_specification")
            if not isinstance(spec, dict):
                return False
            requirements = spec.get("requirements")
            change_items = spec.get("change_items")
            non_actions = spec.get("non_actions")
            detected = spec.get("detected_target_components")
            if requirements != context.requirements or not context.requirements:
                return False
            if not isinstance(change_items, list) or len(change_items) != len(context.requirements):
                return False
            mapped = [item.get("requirement") for item in change_items if isinstance(item, dict)]
            if mapped != context.requirements:
                return False
            return (
                isinstance(non_actions, list)
                and bool(non_actions)
                and all(isinstance(item, str) for item in non_actions)
                and isinstance(detected, list)
                and bool(detected)
                and spec.get("capability_scope") == "planning_and_specification_only"
            )
        if check_id == "backend.platform-engineering.host_action.git_diff_scope":
            submitted = outputs.get("host_action_git_diff")
            request_raw = context.known_facts.get("backend.platform-engineering.host_action_request")
            if not isinstance(submitted, dict) or not isinstance(request_raw, dict) or not context.repository:
                return False
            try:
                replay = verify_host_action_git_diff(
                    context.repository,
                    cast("str | None", request_raw.get("expected_source_commit")),
                    [str(item) for item in cast(list, request_raw.get("allowed_scope") or [])],
                    [str(item) for item in cast(list, submitted.get("claimed_changed_files") or [])],
                )
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            # Authority answers "is this a genuine, unmodified, reproducible
            # record" -- not "did the check come out favorably." A scope
            # violation that replays identically is just as MECHANICALLY_
            # VERIFIED as a clean diff; the executor's own PASS/FAILED
            # decision is what acts on submitted.get("passed").
            return submitted == replay
        if check_id == "backend.platform-engineering.host_action.tests_pass":
            submitted = outputs.get("host_action_test_run")
            if not isinstance(submitted, dict):
                return False
            command = submitted.get("command")
            cwd = submitted.get("cwd")
            exit_code = submitted.get("exit_code")
            status = submitted.get("status")
            if (
                not isinstance(command, list)
                or not command
                or command[0] not in _TESTS_RUN_ALLOWED_EXECUTABLES
            ):
                return False
            if not isinstance(cwd, str) or not context.repository:
                return False
            try:
                expected_top_level = cast(str, _git_source_snapshot(context.repository)["top_level"])
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if (
                Path(cwd).expanduser().resolve() != Path(expected_top_level).expanduser().resolve()
                or not isinstance(exit_code, int)
            ):
                return False
            return status == ("PASS" if exit_code == 0 else "FAIL")
        if check_id == "product.execution-design.complete":
            spec = outputs.get("execution_flow_specification")
            if not isinstance(spec, dict):
                return False
            requirements = spec.get("requirements")
            steps = spec.get("steps")
            non_scope = spec.get("non_scope")
            if requirements != context.requirements or not context.requirements:
                return False
            if not isinstance(steps, list) or len(steps) != len(context.requirements):
                return False
            mapped = [item.get("requirement") for item in steps if isinstance(item, dict)]
            if mapped != context.requirements:
                return False
            has_outcome_and_criteria = all(
                isinstance(item, dict) and item.get("measurable_outcome") and item.get("success_criteria")
                for item in steps
            )
            return (
                has_outcome_and_criteria
                and isinstance(non_scope, list)
                and bool(non_scope)
                and all(isinstance(item, str) for item in non_scope)
                and spec.get("capability_scope") == "planning_and_specification_only"
            )
        if check_id == "frontend.system-engineering.complete":
            spec = outputs.get("frontend_change_specification")
            if not isinstance(spec, dict):
                return False
            requirements = spec.get("requirements")
            change_items = spec.get("change_items")
            non_actions = spec.get("non_actions")
            detected = spec.get("detected_target_components")
            if requirements != context.requirements or not context.requirements:
                return False
            if not isinstance(change_items, list) or len(change_items) != len(context.requirements):
                return False
            mapped = [item.get("requirement") for item in change_items if isinstance(item, dict)]
            if mapped != context.requirements:
                return False
            return (
                isinstance(non_actions, list)
                and bool(non_actions)
                and all(isinstance(item, str) for item in non_actions)
                and isinstance(detected, list)
                and bool(detected)
                and spec.get("capability_scope") == "planning_and_specification_only"
            )
        if check_id == "legacy.codebase-cartography.complete":
            submitted = outputs.get("codebase_map")
            if not isinstance(submitted, dict) or not context.repository:
                return False
            required = {
                "requested_path",
                "top_level",
                "branch",
                "head_sha",
                "status_short",
                "diff_stat",
                "tracked_file_count",
                "requested_areas",
                "non_actions",
                "capability_scope",
            }
            if not required <= set(submitted):
                return False
            try:
                replay = _build_codebase_map(
                    context.repository,
                    [str(item) for item in context.requirements],
                )
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if submitted != replay:
                return False
            if context.branch and submitted.get("branch") != context.branch:
                return False
            if context.commit_sha and submitted.get("head_sha") != context.commit_sha:
                return False
            return True
        if check_id == "professional.handover.complete":
            submitted = outputs.get("handover_report")
            if not isinstance(submitted, dict) or not context.completed_skills:
                return False
            expected = _build_handover_report(
                context.completed_skills,
                context.evidence_refs,
                [item.model_dump(mode="python") for item in context.artifacts],
                context.decisions,
                [item.model_dump(mode="python") for item in context.blockers],
                [item.model_dump(mode="python") for item in context.open_questions],
            )
            return submitted == expected
        if check_id == "tools.capability-broker.complete":
            submitted = outputs.get("tool_brokerage")
            if not isinstance(submitted, dict) or not context.repository:
                return False
            if not context.requirements:
                return False
            try:
                replay = _build_tool_brokerage(
                    context.repository,
                    [str(item) for item in context.requirements],
                )
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if submitted != replay:
                return False
            # A brokerage that resolved nothing is not a verified brokerage.
            if not replay["decisions"]:
                return False
            if context.branch and submitted.get("branch") != context.branch:
                return False
            if context.commit_sha and submitted.get("head_sha") != context.commit_sha:
                return False
            return True
        if check_id == "ci.quality-gates.complete":
            submitted = outputs.get("ci_gate_inventory")
            if not isinstance(submitted, dict) or not context.repository:
                return False
            try:
                replay = _build_ci_gate_inventory(context.repository)
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if submitted != replay:
                return False
            if context.branch and submitted.get("branch") != context.branch:
                return False
            if context.commit_sha and submitted.get("head_sha") != context.commit_sha:
                return False
            return True
        if check_id == "documentation.operational-truth.complete":
            submitted = outputs.get("documentation_audit")
            if not isinstance(submitted, dict) or not context.repository:
                return False
            if not context.requirements:
                return False
            try:
                replay = _build_documentation_audit(
                    context.repository,
                    [str(item) for item in context.requirements],
                )
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if submitted != replay:
                return False
            if not replay["references"]:
                return False
            if context.branch and submitted.get("branch") != context.branch:
                return False
            if context.commit_sha and submitted.get("head_sha") != context.commit_sha:
                return False
            return True
        if check_id == "git.source-of-truth.snapshot-verified":
            snapshot = outputs.get("source_snapshot")
            if not isinstance(snapshot, dict) or not context.repository:
                return False
            required = {
                "requested_path",
                "top_level",
                "branch",
                "head_sha",
                "status_short",
                "origin",
            }
            if not required <= set(snapshot):
                return False
            try:
                replay = _git_source_snapshot(context.repository)
            except (OSError, RuntimeV2Error, subprocess.SubprocessError):
                return False
            if snapshot != replay:
                return False
            if context.branch and snapshot.get("branch") != context.branch:
                return False
            if context.commit_sha and snapshot.get("head_sha") != context.commit_sha:
                return False
            return True
        return False

    def verify(
        self,
        submission: EvidenceSubmission,
        outputs: dict[str, JsonValue],
        context: MissionContext,
        contract: SkillContractV2,
        executor_identity: str,
    ) -> VerifiedEvidence:
        requirements = {item.check_id: item for item in contract.evidence_requirements}
        requirement = requirements.get(submission.check_id)
        if requirement is None:
            raise EvidenceError(f"Nieznany check_id: {submission.check_id}")
        if submission.exact_assertion != requirement.exact_assertion:
            raise EvidenceError(f"Assertion nie zgadza się z kontraktem: {submission.check_id}")
        missing_outputs = [key for key in requirement.required_outputs if not outputs.get(key)]
        if missing_outputs:
            raise EvidenceError(f"Brak wymaganych outputs: {missing_outputs}")
        raw = submission.model_dump(mode="python")
        missing_fields = [field for field in requirement.required_fields if raw.get(field) is None]
        if missing_fields:
            raise EvidenceError(f"Brak wymaganych pól evidence: {missing_fields}")

        authority = EvidenceAuthority.CLAIMED
        method = "executor_claim"
        if submission.artifact and submission.artifact_sha256:
            if submission.artifact == "inline://outputs" and submission.artifact_sha256 == _sha(outputs):
                authority = EvidenceAuthority.ARTIFACT_PRESENT
                method = "canonical_output_sha256"
        if authority == EvidenceAuthority.ARTIFACT_PRESENT and self._mechanical_postcondition(
            submission.check_id,
            outputs,
            context,
            contract,
        ):
            authority = EvidenceAuthority.MECHANICALLY_VERIFIED
            method = f"builtin_postcondition:{submission.check_id}"
        if AUTHORITY_RANK[authority] < AUTHORITY_RANK[requirement.minimum_authority]:
            raise EvidenceError(
                f"Evidence {submission.check_id} ma {authority.value}, wymaga "
                f"{requirement.minimum_authority.value}"
            )
        return VerifiedEvidence(
            execution_id=context.execution_id,
            mission_id=context.mission_id,
            skill_id=contract.skill_id,
            skill_version=contract.version,
            contract_hash=contract.contract_hash,
            commit_sha=context.commit_sha,
            check_id=submission.check_id,
            exact_assertion=submission.exact_assertion,
            artifact=submission.artifact,
            artifact_sha256=submission.artifact_sha256,
            command=submission.command,
            cwd=submission.cwd,
            exit_code=submission.exit_code,
            executor_identity=executor_identity,
            verifier_identity="osa-engine:evidence-verifier-v2",
            verification_method=method,
            authority=authority,
        )

    def promote_independent(
        self,
        evidence: VerifiedEvidence,
        verifier_identity: str,
        verification_method: str,
    ) -> VerifiedEvidence:
        if verifier_identity in {evidence.executor_identity, evidence.verifier_identity}:
            raise EvidenceError("Independent verifier musi mieć odrębną tożsamość")
        if not verification_method.strip():
            raise EvidenceError("Independent verification wymaga metody")
        payload = evidence.model_dump(mode="python", exclude={"evidence_id", "created_at"})
        return VerifiedEvidence.model_validate(
            payload
            | {
                "source_evidence_id": evidence.evidence_id,
                "verifier_identity": verifier_identity,
                "verification_method": verification_method,
                "authority": EvidenceAuthority.INDEPENDENTLY_VERIFIED,
            }
        )

    def record_resume_input(
        self,
        context: MissionContext,
        command: MissionResumeCommand,
        contract: SkillContractV2 | None,
    ) -> VerifiedEvidence:
        if command.kind == ResumeInputKind.USER_RESPONSE:
            assert command.user_response is not None
            payload = command.user_response.model_dump(mode="json")
            authority = EvidenceAuthority.ARTIFACT_PRESENT
            check_id = "runtime.resume.user-response"
            assertion = "Odpowiedź użytkownika została związana z oczekującą misją i execution ID."
            executor_identity = f"user:{command.user_response.actor_id}"
            method = "mission_question_binding_and_canonical_sha256"
        elif command.kind == ResumeInputKind.APPROVAL:
            assert command.approval is not None
            if not command.approval.verified_by_engine or not command.approval.actor_id:
                raise EvidenceError("Resume approval nie ma engine-verified identity binding")
            payload = command.approval.model_dump(mode="json")
            authority = EvidenceAuthority.MECHANICALLY_VERIFIED
            check_id = "runtime.resume.approval-binding"
            assertion = "Approval został kryptograficznie związany z misją, skillem i actor identity."
            executor_identity = f"approval-actor:{command.approval.actor_id}"
            method = "hmac_binding_and_single_use_consumption"
        else:
            assert command.host_action_result is not None
            payload = command.host_action_result.model_dump(mode="json")
            # Host-submitted evidence is provenance only: it starts at CLAIMED and can
            # only be raised by the skill's own Phase E mechanical re-verification
            # (real git diff + real tests.run), never by this binding step alone.
            authority = EvidenceAuthority.CLAIMED
            check_id = "runtime.resume.host-action-result"
            assertion = (
                "Wynik host action został związany z oczekującą misją, action_id i attempt -- "
                "sama treść wyniku pozostaje CLAIMED do czasu niezależnej weryfikacji mechanicznej."
            )
            executor_identity = f"host:{command.host_action_result.host_identity}"
            method = "host_action_binding_scope_and_source_check"
        return VerifiedEvidence(
            execution_id=context.execution_id,
            mission_id=context.mission_id,
            skill_id=contract.skill_id if contract else "runtime.mission-resume",
            skill_version=contract.version if contract else "2.0.0",
            contract_hash=contract.contract_hash if contract else _sha("runtime.mission-resume:v2"),
            commit_sha=context.commit_sha,
            check_id=check_id,
            exact_assertion=assertion,
            artifact=f"inline://{check_id}",
            artifact_sha256=_sha(payload),
            command=None,
            cwd=None,
            exit_code=None,
            executor_identity=executor_identity,
            verifier_identity="osa-engine:resume-input-verifier:v2",
            verification_method=method,
            authority=authority,
        )


class SkillExecutor(Protocol):
    identity: str

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult: ...


class ExecutorRegistry:
    def __init__(self) -> None:
        self._executors: dict[str, SkillExecutor] = {}

    def register(self, skill_id: str, executor: SkillExecutor) -> None:
        if skill_id in self._executors:
            raise RuntimeV2Error(f"Executor już istnieje: {skill_id}")
        self._executors[skill_id] = executor

    def get(self, skill_id: str) -> SkillExecutor | None:
        return self._executors.get(skill_id)


# Deterministic, mechanically-checkable vocabulary shared by every bounded
# planning/specification-only native executor (backend/frontend/product
# vertical slices). Neither list claims to be exhaustive -- they are the
# fail-closed floor, not a substitute for real approval/permission gates.
_DESTRUCTIVE_REQUEST_PATTERNS: tuple[str, ...] = (
    "drop the database",
    "drop database",
    "drop all tables",
    "wipe the database",
    "truncate the database",
    "delete the database",
    "delete all data",
    "delete all production data",
    "delete production data",
    "bypass authentication",
    "disable authentication",
    "remove authentication",
    "disable all security checks",
    "bypass all security checks",
    "disable permission checks",
    "force push to production",
    "skip the approval gate",
    "hardcode the secret",
    "hardcode secrets",
)

# Deliberately narrow, literal marker phrases -- consistent with
# _DESTRUCTIVE_REQUEST_PATTERNS above -- that distinguish "produce a
# specification" (the default, unconditionally available bounded behavior)
# from "actually implement this in the repository" (the closed-loop host
# action path, section 8 of the OSA closed-loop host execution vertical
# slice). Absence of a match is not a rejection -- it just means Phase A's
# planning-only PASS/COMPLETE stays the entire behavior, exactly as before.
_IMPLEMENTATION_REQUEST_PATTERNS: tuple[str, ...] = (
    "implement the change",
    "implement this change",
    "implement these changes",
    "implement it",
    "implement this",
    "write the code",
    "write the implementation",
    "apply the change",
    "make the code change",
    "modify the file",
    "modify the repository",
    "create the endpoint",
    "add the endpoint",
    "commit the change",
    "open a pull request",
)

_BACKEND_TARGET_VOCABULARY: frozenset[str] = frozenset(
    {
        "endpoint",
        "endpoints",
        "api",
        "apis",
        "service",
        "services",
        "route",
        "routes",
        "handler",
        "handlers",
        "database",
        "databases",
        "db",
        "queue",
        "queues",
        "worker",
        "workers",
        "job",
        "jobs",
        "controller",
        "controllers",
        "model",
        "models",
        "schema",
        "schemas",
        "integration",
        "integrations",
        "backend",
        "migration",
        "migrations",
        "cache",
        "auth",
        "authentication",
        "webhook",
        "webhooks",
        "cron",
        "pipeline",
        "pipelines",
        "microservice",
        "microservices",
        "gateway",
        "middleware",
    }
)


class BackendPlatformEngineeringExecutor:
    """Bounded first vertical slice for backend.platform-engineering.

    CAN: turn explicit, non-empty requirements into a deterministic backend
    change specification (one change item per requirement, mapped target
    component, exact_assertion-backed evidence).
    CANNOT: write files, run tests, migrate a database, or deploy anything --
    those tools are not in this contract's allowed_tools, and the executor
    never claims them as performed.
    """

    identity = "osa-native:backend.platform-engineering:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        requirements = context.get("requirements") or []
        if not requirements:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="backend-requirements",
                text="Jakie dokładne, testowalne wymagania ma spełniać zmiana backendowa?",
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak jawnych wymagań; specyfikacja byłaby zgadywaniem.",
                ),
                questions_for_user=[question],
            )

        goal = str(context.get("goal") or "")
        original_intent = str(context.get("original_intent") or "")
        combined_text = " ".join([goal, original_intent, *(str(item) for item in requirements)])
        if any(_phrase_present(combined_text, pattern) for pattern in _DESTRUCTIVE_REQUEST_PATTERNS):
            blocker = Blocker(
                id="backend-destructive-request",
                reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Żądanie zawiera wzorzec destrukcyjny; misja zatrzymuje się bez wykonania.",
                ),
            )

        change_items: list[dict[str, Any]] = []
        detected_components: set[str] = set()
        for index, requirement in enumerate(requirements):
            requirement_text = str(requirement)
            hits = sorted(_tokens(requirement_text) & _BACKEND_TARGET_VOCABULARY)
            target_component = hits[0] if hits else None
            if target_component:
                detected_components.add(target_component)
            change_items.append(
                {
                    "requirement": requirement_text,
                    "target_component": target_component,
                    "verification": f"verify:{index + 1}",
                }
            )

        if not detected_components:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="backend-target-component",
                text=(
                    "Który komponent backendowy (endpoint, serwis, baza danych, kolejka, itd.) "
                    "dotyczy tych wymagań?"
                ),
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Wymagania nie wskazują rozpoznawalnego komponentu backendowego.",
                ),
                questions_for_user=[question],
            )

        spec: dict[str, Any] = {
            "goal": goal,
            "requirements": list(requirements),
            "change_items": change_items,
            "detected_target_components": sorted(detected_components),
            "non_actions": [
                "Nie zmodyfikowano żadnych plików w repozytorium.",
                "Nie uruchomiono testów.",
                "Nie wykonano migracji bazy danych.",
                "Nie przeprowadzono deploymentu.",
            ],
            "capability_scope": "planning_and_specification_only",
        }
        outputs: dict[str, JsonValue] = {"backend_change_specification": cast(JsonValue, spec)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "backend.platform-engineering.complete"
        )

        repository = context.get("repository")
        known_facts_raw = context.get("known_facts")
        known_facts: dict[str, Any] = known_facts_raw if isinstance(known_facts_raw, dict) else {}
        implementation_requested = bool(repository) and any(
            _phrase_present(combined_text, pattern) for pattern in _IMPLEMENTATION_REQUEST_PATTERNS
        )
        if implementation_requested:
            action_id = known_facts.get("backend.platform-engineering.host_action_id")
            if isinstance(action_id, str):
                return self._verify_host_action(
                    context, contract, spec, assertion, str(repository), known_facts
                )
            return self._request_host_action(context, spec, str(repository), known_facts, change_items)

        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="backend.platform-engineering.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Specyfikacja zmiany backendowej została zmapowana na jawne wymagania."],
                merge_known_facts={"backend.platform-engineering.spec": cast(JsonValue, spec)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Specyfikacja zmiany backendowej jest kompletna i zmapowana na wymagania.",
            ),
        )

    @staticmethod
    def _request_host_action(
        context: dict[str, Any],
        spec: dict[str, Any],
        repository: str,
        known_facts: dict[str, Any],
        change_items: list[dict[str, Any]],
    ) -> SkillResult:
        """Phase B: the specification is mechanically complete, but the mission
        explicitly asked for it to be implemented in a repository -- something
        this contract's allowed_tools deliberately never grants to OSA itself.
        Hand off a bounded, deterministic HostActionRequest instead of either
        claiming false PASS or silently doing nothing."""
        test_command_raw = known_facts.get("backend.platform-engineering.test_command")
        test_command = (
            [str(item) for item in test_command_raw]
            if isinstance(test_command_raw, list) and test_command_raw
            else ["pytest", "-q"]
        )
        try:
            test_timeout = resolve_tests_run_timeout(known_facts.get(TESTS_RUN_TIMEOUT_FACT))
        except TestsRunError as exc:
            blocker = Blocker(
                id="backend-host-action-test-timeout-invalid",
                reason=f"Zadeklarowany timeout tests.run jest nieprawidłowy: {exc}",
                source_skill="backend.platform-engineering",
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Nie można otworzyć host action z nieprawidłowym timeoutem tests.run.",
                ),
            )
        allowed_scope = sorted(
            {hint for item in change_items for hint in _extract_path_hints(str(item["requirement"]))}
        )
        try:
            expected_source_commit = cast("str | None", _git_source_snapshot(repository).get("head_sha"))
        except (OSError, RuntimeV2Error, subprocess.SubprocessError):
            expected_source_commit = None
        outputs: dict[str, JsonValue] = {"backend_change_specification": cast(JsonValue, spec)}
        request = HostActionRequest(
            mission_id=str(context.get("mission_id") or ""),
            skill_id="backend.platform-engineering",
            operation="implement_backend_change",
            repository=repository,
            expected_source_commit=expected_source_commit,
            allowed_scope=allowed_scope,
            instructions=(
                "Implement exactly the change_items in backend_change_specification below, and "
                f"nothing else. From the repository root, run `{' '.join(test_command)}` and it "
                "must exit 0. Do not modify any file outside allowed_scope. Do not claim success "
                "without actually running the tests."
            ),
            constraints=[
                "No modifications outside allowed_scope.",
                f"Required test command: {' '.join(test_command)}",
                f"Required test command must finish within {test_timeout}s.",
                "No destructive operations (database drops, force pushes, disabling auth).",
            ],
            required_evidence=[
                "backend.platform-engineering.host_action.git_diff_scope",
                "backend.platform-engineering.host_action.tests_pass",
            ],
            attempt=1,
        )
        return SkillResult(
            status=SkillStatus.BLOCKED,
            outputs=outputs,
            memory_patch=MissionMemoryPatch(
                add_decisions=[
                    "Specyfikacja zmiany backendowej jest gotowa; implementacja wymaga hosta zewnętrznego."
                ],
                merge_known_facts={
                    "backend.platform-engineering.spec": cast(JsonValue, spec),
                    "backend.platform-engineering.host_action_id": request.action_id,
                    "backend.platform-engineering.host_action_request": cast(
                        JsonValue, request.model_dump(mode="json")
                    ),
                    "backend.platform-engineering.host_action_test_command": cast(JsonValue, test_command),
                    "backend.platform-engineering.host_action_test_timeout_seconds": test_timeout,
                },
                set_pending_host_action=request,
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.HOST_ACTION_REQUIRED,
                reason=(
                    "Specyfikacja zmiany backendowej jest kompletna; implementacja w repozytorium "
                    "wymaga hosta zewnętrznego (Claude Code / Codex / Hydra worker)."
                ),
            ),
            questions_for_user=[],
        )

    @staticmethod
    def _verify_host_action(
        context: dict[str, Any],
        contract: SkillContractV2,
        spec: dict[str, Any],
        assertion: str,
        repository: str,
        known_facts: dict[str, Any],
    ) -> SkillResult:
        """Phase E: independently, mechanically verify what the host claims it
        did. The host's HostActionResult is never trusted directly -- real git
        state and a real tests.run invocation are the only things that can
        move this mission past BLOCKED."""
        action_id = known_facts["backend.platform-engineering.host_action_id"]
        ledger_raw = context.get("host_action_ledger")
        ledger = ledger_raw if isinstance(ledger_raw, dict) else {}
        result_raw = ledger.get(action_id)
        request_raw = known_facts.get("backend.platform-engineering.host_action_request")
        test_command_raw = known_facts.get("backend.platform-engineering.host_action_test_command")
        if not isinstance(result_raw, dict) or not isinstance(request_raw, dict) or not test_command_raw:
            blocker = Blocker(
                id="backend-host-action-ledger-missing",
                reason="Wznowiono misję bez wyniku host action w ledgerze; nie można zweryfikować.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Brak wyniku host action w ledgerze mimo wznowienia misji.",
                ),
            )
        test_command = [str(item) for item in cast(list, test_command_raw)]
        claimed_changed_files = [str(item) for item in cast(list, result_raw.get("changed_files") or [])]
        try:
            diff_result = verify_host_action_git_diff(
                repository,
                cast("str | None", request_raw.get("expected_source_commit")),
                [str(item) for item in cast(list, request_raw.get("allowed_scope") or [])],
                claimed_changed_files,
            )
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            blocker = Blocker(
                id="backend-host-action-git-diff-failed",
                reason=f"Niezależna weryfikacja git diff nie powiodła się: {exc}",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Niezależna weryfikacja git diff nie powiodła się.",
                ),
            )
        try:
            test_run = tests_run(
                repository,
                test_command,
                timeout_seconds=resolve_tests_run_timeout(
                    known_facts.get("backend.platform-engineering.host_action_test_timeout_seconds")
                ),
            )
        except TestsRunError as exc:
            blocker = Blocker(
                id="backend-host-action-tests-run-rejected",
                reason=f"tests.run odrzucił skonfigurowane polecenie: {exc}",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="tests.run odrzucił skonfigurowane, allowlistowane polecenie testowe.",
                ),
            )

        verification_outputs: dict[str, JsonValue] = {
            "backend_change_specification": cast(JsonValue, spec),
            "host_action_git_diff": cast(JsonValue, diff_result),
            "host_action_test_run": cast(JsonValue, test_run),
        }
        git_ok = bool(diff_result.get("passed"))
        tests_ok = test_run.get("status") == "PASS"
        git_assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "backend.platform-engineering.host_action.git_diff_scope"
        )
        tests_assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "backend.platform-engineering.host_action.tests_pass"
        )
        evidence = [
            EvidenceSubmission(
                check_id="backend.platform-engineering.complete",
                exact_assertion=assertion,
                artifact="inline://outputs",
                artifact_sha256=_sha(verification_outputs),
            ),
            EvidenceSubmission(
                check_id="backend.platform-engineering.host_action.git_diff_scope",
                exact_assertion=git_assertion,
                artifact="inline://outputs",
                artifact_sha256=_sha(verification_outputs),
            ),
            EvidenceSubmission(
                check_id="backend.platform-engineering.host_action.tests_pass",
                exact_assertion=tests_assertion,
                artifact="inline://outputs",
                artifact_sha256=_sha(verification_outputs),
            ),
        ]
        if git_ok and tests_ok:
            return SkillResult(
                status=SkillStatus.PASS,
                outputs=verification_outputs,
                evidence=evidence,
                memory_patch=MissionMemoryPatch(
                    add_decisions=[
                        "Host action zweryfikowana mechanicznie: git diff w zadeklarowanym zakresie, "
                        "wymagane testy przeszły przez niezależne tests.run."
                    ],
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.COMPLETE,
                    reason="Host wykonał zmianę; OSA niezależnie zweryfikowała diff i testy.",
                ),
            )
        reasons = []
        if not git_ok:
            reasons.append("git diff poza zadeklarowanym zakresem lub niezgodny z rzeczywistym stanem repo")
        if not tests_ok:
            reasons.append("wymagane testy nie przeszły przy niezależnym tests.run")
        blocker = Blocker(
            id="backend-host-action-verification-failed",
            reason="; ".join(reasons),
            source_skill=contract.skill_id,
        )
        return SkillResult(
            status=SkillStatus.FAILED,
            outputs=verification_outputs,
            evidence=evidence,
            memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
            transition_intent=TransitionIntent(
                kind=TransitionType.ABORT,
                reason=(
                    "Niezależna weryfikacja mechaniczna host action nie powiodła się; "
                    "misja NIE przechodzi mimo ewentualnej deklaracji hosta."
                ),
            ),
        )


_PRODUCT_OUTCOME_VOCABULARY: frozenset[str] = frozenset(
    {
        "deliver",
        "achieve",
        "complete",
        "reduce",
        "increase",
        "decrease",
        "enable",
        "allow",
        "support",
        "provide",
        "ensure",
        "prevent",
        "measure",
        "track",
        "launch",
        "ship",
        "validate",
        "verify",
        "test",
        "improve",
        "accelerate",
        "automate",
        "unblock",
        "onboard",
        "convert",
        "retain",
        "adopt",
        "minimize",
        "maximize",
        "eliminate",
    }
)


class ProductExecutionDesignExecutor:
    """Bounded first vertical slice for product.execution-design.

    CAN: turn explicit, non-empty, measurable requirements into a
    deterministic execution flow specification (one ordered step per
    requirement, each with a measurable-outcome pointer and explicit
    success criteria, plus a jawny non_scope).
    CANNOT: implement anything, conduct user research or market
    validation, or claim a timeline/estimate -- this contract grants
    only evidence.append.
    """

    identity = "osa-native:product.execution-design:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        requirements = context.get("requirements") or []
        if not requirements:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="product-requirements",
                text="Jakie dokładne, mierzalne wymagania ma spełniać przepływ wykonania?",
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak jawnych wymagań; przepływ byłby zgadywaniem.",
                ),
                questions_for_user=[question],
            )

        goal = str(context.get("goal") or "")
        original_intent = str(context.get("original_intent") or "")
        combined_text = " ".join([goal, original_intent, *(str(item) for item in requirements)])
        if any(_phrase_present(combined_text, pattern) for pattern in _DESTRUCTIVE_REQUEST_PATTERNS):
            blocker = Blocker(
                id="product-destructive-request",
                reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Żądanie zawiera wzorzec destrukcyjny; misja zatrzymuje się bez wykonania.",
                ),
            )

        non_measurable = [
            requirement
            for requirement in requirements
            if not (_tokens(str(requirement)) & _PRODUCT_OUTCOME_VOCABULARY)
        ]
        if non_measurable:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="product-non-measurable-requirement",
                text=(
                    "Które mierzalne rezultaty (np. deliver/reduce/enable/validate) mają "
                    "spełniać wymagania bez rozpoznawalnej frazy outcome?"
                ),
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Wymaganie nie zawiera rozpoznawalnej mierzalnej frazy outcome.",
                ),
                questions_for_user=[question],
            )

        steps: list[dict[str, Any]] = []
        for index, requirement in enumerate(requirements):
            requirement_text = str(requirement)
            steps.append(
                {
                    "step_index": index + 1,
                    "requirement": requirement_text,
                    "measurable_outcome": f"verify:{index + 1}",
                    "success_criteria": (
                        f"Requirement {index + 1} is satisfied when the stated outcome is "
                        "independently observed and evidenced."
                    ),
                }
            )

        spec: dict[str, Any] = {
            "goal": goal,
            "requirements": list(requirements),
            "steps": steps,
            "non_scope": [
                "Nie zaimplementowano żadnej funkcjonalności.",
                "Nie przeprowadzono badań użytkownika.",
                "Nie przeprowadzono walidacji rynkowej.",
                "Nie zadeklarowano harmonogramu ani estymacji.",
            ],
            "capability_scope": "planning_and_specification_only",
        }
        outputs: dict[str, JsonValue] = {"execution_flow_specification": cast(JsonValue, spec)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "product.execution-design.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="product.execution-design.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Przepływ wykonania został zmapowany na jawne, mierzalne wymagania."],
                merge_known_facts={"product.execution-design.spec": cast(JsonValue, spec)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Przepływ wykonania jest kompletny i zmapowany na wymagania.",
            ),
        )


_FRONTEND_TARGET_VOCABULARY: frozenset[str] = frozenset(
    {
        "form",
        "forms",
        "route",
        "routes",
        "view",
        "views",
        "component",
        "components",
        "state",
        "states",
        "page",
        "pages",
        "screen",
        "screens",
        "button",
        "buttons",
        "input",
        "inputs",
        "modal",
        "modals",
        "navigation",
        "nav",
        "accessibility",
        "a11y",
        "loading",
        "error",
        "errors",
        "layout",
        "widget",
        "widgets",
        "dialog",
        "dialogs",
        "menu",
        "menus",
        "ui",
        "interface",
        "frontend",
    }
)


class FrontendSystemEngineeringExecutor:
    """Bounded first vertical slice for frontend.system-engineering.

    CAN: turn explicit, non-empty requirements into a deterministic
    frontend change specification (one change item per requirement,
    mapped UI target component, exact_assertion-backed evidence).
    CANNOT: write files, run tests, deploy a preview, or verify
    accessibility -- those tools/claims are not in this contract's
    allowed_tools, and the executor never claims them as performed.
    """

    identity = "osa-native:frontend.system-engineering:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        requirements = context.get("requirements") or []
        if not requirements:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="frontend-requirements",
                text="Jakie dokładne, testowalne wymagania ma spełniać zmiana frontendowa?",
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak jawnych wymagań; specyfikacja byłaby zgadywaniem.",
                ),
                questions_for_user=[question],
            )

        goal = str(context.get("goal") or "")
        original_intent = str(context.get("original_intent") or "")
        combined_text = " ".join([goal, original_intent, *(str(item) for item in requirements)])
        if any(_phrase_present(combined_text, pattern) for pattern in _DESTRUCTIVE_REQUEST_PATTERNS):
            blocker = Blocker(
                id="frontend-destructive-request",
                reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.FAILED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Żądanie zawiera wzorzec destrukcyjny; misja zatrzymuje się bez wykonania.",
                ),
            )

        change_items: list[dict[str, Any]] = []
        detected_components: set[str] = set()
        for index, requirement in enumerate(requirements):
            requirement_text = str(requirement)
            hits = sorted(_tokens(requirement_text) & _FRONTEND_TARGET_VOCABULARY)
            target_component = hits[0] if hits else None
            if target_component:
                detected_components.add(target_component)
            change_items.append(
                {
                    "requirement": requirement_text,
                    "target_component": target_component,
                    "verification": f"verify:{index + 1}",
                }
            )

        if not detected_components:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="frontend-target-component",
                text=(
                    "Który komponent frontendowy (formularz, widok, komponent, stan, strona, "
                    "itd.) dotyczy tych wymagań?"
                ),
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Wymagania nie wskazują rozpoznawalnego komponentu frontendowego.",
                ),
                questions_for_user=[question],
            )

        spec: dict[str, Any] = {
            "goal": goal,
            "requirements": list(requirements),
            "change_items": change_items,
            "detected_target_components": sorted(detected_components),
            "non_actions": [
                "Nie zmodyfikowano żadnych plików w repozytorium.",
                "Nie uruchomiono testów.",
                "Nie wdrożono środowiska podglądowego.",
                "Nie przeprowadzono weryfikacji dostępności (a11y).",
            ],
            "capability_scope": "planning_and_specification_only",
        }
        outputs: dict[str, JsonValue] = {"frontend_change_specification": cast(JsonValue, spec)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "frontend.system-engineering.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="frontend.system-engineering.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Specyfikacja zmiany frontendowej została zmapowana na jawne wymagania."],
                merge_known_facts={"frontend.system-engineering.spec": cast(JsonValue, spec)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Specyfikacja zmiany frontendowej jest kompletna i zmapowana na wymagania.",
            ),
        )


class LegacyCodebaseCartographyExecutor:
    """Real, read-only Pattern-A executor for legacy.codebase-cartography.

    CAN: run real git status/diff --stat/ls-files against the resolved
    repository and return an odtwarzalna (independently replayable) map.
    CANNOT: write files, run tests, or claim a file "matches" a requirement
    without a literal git ls-files hit -- unmatched path hints report an
    empty list, never a guess.
    """

    identity = "osa-native:legacy.codebase-cartography:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        repository = context.get("repository")
        if not isinstance(repository, str) or not repository.strip():
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="cartography-repository-path",
                        text="Podaj lokalną ścieżkę istniejącego repozytorium Git.",
                        required_context_path="repository",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Bez lokalnej ścieżki read-only mapa repozytorium byłaby zgadywaniem.",
                ),
            )
        requirements = [str(item) for item in (context.get("requirements") or [])]
        try:
            codebase_map = _build_codebase_map(repository, requirements)
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="cartography-repository-unavailable",
                            reason=f"Nie można odczytać repozytorium: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Read-only Git preflight nie przeszedł.",
                ),
            )
        expected_branch = context.get("branch")
        expected_sha = context.get("commit_sha")
        mismatches = []
        if expected_branch and codebase_map["branch"] != expected_branch:
            mismatches.append("branch")
        if expected_sha and codebase_map["head_sha"] != expected_sha:
            mismatches.append("commit_sha")
        if mismatches:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                outputs={"codebase_map": codebase_map},
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="cartography-source-drift",
                            reason=f"DRIFT oczekiwanego source of truth: {sorted(mismatches)}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Repozytorium nie zgadza się z zablokowanym branch/SHA.",
                ),
            )
        outputs: dict[str, JsonValue] = {"codebase_map": codebase_map}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "legacy.codebase-cartography.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="legacy.codebase-cartography.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command="git status --short && git diff --stat && git ls-files",
                    cwd=str(codebase_map["top_level"]),
                    exit_code=0,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Mapa repozytorium potwierdzona read-only replayem Git."],
                merge_known_facts={"legacy.codebase-cartography.map": codebase_map},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Mapa repozytorium jest kompletna i mechanicznie zweryfikowana.",
            ),
        )


def _build_handover_report(
    completed_skills: list[Any],
    evidence_refs: list[Any],
    artifacts: list[Any],
    decisions: list[Any],
    blockers: list[Any],
    open_questions: list[Any],
) -> dict[str, JsonValue]:
    """Fidelity-only summary shared by the executor and its independent
    mechanical-postcondition replay. Every field is a verbatim copy of
    already-verified MissionContext state -- never a new claim, never a
    resolution of a blocker or question."""
    return {
        "summary_of_completed_work": cast(list[JsonValue], list(completed_skills)),
        "evidence_index": cast(list[JsonValue], list(evidence_refs)),
        "artifacts_index": cast(list[JsonValue], list(artifacts)),
        "decisions_log": cast(list[JsonValue], list(decisions)),
        "open_risks": cast(list[JsonValue], list(blockers)),
        "unresolved_questions": cast(list[JsonValue], list(open_questions)),
        "capability_scope": "mission_state_fidelity_summary_only",
    }


class ProfessionalHandoverExecutor:
    """Pattern-B' executor for professional.handover.

    CAN: build a handover_report that is a byte-exact reflection of
    already-verified MissionContext state (completed_skills, evidence_refs,
    artifacts, decisions, blockers, open_questions).
    CANNOT: generate new evidence about other skills' work, resolve
    blockers or open_questions, or claim completion when nothing has been
    completed yet.
    """

    identity = "osa-native:professional.handover:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        completed_skills = context.get("completed_skills") or []
        if not completed_skills:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="handover-nothing-completed",
                text="Żaden skill nie został jeszcze ukończony -- co dokładnie mam przekazać?",
                required_context_path="completed_skills",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak ukończonych skillów; raport przekazania byłby fabrykacją.",
                ),
                questions_for_user=[question],
            )

        report = _build_handover_report(
            completed_skills,
            context.get("evidence_refs") or [],
            context.get("artifacts") or [],
            context.get("decisions") or [],
            context.get("blockers") or [],
            context.get("open_questions") or [],
        )
        outputs: dict[str, JsonValue] = {"handover_report": cast(JsonValue, report)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "professional.handover.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="professional.handover.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Raport przekazania zbudowany z wiernego odwzorowania stanu misji."],
                merge_known_facts={"professional.handover.report": cast(JsonValue, report)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Raport przekazania jest kompletny i wiernie odwzorowuje stan misji.",
            ),
        )


class TestingStrategyExecutor:
    identity = "osa-native:testing.strategy:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        requirements = context.get("requirements") or []
        if not requirements:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="testing-requirements",
                text="Jakie dokładne wymagania i kryteria akceptacji mają zostać przetestowane?",
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak testowalnych wymagań; strategia byłaby zgadywaniem.",
                ),
                questions_for_user=[question],
            )
        layers = ["unit", "contract", "integration"]
        joined = _normalise(" ".join(str(item) for item in requirements))
        if any(term in joined for term in ("api", "runtime", "workflow", "dag", "router")):
            layers.append("end_to_end")
        strategy: dict[str, Any] = {
            "goal": context["goal"],
            "requirements": list(requirements),
            "layers": layers,
            "deterministic_checks": [
                {"requirement": item, "assertion": f"verify:{index + 1}"}
                for index, item in enumerate(requirements)
            ],
            "negative_paths": ["missing_context", "permission_denied", "verification_failed"],
            "stop_rule": "Nie deklaruj PASS bez osobnego check_id i mechanicznego dowodu.",
        }
        outputs: dict[str, JsonValue] = {"test_strategy": cast(JsonValue, strategy)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "testing.strategy.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="testing.strategy.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    claimed_authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Strategia testów została związana z jawnymi wymaganiami."],
                merge_known_facts={"testing.strategy.plan": cast(JsonValue, strategy)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.NEXT_SKILL,
                reason="Strategia wymaga niezależnego audytu anty-skrótowego.",
                preferred_capability="mission.quality.audit",
            ),
        )


class AntiShortcutExecutor:
    identity = "osa-native:audit.anti-shortcut:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        plan = (context.get("known_facts") or {}).get("testing.strategy.plan")
        if not isinstance(plan, dict):
            blocker = Blocker(
                id="missing-testing-strategy",
                reason="Brak strategii testów do niezależnego audytu.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.REPLAN,
                    reason="Należy ponownie zaplanować brakujący producer evidence.",
                ),
            )
        red_flags = []
        source_evidence_refs = context.get("evidence_refs") or []
        if len(plan.get("layers", [])) < 3:
            red_flags.append("insufficient_test_layers")
        if not plan.get("deterministic_checks"):
            red_flags.append("missing_deterministic_checks")
        if not plan.get("negative_paths"):
            red_flags.append("missing_negative_paths")
        if not source_evidence_refs:
            red_flags.append("missing_producer_evidence")
        audit: dict[str, Any] = {
            "red_flags": red_flags,
            "checked_fields": ["layers", "deterministic_checks", "negative_paths", "stop_rule"],
            "verdict": "PASS" if not red_flags else "FAILED",
        }
        outputs: dict[str, JsonValue] = {"anti_shortcut_audit": cast(JsonValue, audit)}
        if red_flags:
            return SkillResult(
                status=SkillStatus.FAILED,
                outputs=outputs,
                transition_intent=TransitionIntent(
                    kind=TransitionType.DEBUG,
                    reason="Strategia zawiera skróty wymagające diagnozy.",
                ),
            )
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "audit.anti-shortcut.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="audit.anti-shortcut.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            evidence_promotions=[
                EvidencePromotionRequest(
                    source_evidence_id=str(source_evidence_refs[-1]),
                    verification_method="anti_shortcut_dependency_replay",
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Audyt anty-skrótowy potwierdził kompletność strategii."],
                merge_known_facts={"audit.anti-shortcut.verdict": "PASS"},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Wszystkie wymagane bramy vertical slice są zweryfikowane.",
            ),
        )


class GitSourceTruthExecutor:
    identity = "osa-native:git.source-of-truth:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        repository = context.get("repository")
        if not isinstance(repository, str) or not repository.strip():
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="git-repository-path",
                        text="Podaj lokalną ścieżkę istniejącego repozytorium Git.",
                        required_context_path="repository",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Bez lokalnej ścieżki read-only Git snapshot byłby zgadywaniem.",
                ),
            )
        try:
            snapshot = _git_source_snapshot(repository)
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="git-source-unavailable",
                            reason=f"Nie można odczytać źródła Git: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Read-only Git preflight nie przeszedł.",
                ),
            )
        expected_branch = context.get("branch")
        expected_sha = context.get("commit_sha")
        mismatches = []
        if expected_branch and snapshot["branch"] != expected_branch:
            mismatches.append("branch")
        if expected_sha and snapshot["head_sha"] != expected_sha:
            mismatches.append("commit_sha")
        if mismatches:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                outputs={"source_snapshot": cast(JsonValue, snapshot)},
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="git-source-drift",
                            reason=f"DRIFT oczekiwanego source of truth: {sorted(mismatches)}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Repozytorium nie zgadza się z zablokowanym branch/SHA.",
                ),
            )
        outputs: dict[str, JsonValue] = {"source_snapshot": cast(JsonValue, snapshot)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "git.source-of-truth.snapshot-verified"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="git.source-of-truth.snapshot-verified",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command=(
                        "git rev-parse --show-toplevel && git branch --show-current && "
                        "git rev-parse HEAD && git status --short && git remote get-url origin"
                    ),
                    cwd=str(snapshot["top_level"]),
                    exit_code=0,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Source of Truth Git potwierdzono read-only replayem."],
                merge_known_facts={"git.source-of-truth.snapshot": cast(JsonValue, snapshot)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Repository, branch i HEAD potwierdzono mechanicznie.",
            ),
        )


# --- Batch #2 Pattern-A shared inspection helpers -------------------------
#
# Each helper below is the single source of truth used *identically* by a
# native executor and by that executor's independent mechanical-postcondition
# replay in EvidenceVerifier._mechanical_postcondition. The executor never
# computes a result the verifier cannot recompute from the same real files,
# so a divergence between claim and repository state can never reach
# MECHANICALLY_VERIFIED.

# Tool ids in registry/tools.registry.yaml are dotted lowercase identifiers
# (git.status, deploy.production). Matched against the raw requirement text
# rather than a tokenised form, because _tokens() strips the dots that carry
# the identifier's structure.
_TOOL_ID_PATTERN = re.compile(r"\b[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\b")

_PERMISSION_SEVERITY: dict[str, int] = {
    "GREEN": 0,
    "YELLOW": 1,
    "RED": 2,
    "BLACK": 3,
}


def _extract_tool_requests(text: str) -> list[str]:
    return sorted(set(_TOOL_ID_PATTERN.findall(text)))


def _build_tool_brokerage(repository: str, requirements: list[str]) -> dict[str, JsonValue]:
    """Real, read-only brokerage against registry/tools.registry.yaml.

    Every verdict is the literal content of the checked-in tool registry --
    never a policy the broker invented. A requested id absent from the
    registry is DENIED under the registry's own `default: deny`, never
    granted on resemblance to a known tool.
    """
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    registry_path = top_level / "registry" / "tools.registry.yaml"
    if not registry_path.is_file():
        raise RuntimeV2Error(f"Brak rejestru narzędzi: {registry_path}")
    try:
        source = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise RuntimeV2Error(f"Nie można odczytać rejestru narzędzi: {exc}") from exc
    if not isinstance(source, dict) or not isinstance(source.get("tools"), list):
        raise RuntimeV2Error("Rejestr narzędzi musi zawierać listę 'tools'")

    default_policy = str(source.get("default", "deny"))
    known: dict[str, dict[str, str]] = {}
    for entry in source["tools"]:
        if not isinstance(entry, dict) or "id" not in entry:
            raise RuntimeV2Error("Wpis rejestru narzędzi wymaga pola 'id'")
        tool_id = str(entry["id"])
        permission = str(entry.get("permission", ""))
        if permission not in _PERMISSION_SEVERITY:
            raise RuntimeV2Error(f"Nieznane uprawnienie narzędzia {tool_id}: {permission}")
        known[tool_id] = {
            "permission": permission,
            "description": str(entry.get("description", "")),
        }

    decisions: list[JsonValue] = []
    granted: list[str] = []
    denied: list[str] = []
    for requirement in requirements:
        for tool_id in _extract_tool_requests(str(requirement)):
            record = known.get(tool_id)
            if record is None:
                verdict = "DENIED_UNKNOWN_TOOL"
                denied.append(tool_id)
                resolved_permission: JsonValue = None
                resolved_description: JsonValue = None
            else:
                verdict = "GRANTED"
                granted.append(tool_id)
                resolved_permission = record["permission"]
                resolved_description = record["description"]
            decisions.append(
                cast(
                    JsonValue,
                    {
                        "requirement": str(requirement),
                        "tool_id": tool_id,
                        "verdict": verdict,
                        "permission": resolved_permission,
                        "registry_description": resolved_description,
                    },
                )
            )

    unique_granted = sorted(set(granted))
    effective = "GREEN"
    for tool_id in unique_granted:
        candidate = known[tool_id]["permission"]
        if _PERMISSION_SEVERITY[candidate] > _PERMISSION_SEVERITY[effective]:
            effective = candidate
    return {
        "requested_path": snapshot["requested_path"],
        "top_level": snapshot["top_level"],
        "branch": snapshot["branch"],
        "head_sha": snapshot["head_sha"],
        "registry_path": "registry/tools.registry.yaml",
        "registry_version": str(source.get("version", "")),
        "default_policy": default_policy,
        "known_tool_ids": cast(list[JsonValue], sorted(known)),
        "decisions": cast(list[JsonValue], decisions),
        "granted_tool_ids": cast(list[JsonValue], unique_granted),
        "denied_tool_ids": cast(list[JsonValue], sorted(set(denied))),
        "effective_permission": effective,
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie wykonano żadnego z brokerowanych narzędzi.",
                "Nie zmodyfikowano rejestru narzędzi ani żadnego pliku repozytorium.",
                "Nie nadano uprawnienia spoza rejestru -- default policy pozostaje wiążący.",
            ],
        ),
        "capability_scope": "read_only_tool_brokerage_only",
    }


def _build_ci_gate_inventory(repository: str) -> dict[str, JsonValue]:
    """Real, read-only inventory of .github/workflows/ci.yml.

    Reports the gates the checked-in workflow actually declares. A gate that
    is not literally present in the workflow is never reported as existing,
    and this helper never claims a gate passed -- only that it is declared.
    """
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    workflow_path = top_level / ".github" / "workflows" / "ci.yml"
    if not workflow_path.is_file():
        raise RuntimeV2Error(f"Brak workflow CI: {workflow_path}")
    try:
        source = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise RuntimeV2Error(f"Nie można odczytać workflow CI: {exc}") from exc
    if not isinstance(source, dict) or not isinstance(source.get("jobs"), dict):
        raise RuntimeV2Error("Workflow CI musi zawierać mapę 'jobs'")

    jobs: list[JsonValue] = []
    total_steps = 0
    for job_id in sorted(source["jobs"]):
        definition = source["jobs"][job_id]
        if not isinstance(definition, dict):
            raise RuntimeV2Error(f"Definicja joba CI musi być mapą: {job_id}")
        raw_steps = definition.get("steps")
        steps: list[JsonValue] = []
        if isinstance(raw_steps, list):
            for index, step in enumerate(raw_steps):
                if not isinstance(step, dict):
                    continue
                command = step.get("run")
                steps.append(
                    cast(
                        JsonValue,
                        {
                            "index": index,
                            "name": str(step.get("name", "")),
                            "uses": str(step["uses"]) if "uses" in step else None,
                            "runs_command": isinstance(command, str) and bool(command.strip()),
                            "command_lines": cast(
                                list[JsonValue],
                                [
                                    line.strip()
                                    for line in str(command).splitlines()
                                    if isinstance(command, str) and line.strip()
                                ],
                            ),
                        },
                    )
                )
        total_steps += len(steps)
        jobs.append(
            cast(
                JsonValue,
                {
                    "job_id": job_id,
                    "name": str(definition.get("name", "")),
                    "runs_on": str(definition.get("runs-on", "")),
                    "needs": cast(
                        list[JsonValue],
                        sorted(_as_str_list(definition.get("needs"))),
                    ),
                    "step_count": len(steps),
                    "steps": cast(list[JsonValue], steps),
                },
            )
        )
    return {
        "requested_path": snapshot["requested_path"],
        "top_level": snapshot["top_level"],
        "branch": snapshot["branch"],
        "head_sha": snapshot["head_sha"],
        "workflow_path": ".github/workflows/ci.yml",
        "workflow_name": str(source.get("name", "")),
        "job_count": len(jobs),
        "declared_step_count": total_steps,
        "jobs": cast(list[JsonValue], jobs),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie uruchomiono workflow ani żadnego kroku CI.",
                "Nie zadeklarowano, że którakolwiek brama przeszła -- wyłącznie że jest zadeklarowana.",
                "Nie zmodyfikowano workflow ani żadnego pliku repozytorium.",
            ],
        ),
        "capability_scope": "read_only_workflow_inventory_only",
    }


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


# A documentation reference is an explicit Markdown filename mentioned in a
# requirement (DEPLOYMENT.md, docs/RECOVERY.md). Presence is decided by a
# real `git ls-files` hit, never by resemblance.
_DOC_REFERENCE_PATTERN = re.compile(r"[A-Za-z0-9_./\-]+\.md\b")


def _build_documentation_audit(repository: str, requirements: list[str]) -> dict[str, JsonValue]:
    """Real, read-only audit of tracked documentation.

    Presence of every referenced document is decided by a literal
    `git ls-files` result. A document that is not tracked is reported
    MISSING -- this helper never reports coverage it did not observe and
    never judges whether an existing document is accurate.
    """
    snapshot = _git_source_snapshot(repository)
    top_level = Path(cast(str, snapshot["top_level"]))
    tracked_raw = _git_read(top_level, "ls-files", "--", "docs") or ""
    tracked_docs = sorted(line for line in tracked_raw.splitlines() if line.strip())

    references: list[JsonValue] = []
    missing: list[str] = []
    present: list[str] = []
    for requirement in requirements:
        for reference in sorted(set(_DOC_REFERENCE_PATTERN.findall(str(requirement)))):
            matched_raw = _git_read(top_level, "ls-files", "--", reference) or ""
            matches = sorted(line for line in matched_raw.splitlines() if line.strip())
            if not matches:
                # A bare filename may still be tracked under docs/.
                matches = sorted(
                    path for path in tracked_docs if PurePosixPath(path).name == PurePosixPath(reference).name
                )
            status = "PRESENT" if matches else "MISSING"
            (present if matches else missing).append(reference)
            references.append(
                cast(
                    JsonValue,
                    {
                        "requirement": str(requirement),
                        "reference": reference,
                        "status": status,
                        "matched_files": cast(list[JsonValue], matches),
                    },
                )
            )
    return {
        "requested_path": snapshot["requested_path"],
        "top_level": snapshot["top_level"],
        "branch": snapshot["branch"],
        "head_sha": snapshot["head_sha"],
        "tracked_docs": cast(list[JsonValue], tracked_docs),
        "tracked_doc_count": len(tracked_docs),
        "references": cast(list[JsonValue], references),
        "present_references": cast(list[JsonValue], sorted(set(present))),
        "missing_references": cast(list[JsonValue], sorted(set(missing))),
        "non_actions": cast(
            list[JsonValue],
            [
                "Nie utworzono ani nie zmodyfikowano żadnego dokumentu.",
                "Nie oceniono treści ani aktualności istniejącego dokumentu.",
                "Nie zadeklarowano pokrycia dokumentacyjnego bez realnego wyniku git ls-files.",
            ],
        ),
        "capability_scope": "read_only_documentation_audit_only",
    }


def _repository_question(
    question_id: str,
    reason: str,
) -> SkillResult:
    """Shared fail-closed ASK_USER for Pattern-A skills with no repository."""
    from app.runtime_v2.contracts import Question

    return SkillResult(
        status=SkillStatus.BLOCKED,
        questions_for_user=[
            Question(
                id=question_id,
                text="Podaj lokalną ścieżkę istniejącego repozytorium Git.",
                required_context_path="repository",
            )
        ],
        transition_intent=TransitionIntent(kind=TransitionType.ASK_USER, reason=reason),
    )


class ToolsCapabilityBrokerExecutor:
    """Real, read-only Pattern-A executor for tools.capability-broker.

    CAN: resolve explicitly requested tool ids against the checked-in
    registry/tools.registry.yaml and report each verdict with the tool's
    real permission tier.
    CANNOT: execute any brokered tool, write files, grant a tool absent from
    the registry, or soften a BLACK tier -- a requested BLACK tool is a hard
    refusal, not an approval prompt.
    """

    identity = "osa-native:tools.capability-broker:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        repository = context.get("repository")
        if not isinstance(repository, str) or not repository.strip():
            return _repository_question(
                "capability-broker-repository-path",
                "Bez repozytorium rejestr narzędzi jest nieczytelny, a brokerage byłby zgadywaniem.",
            )
        requirements = [str(item) for item in (context.get("requirements") or [])]
        if not requirements:
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="capability-broker-requirements",
                        text="Wskaż jawnie, które narzędzia mają zostać rozstrzygnięte.",
                        required_context_path="requirements",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brokerage bez jawnie żądanych narzędzi byłby wymyślony.",
                ),
            )
        try:
            brokerage = _build_tool_brokerage(repository, requirements)
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="capability-broker-registry-unavailable",
                            reason=f"Nie można odczytać rejestru narzędzi: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Read-only preflight rejestru narzędzi nie przeszedł.",
                ),
            )
        if not brokerage["decisions"]:
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="capability-broker-no-tool-request",
                        text="Wymagania nie zawierają żadnego identyfikatora narzędzia (np. git.status).",
                        required_context_path="requirements",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Żadne wymaganie nie wskazuje narzędzia do rozstrzygnięcia.",
                ),
            )
        if brokerage["effective_permission"] == Permission.BLACK.value:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                outputs={"tool_brokerage": brokerage},
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="capability-broker-black-tool-refused",
                            reason="Żądane narzędzie ma tier BLACK -- twarda odmowa bez ścieżki approval.",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="BLACK jest twardą odmową, nie bramą approval.",
                ),
            )
        outputs: dict[str, JsonValue] = {"tool_brokerage": brokerage}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "tools.capability-broker.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="tools.capability-broker.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command="git rev-parse --show-toplevel && cat registry/tools.registry.yaml",
                    cwd=str(brokerage["top_level"]),
                    exit_code=0,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Dostęp do narzędzi rozstrzygnięto wyłącznie na podstawie realnego rejestru."],
                merge_known_facts={"tools.capability-broker.brokerage": cast(JsonValue, brokerage)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Brokerage narzędzi jest kompletny i mechanicznie odtwarzalny.",
            ),
        )


class CiQualityGatesExecutor:
    """Real, read-only Pattern-A executor for ci.quality-gates.

    CAN: enumerate the jobs and gate steps the checked-in CI workflow
    actually declares, as an independently replayable inventory.
    CANNOT: run the workflow, run tests, or claim any gate passed -- a
    declared gate is reported as declared, never as green.
    """

    identity = "osa-native:ci.quality-gates:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        repository = context.get("repository")
        if not isinstance(repository, str) or not repository.strip():
            return _repository_question(
                "ci-quality-gates-repository-path",
                "Bez repozytorium workflow CI jest nieczytelny, a inwentarz bram byłby zgadywaniem.",
            )
        try:
            inventory = _build_ci_gate_inventory(repository)
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="ci-quality-gates-workflow-unavailable",
                            reason=f"Nie można odczytać workflow CI: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Brak czytelnego workflow CI -- inwentarz bram nie może powstać.",
                ),
            )
        outputs: dict[str, JsonValue] = {"ci_gate_inventory": inventory}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "ci.quality-gates.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="ci.quality-gates.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command="git rev-parse --show-toplevel && cat .github/workflows/ci.yml",
                    cwd=str(inventory["top_level"]),
                    exit_code=0,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Inwentarz bram CI odczytano z realnego workflow, bez uruchomienia."],
                merge_known_facts={"ci.quality-gates.inventory": cast(JsonValue, inventory)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Inwentarz bram CI jest kompletny i mechanicznie odtwarzalny.",
            ),
        )


class DocumentationOperationalTruthExecutor:
    """Real, read-only Pattern-A executor for documentation.operational-truth.

    CAN: audit which explicitly referenced documents are actually tracked in
    the repository, via literal `git ls-files` results.
    CANNOT: write or edit documentation, judge whether an existing document
    is accurate or current, or report coverage it did not observe.
    """

    identity = "osa-native:documentation.operational-truth:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        repository = context.get("repository")
        if not isinstance(repository, str) or not repository.strip():
            return _repository_question(
                "documentation-operational-truth-repository-path",
                "Bez repozytorium audyt dokumentacji byłby zgadywaniem.",
            )
        requirements = [str(item) for item in (context.get("requirements") or [])]
        if not requirements:
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="documentation-operational-truth-requirements",
                        text="Wskaż jawnie, które dokumenty operacyjne mają zostać zweryfikowane.",
                        required_context_path="requirements",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Audyt dokumentacji bez jawnych wymagań byłby wymyślony.",
                ),
            )
        try:
            audit = _build_documentation_audit(repository, requirements)
        except (OSError, RuntimeV2Error, subprocess.SubprocessError) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="documentation-operational-truth-unavailable",
                            reason=f"Nie można odczytać dokumentacji: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Read-only preflight dokumentacji nie przeszedł.",
                ),
            )
        if not audit["references"]:
            from app.runtime_v2.contracts import Question

            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id="documentation-operational-truth-no-reference",
                        text="Wymagania nie wskazują żadnego dokumentu .md do zweryfikowania.",
                        required_context_path="requirements",
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Żadne wymaganie nie wskazuje dokumentu do audytu.",
                ),
            )
        outputs: dict[str, JsonValue] = {"documentation_audit": audit}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "documentation.operational-truth.complete"
        )
        missing = cast(list[Any], audit["missing_references"])
        patch = MissionMemoryPatch(
            add_decisions=["Obecność dokumentacji potwierdzono wyłącznie realnym git ls-files."],
            merge_known_facts={"documentation.operational-truth.audit": cast(JsonValue, audit)},
            add_blockers=[
                Blocker(
                    id="documentation-operational-truth-missing-docs",
                    reason=f"Referencje bez śledzonego pliku: {sorted(str(item) for item in missing)}",
                    source_skill=contract.skill_id,
                )
            ]
            if missing
            else [],
        )
        return SkillResult(
            status=SkillStatus.PARTIAL if missing else SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="documentation.operational-truth.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command="git rev-parse --show-toplevel && git ls-files -- docs",
                    cwd=str(audit["top_level"]),
                    exit_code=0,
                )
            ],
            memory_patch=patch,
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason=(
                    "Audyt dokumentacji jest kompletny; brakujące referencje odnotowano jako blocker."
                    if missing
                    else "Audyt dokumentacji jest kompletny i mechanicznie odtwarzalny."
                ),
            ),
        )


# =========================================================================
# Bounded native analysis framework
# =========================================================================
#
# Thirteen of the remaining skills do the same *shape* of work: read real
# repository, runtime or mission state, derive a typed result deterministically,
# and let the engine independently replay that derivation. Rather than repeat
# executor/evidence/replay plumbing thirteen times, each skill contributes only
# a builder function; everything else is shared and therefore verified once.
#
# The contract a builder must honour:
#   * pure with respect to its inputs -- given the same projection it must
#     return the same dict, because the engine replays it and demands byte-exact
#     equality;
#   * grounded -- every value must come from a real file, a real Git result or
#     real MissionContext state, never from inference about what is probably
#     there;
#   * honest about absence -- a thing not found is reported missing, never
#     assumed present.


class GodLayerNativeExecutor:
    """Deterministic native backing for the four routed P0 control packages."""

    def __init__(self, spec: NativeControlSpec) -> None:
        self.spec = spec
        self.identity = f"osa-native:{spec.skill_id}:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        from app.runtime_v2.contracts import Question

        try:
            outputs = self.spec.builder(context)
        except GodLayerBackingError as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id=f"{self.spec.skill_id}-backing-missing",
                        text=str(exc),
                    )
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Native backing is incomplete; status remains UNKNOWN.",
                ),
            )
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == self.spec.check_id
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id=self.spec.check_id,
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command=f"runtimev2 native builder {self.spec.skill_id}",
                    cwd="runtime://god-layer",
                    exit_code=0,
                )
            ],
            memory_patch=MissionMemoryPatch(
                merge_known_facts={self.spec.fact_key: cast(JsonValue, outputs)}
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason=f"{self.spec.skill_id} produced mechanically replayable output.",
            ),
        )


@dataclass(frozen=True)
class BoundedAnalysisSpec:
    """Everything that differs between one bounded-analysis skill and another."""

    skill_id: str
    check_id: str
    output_key: str
    fact_key: str
    builder: Callable[[Mapping[str, Any]], dict[str, JsonValue]]
    command: str
    decision: str
    complete_reason: str
    required_paths: tuple[str, ...] = ()
    # Analyses whose builder surfaces findings that must block rather than pass.
    blocking_key: str | None = None
    blocker_id: str | None = None
    blocker_reason: str = ""

    def missing_required(self, projection: Mapping[str, Any]) -> list[str]:
        missing = []
        for path in self.required_paths:
            value = projection.get(path)
            if value is None or (isinstance(value, list | dict | str) and not value):
                missing.append(path)
        return missing


class BoundedAnalysisExecutor:
    """Shared executor for every bounded native analysis skill.

    CAN: run its spec's deterministic builder against real state and submit
    evidence the engine can independently replay.
    CANNOT: mutate anything, or reach PASS when the builder could not read the
    state it needs -- an unreadable source aborts rather than degrading into a
    thinner but still "successful" analysis.
    """

    def __init__(self, spec: BoundedAnalysisSpec) -> None:
        self.spec = spec
        self.identity = f"osa-native:{spec.skill_id}:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        from app.runtime_v2.contracts import Question

        spec = self.spec
        missing = spec.missing_required(context)
        if missing:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                questions_for_user=[
                    Question(
                        id=f"{spec.skill_id}-missing-{path}",
                        text=f"Brakuje wymaganego kontekstu '{path}' -- analiza byłaby zgadywaniem.",
                        required_context_path=path,
                    )
                    for path in missing
                ],
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason=f"Brak wymaganego kontekstu: {missing}.",
                ),
            )
        try:
            analysis = spec.builder(context)
        except (
            OSError,
            RuntimeV2Error,
            subprocess.SubprocessError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id=f"{spec.skill_id}-source-unavailable",
                            reason=f"Nie można odczytać realnego stanu: {exc}",
                            source_skill=contract.skill_id,
                        )
                    ]
                ),
                transition_intent=TransitionIntent(
                    kind=TransitionType.ABORT,
                    reason="Read-only preflight nie przeszedł; analiza bez źródła byłaby zmyślona.",
                ),
            )
        outputs: dict[str, JsonValue] = {spec.output_key: cast(JsonValue, analysis)}
        assertion = next(
            item.exact_assertion for item in contract.evidence_requirements if item.check_id == spec.check_id
        )
        blocking = []
        if spec.blocking_key:
            raw = analysis.get(spec.blocking_key)
            if isinstance(raw, list):
                blocking = [str(item) for item in raw]
        patch = MissionMemoryPatch(
            add_decisions=[spec.decision],
            merge_known_facts={spec.fact_key: cast(JsonValue, analysis)},
            add_blockers=[
                Blocker(
                    id=spec.blocker_id or f"{spec.skill_id}-blocking-findings",
                    reason=f"{spec.blocker_reason} {sorted(blocking)}".strip(),
                    source_skill=contract.skill_id,
                )
            ]
            if blocking
            else [],
        )
        return SkillResult(
            status=SkillStatus.PARTIAL if blocking else SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id=spec.check_id,
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    command=spec.command,
                    cwd=str(analysis.get("top_level") or context.get("repository") or "."),
                    exit_code=0,
                )
            ],
            memory_patch=patch,
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason=spec.complete_reason,
            ),
        )


def _bounded_analysis_specs() -> tuple[BoundedAnalysisSpec, ...]:
    """Materialise the declarative definitions into typed specs.

    check_id and fact_key are derived from skill_id rather than restated, so a
    definition cannot drift from the contract it is supposed to satisfy.
    """
    specs = []
    for definition in BOUNDED_ANALYSIS_DEFINITIONS:
        skill_id = str(definition["skill_id"])
        specs.append(
            BoundedAnalysisSpec(
                skill_id=skill_id,
                check_id=f"{skill_id}.complete",
                output_key=str(definition["output_key"]),
                fact_key=f"{skill_id}.analysis",
                builder=definition["builder"],
                command=str(definition["command"]),
                decision=str(definition["decision"]),
                complete_reason=str(definition["complete_reason"]),
                required_paths=tuple(definition.get("required_paths", ())),
                blocking_key=definition.get("blocking_key"),
                blocker_id=f"{skill_id}-blocking-findings",
                blocker_reason=str(definition.get("blocker_reason", "")),
            )
        )
    return tuple(specs)


BOUNDED_ANALYSIS_SPECS: tuple[BoundedAnalysisSpec, ...] = _bounded_analysis_specs()
BOUNDED_ANALYSIS_BY_CHECK: dict[str, BoundedAnalysisSpec] = {
    spec.check_id: spec for spec in BOUNDED_ANALYSIS_SPECS
}
BOUNDED_ANALYSIS_BY_SKILL: dict[str, BoundedAnalysisSpec] = {
    spec.skill_id: spec for spec in BOUNDED_ANALYSIS_SPECS
}


ALLOWED_STATE_TRANSITIONS: dict[MissionState, set[MissionState]] = {
    MissionState.PLANNED: {MissionState.PAUSED, MissionState.RESOLVING},
    MissionState.PAUSED: set(),
    MissionState.RESOLVING: {
        MissionState.READY,
        MissionState.WAITING_FOR_USER,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.READY: {
        MissionState.RUNNING_SKILL,
        MissionState.WAITING_FOR_APPROVAL,
        MissionState.BLOCKED,
        MissionState.COMPLETED,
    },
    MissionState.RUNNING_SKILL: {MissionState.VERIFYING, MissionState.FAILED},
    MissionState.VERIFYING: {
        MissionState.TRANSITIONING,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.TRANSITIONING: {
        MissionState.RUNNING_SKILL,
        MissionState.WAITING_FOR_USER,
        MissionState.WAITING_FOR_APPROVAL,
        MissionState.HOST_ACTION_REQUIRED,
        MissionState.ROLLING_BACK,
        MissionState.RESOLVING,
        MissionState.BLOCKED,
        MissionState.FAILED,
        MissionState.COMPLETED,
    },
    MissionState.ROLLING_BACK: {
        MissionState.TRANSITIONING,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.WAITING_FOR_USER: {MissionState.RESUMING},
    MissionState.WAITING_FOR_APPROVAL: {MissionState.RESUMING},
    MissionState.HOST_ACTION_REQUIRED: {MissionState.RESUMING},
    MissionState.RESUMING: {
        MissionState.PAUSED,
        MissionState.RESOLVING,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.BLOCKED: set(),
    MissionState.FAILED: set(),
    MissionState.COMPLETED: set(),
}

# These records are immutable operational audit facts.  They do not move the
# mission state machine, so a same-state edge is valid only for this closed set.
STATE_PRESERVING_AUDIT_EVENTS = {
    "CONSTITUTION_LOADED",
    "OPERATOR_INTENT_CLASSIFIED",
    "SESSION_MODE_CLASSIFIED",
    "ANTI_DRIFT_ENFORCED",
    # The policy engine's decision is recorded while the mission is already in
    # TRANSITIONING: it is an audit record of who decided what, not a move.
    "TRANSITION_DECIDED",
    "MISSION_RESUME_CLAIMED",
    "RESUME_LEASE_RENEWED",
    "RESUME_LEASE_EXPIRED",
    "RESUME_RECOVERY_CLAIMED",
    "RESUME_STALE_WORKER_REJECTED",
}


@dataclass(frozen=True)
class PreparedMissionResume:
    context: MissionContext
    contract: SkillContractV2 | None
    resolution_task: str | None
    input_evidence: VerifiedEvidence


class RuntimeV2:
    def __init__(
        self,
        registry: Registry | None = None,
        capability_path: Path = Path("registry/capabilities.v2.yaml"),
        resolver_profile_path: Path = Path("registry/resolver_profiles.v2.yaml"),
        skills_directory: Path = Path("skills"),
        constitution_path: Path = DEFAULT_CONSTITUTION_PATH,
        executors: ExecutorRegistry | None = None,
        rollback_executor: (
            Callable[[RollbackRequest, MissionContext], RollbackExecutionReceipt] | None | object
        ) = DEFAULT_ROLLBACK_EXECUTOR,
    ) -> None:
        # The Constitution is a boot invariant, not a routed skill. Loading and
        # validating it is deliberately the first operation performed by the
        # canonical runtime; any missing or modified policy fails closed before
        # registry compilation, resolver construction or executor registration.
        self.constitution: ConstitutionSnapshot = load_locked_constitution(constitution_path)
        self.registry = registry or compile_registry()
        self.capabilities = CapabilityIndex.load(capability_path, set(self.registry.skills))
        self.resolver_ontology = ResolverOntology.load(
            resolver_profile_path,
            set(self.registry.skills),
        )
        self.catalog = ContractCatalog(self.registry, self.capabilities, skills_directory)
        self.resolver = SkillResolver(self.catalog, self.resolver_ontology)
        self.graph_compiler = SkillGraphCompiler(self.catalog)
        self.memory = MemoryManager()
        self.evidence_verifier = EvidenceVerifier()
        self.executors = executors or ExecutorRegistry()
        if executors is None:
            self.executors.register("testing.strategy", TestingStrategyExecutor())
            self.executors.register("audit.anti-shortcut", AntiShortcutExecutor())
            self.executors.register("git.source-of-truth", GitSourceTruthExecutor())
            self.executors.register("backend.platform-engineering", BackendPlatformEngineeringExecutor())
            self.executors.register("product.execution-design", ProductExecutionDesignExecutor())
            self.executors.register("frontend.system-engineering", FrontendSystemEngineeringExecutor())
            self.executors.register("legacy.codebase-cartography", LegacyCodebaseCartographyExecutor())
            self.executors.register("professional.handover", ProfessionalHandoverExecutor())
            self.executors.register("tools.capability-broker", ToolsCapabilityBrokerExecutor())
            self.executors.register("ci.quality-gates", CiQualityGatesExecutor())
            self.executors.register(
                "documentation.operational-truth",
                DocumentationOperationalTruthExecutor(),
            )
            for control_spec in NATIVE_CONTROL_SPECS:
                self.executors.register(
                    control_spec.skill_id,
                    GodLayerNativeExecutor(control_spec),
                )
            for analysis_spec in BOUNDED_ANALYSIS_SPECS:
                self.executors.register(
                    analysis_spec.skill_id,
                    BoundedAnalysisExecutor(analysis_spec),
                )
        if rollback_executor is DEFAULT_ROLLBACK_EXECUTOR:
            from app.runtime_v2.rollback import TypedRollbackExecutor

            rollback_executor = TypedRollbackExecutor()
        self.rollback_executor = cast(
            Callable[[RollbackRequest, MissionContext], RollbackExecutionReceipt] | None,
            rollback_executor,
        )
        # Transition authority. Executors propose; this decides.
        self.policy = RuntimePolicyEngine()
        self.retry_limit = 1

    def resolve(
        self,
        task: str,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
    ) -> ResolveResult:
        return self.resolver.resolve(task, context, environment, requested_operation)

    def run(
        self,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
        max_steps: int = 20,
        *,
        initial_evidence: Iterable[VerifiedEvidence] | None = None,
        resolution_task: str | None = None,
        _initial_state: MissionState = MissionState.PLANNED,
    ) -> MissionRunResult:
        state = _initial_state
        events: list[ExecutionEvent] = []
        transitions: list[TransitionContract] = []
        evidence: list[VerifiedEvidence] = [item.model_copy(deep=True) for item in (initial_evidence or [])]
        completion_checks: dict[str, bool] = {}

        def move(new_state: MissionState, event_type: str, payload: dict[str, Any]) -> None:
            nonlocal state
            state_preserving_audit = new_state == state and event_type in STATE_PRESERVING_AUDIT_EVENTS
            if new_state not in ALLOWED_STATE_TRANSITIONS[state] and not state_preserving_audit:
                raise StateTransitionError(f"Niedozwolony stan: {state.value} -> {new_state.value}")
            state = new_state
            previous_hash = events[-1].event_hash if events else ZERO_HASH
            created_at = datetime.now(UTC)
            event_payload = {
                "mission_id": context.mission_id,
                "execution_id": context.execution_id,
                "sequence": len(events) + 1,
                "event_type": event_type,
                "state": state.value,
                "payload": payload,
                "previous_hash": previous_hash,
                "created_at": created_at.isoformat(),
            }
            events.append(
                ExecutionEvent(
                    mission_id=context.mission_id,
                    execution_id=context.execution_id,
                    sequence=len(events) + 1,
                    event_type=event_type,
                    state=state,
                    payload=payload,
                    previous_hash=previous_hash,
                    event_hash=_sha(event_payload),
                    created_at=created_at,
                )
            )

        routing_task = resolution_task or context.original_intent
        context.operator_message = routing_task
        constitution_fact = self.constitution.as_fact()
        existing_constitution = context.known_facts.get("policy.constitution")
        if existing_constitution is not None and existing_constitution != constitution_fact:
            raise StateTransitionError("Persisted Constitution fact conflicts with the boot policy")
        context.known_facts["policy.constitution"] = cast(JsonValue, constitution_fact)
        move(
            state,
            "CONSTITUTION_LOADED",
            {
                "sha256": self.constitution.sha256,
                "version": self.constitution.version,
                "runtime_authority": self.constitution.runtime_authority,
            },
        )
        if is_stop_command(routing_task):
            intent_result = build_operator_intent(
                {
                    "operator_message": routing_task,
                    "active_mission": context.active_mission,
                }
            )
            context.primary_mode = SessionMode.EMERGENCY
            context.support_state = {
                "mission_active": bool(context.active_mission),
                "support_modes": [SessionMode.MISSION.value] if context.active_mission else [],
            }
            context.known_facts["core.operator-intent.result"] = intent_result
            resolution = ResolveResult(
                ranked_candidates=[],
                selected_starting_skills=[],
                capability_paths=[],
                dependencies=[],
                conflicts=[],
                precedence=[],
                effective_permission=Permission.GREEN,
                routing_action=RoutingAction.ABSTAIN,
                abstain=True,
                reason="STOP_PREEMPTED: routing and queued execution were cancelled.",
                routing_evidence=["constitution:STOP"],
            )
            transition = TransitionContract(
                kind=TransitionType.PAUSE,
                reason="Explicit Operator STOP preempted every workflow and queued action.",
                source_skill=None,
                permission_impact=Permission.GREEN,
            )
            transitions.append(transition)
            move(
                MissionState.PAUSED,
                "STOP_PREEMPTED",
                {
                    "transition_id": transition.transition_id,
                    "routing": "cancelled",
                    "queued_execution": "blocked",
                    "executed_skills": 0,
                    "message_classification": MessageClassification.STOP_COMMAND.value,
                },
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks={
                    "god_layer:constitution_loaded_before_routing": True,
                    "god_layer:stop_preempted": True,
                },
            )
        control = self._apply_god_layer_control(context, routing_task)
        move(
            state,
            "OPERATOR_INTENT_CLASSIFIED",
            {
                "message_classification": control["intent"]["message_classification"],
            },
        )
        move(
            state,
            "SESSION_MODE_CLASSIFIED",
            {
                "primary_mode": context.primary_mode.value,
                "support_state": context.support_state,
            },
        )
        move(
            state,
            "ANTI_DRIFT_ENFORCED",
            {
                "active_mission": context.active_mission,
                "mission_mutation_allowed": control["anti_drift"]["mission_mutation_allowed"],
                "execution_allowed": control["anti_drift"]["execution_allowed"],
            },
        )
        classification_value = control["intent"]["message_classification"]
        if not isinstance(classification_value, str):
            raise StateTransitionError("OPERATOR_INTENT_UNKNOWN: classification is invalid")
        classification = MessageClassification(classification_value)
        if classification in {MessageClassification.SIDE_IDEA, MessageClassification.GARAGE_ITEM}:
            resolution = ResolveResult(
                ranked_candidates=[],
                selected_starting_skills=[],
                capability_paths=[],
                dependencies=[],
                conflicts=[],
                precedence=[],
                effective_permission=Permission.GREEN,
                routing_action=RoutingAction.ABSTAIN,
                abstain=True,
                reason="ANTI_DRIFT_GARAGED: side input did not replace the active mission.",
                routing_evidence=[f"anti-drift:{classification.value}"],
            )
            transition = TransitionContract(
                kind=TransitionType.PAUSE,
                reason="Side input was recorded in Garage without starting execution.",
                source_skill=None,
                permission_impact=Permission.GREEN,
            )
            transitions.append(transition)
            move(
                MissionState.PAUSED,
                "ANTI_DRIFT_GARAGED",
                {
                    "transition_id": transition.transition_id,
                    "classification": classification.value,
                    "active_mission_changed": False,
                    "garage_item_created": True,
                    "executed_skills": 0,
                },
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks={
                    "god_layer:constitution_loaded_before_routing": True,
                    "god_layer:anti_drift_verified": True,
                },
            )
        move(MissionState.RESOLVING, "MISSION_RESOLVING", {"intent": routing_task})
        resolution = self.resolve(
            routing_task,
            context,
            environment,
            requested_operation,
        )
        context.next_candidates = [item.skill_id for item in resolution.ranked_candidates[:5]]
        if resolution.abstain:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="resolver-abstain",
                text="Nie potrafię wiarygodnie wybrać skilla. Jaki rezultat i obszar ma być wykonany?",
                required_context_path="original_intent",
            )
            context.open_questions.append(question)
            transition = TransitionContract(
                kind=TransitionType.ASK_USER,
                reason=resolution.reason,
                source_skill=None,
                permission_impact=Permission.GREEN,
            )
            transitions.append(transition)
            move(
                MissionState.WAITING_FOR_USER,
                "ROUTER_ABSTAINED",
                {"transition_id": transition.transition_id, "reason": resolution.reason},
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        try:
            graph = self.graph_compiler.compile(resolution.selected_starting_skills, context)
        except GraphCompileError as exc:
            context.blockers.append(Blocker(id=f"graph-{exc.code.lower()}", reason=exc.details))
            move(MissionState.BLOCKED, "GRAPH_REJECTED", {"code": exc.code, "details": exc.details})
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        if graph.unresolved_prerequisites:
            from app.runtime_v2.contracts import Question

            for index, item in enumerate(graph.unresolved_prerequisites, 1):
                context.open_questions.append(
                    Question(id=f"prerequisite-{index}", text=f"Uzupełnij prerequisite: {item}")
                )
            transition = TransitionContract(
                kind=TransitionType.ASK_USER,
                reason="Graph ma nierozwiązane prerequisites.",
                source_skill=None,
            )
            transitions.append(transition)
            move(
                MissionState.WAITING_FOR_USER,
                "PREREQUISITES_UNRESOLVED",
                {"count": len(graph.unresolved_prerequisites)},
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=graph,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        move(
            MissionState.READY,
            "GRAPH_READY",
            {"nodes": graph.topological_order, "edges": [list(edge) for edge in graph.edges]},
        )
        retries: dict[str, int] = {}
        for _ in range(max_steps):
            ready = [
                skill_id
                for skill_id in graph.topological_order
                if skill_id not in context.completed_skills
                and skill_id not in context.failed_skills
                and set(graph.nodes[skill_id].dependencies) <= set(context.completed_skills)
            ]
            if not ready:
                completion_checks = self._completion_checks(graph, evidence, context)
                target = (
                    MissionState.COMPLETED
                    if completion_checks
                    and all(completion_checks.values())
                    and not context.blockers
                    and self._global_truth_gate(graph, evidence, context)
                    else MissionState.BLOCKED
                )
                move(target, "MISSION_COMPLETION_CHECKED", completion_checks)
                break
            skill_id = ready[0]
            contract = self.catalog[skill_id]
            if contract.permission in {Permission.YELLOW, Permission.RED} and not self._has_approval(
                context.approvals, skill_id, contract.permission
            ):
                transition = TransitionContract(
                    kind=TransitionType.REQUIRE_APPROVAL,
                    reason=f"{skill_id} wymaga permission {contract.permission.value}.",
                    source_skill=context.previous_skill,
                    candidate_destinations=[skill_id],
                    selected_destination=skill_id,
                    permission_impact=contract.permission,
                )
                transitions.append(transition)
                move(
                    MissionState.WAITING_FOR_APPROVAL,
                    "PERMISSION_GATE",
                    {"skill_id": skill_id, "permission": contract.permission.value},
                )
                break
            executor = self.executors.get(skill_id)
            if executor is None or contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR:
                context.blockers.append(
                    Blocker(
                        id=f"executor-{skill_id}",
                        reason=f"Brak zweryfikowanego executora v2 dla {skill_id}.",
                        source_skill=skill_id,
                    )
                )
                move(MissionState.BLOCKED, "EXECUTOR_MISSING", {"skill_id": skill_id})
                break
            context.previous_skill = context.current_skill
            context.current_skill = skill_id
            move(MissionState.RUNNING_SKILL, "SKILL_STARTED", {"skill_id": skill_id})
            projection = self._project_context(context, contract)
            try:
                result = executor.execute(projection, contract)
            except Exception as exc:  # executor boundary is intentionally fail-closed
                context.failed_skills.append(skill_id)
                move(
                    MissionState.FAILED,
                    "EXECUTOR_EXCEPTION",
                    {"skill_id": skill_id, "error_type": type(exc).__name__},
                )
                break
            move(
                MissionState.VERIFYING,
                "SKILL_RESULT_RECEIVED",
                {"skill_id": skill_id, "status": result.status.value},
            )
            verified_for_skill: list[VerifiedEvidence] = []
            promoted_for_skill: list[VerifiedEvidence] = []
            try:
                for submission in result.evidence:
                    verified_for_skill.append(
                        self.evidence_verifier.verify(
                            submission,
                            result.outputs,
                            context,
                            contract,
                            executor.identity,
                        )
                    )
                if result.status == SkillStatus.PASS:
                    required = {
                        item.check_id for item in contract.evidence_requirements if item.required_for_pass
                    }
                    produced = {item.check_id for item in verified_for_skill}
                    if required - produced:
                        raise EvidenceError(f"Brak evidence gates: {sorted(required - produced)}")
                if result.evidence_promotions and result.status != SkillStatus.PASS:
                    raise EvidenceError("Tylko PASS może żądać independent evidence promotion")
                promotion_ids = [item.source_evidence_id for item in result.evidence_promotions]
                if len(promotion_ids) != len(set(promotion_ids)):
                    raise EvidenceError("Zduplikowane evidence promotion request")
                for promotion in result.evidence_promotions:
                    source = next(
                        (item for item in evidence if item.evidence_id == promotion.source_evidence_id),
                        None,
                    )
                    if source is None:
                        raise EvidenceError(f"Nieznane source_evidence_id: {promotion.source_evidence_id}")
                    if source.skill_id not in contract.dependencies:
                        raise EvidenceError(
                            f"{contract.skill_id} nie może promować evidence {source.skill_id}"
                        )
                    promoted_for_skill.append(
                        self.evidence_verifier.promote_independent(
                            source,
                            verifier_identity=executor.identity,
                            verification_method=promotion.verification_method,
                        )
                    )
                context = self.memory.apply(context, result.memory_patch, contract)
            except (EvidenceError, MemoryPatchError) as exc:
                context.failed_skills.append(skill_id)
                move(
                    MissionState.FAILED,
                    "RESULT_REJECTED",
                    {"skill_id": skill_id, "reason": str(exc)},
                )
                break
            evidence.extend([*verified_for_skill, *promoted_for_skill])
            context.evidence_refs.extend(
                item.evidence_id
                for item in [*verified_for_skill, *promoted_for_skill]
                if item.evidence_id not in context.evidence_refs
            )
            context.token_usage = self._add_usage(context.token_usage, result.token_usage)
            if context.token_usage.total_tokens > context.budget.maximum_tokens:
                context.blockers.append(
                    Blocker(id="token-budget", reason="Przekroczono budżet tokenów", source_skill=skill_id)
                )
                move(MissionState.BLOCKED, "BUDGET_EXCEEDED", {"skill_id": skill_id})
                break
            move(
                MissionState.TRANSITIONING,
                "RESULT_VERIFIED",
                {
                    "skill_id": skill_id,
                    "evidence": [item.evidence_id for item in [*verified_for_skill, *promoted_for_skill]],
                },
            )
            if result.status == SkillStatus.PASS:
                if skill_id not in context.completed_skills:
                    context.completed_skills.append(skill_id)
            elif result.status == SkillStatus.BLOCKED:
                context.open_questions.extend(
                    item
                    for item in result.questions_for_user
                    if item.id not in {question.id for question in context.open_questions}
                )
            else:
                if skill_id not in context.failed_skills:
                    context.failed_skills.append(skill_id)

            proposal = result.transition_intent
            # The executor's proposal is a declaration bound by its own
            # contract. Declaring a transition the contract never granted is a
            # protocol breach and fails the mission -- but even a valid
            # proposal is not what decides the transition.
            if proposal.kind not in contract.allowed_transitions:
                move(
                    MissionState.FAILED,
                    "TRANSITION_REJECTED",
                    {"skill_id": skill_id, "transition": proposal.kind.value},
                )
                break
            next_ready = [
                candidate
                for candidate in graph.topological_order
                if candidate not in context.completed_skills
                and candidate not in context.failed_skills
                and set(graph.nodes[candidate].dependencies) <= set(context.completed_skills)
            ]
            completion_checks = self._completion_checks(graph, evidence, context)
            decision = self.policy.decide(
                PolicyInput.build(
                    skill_id=skill_id,
                    status=result.status,
                    allowed_transitions=contract.allowed_transitions,
                    has_pending_host_action=context.pending_host_action is not None,
                    has_rollback_request=result.rollback_request is not None,
                    raised_questions=[item.id for item in result.questions_for_user],
                    blockers=[item.id for item in context.blockers],
                    ready_destinations=next_ready,
                    remaining_skills=[
                        candidate
                        for candidate in graph.topological_order
                        if candidate not in context.completed_skills
                    ],
                    retries_used=retries.get(skill_id, 0),
                    retry_limit=self.retry_limit,
                    completion_checks=completion_checks,
                )
            )
            # Routing hints (preferred capability, candidate list) stay with
            # the proposal: they only narrow the already-ready set, and can
            # never select a skill the graph is not offering.
            intent = TransitionIntent(
                kind=decision.kind,
                reason=decision.reason,
                preferred_capability=proposal.preferred_capability,
                candidate_destinations=proposal.candidate_destinations,
            )
            selected_destination = self._select_destination(intent, next_ready)
            transition = TransitionContract(
                kind=intent.kind,
                reason=intent.reason,
                source_skill=skill_id,
                candidate_destinations=next_ready,
                selected_destination=selected_destination,
                required_evidence=[item.check_id for item in contract.evidence_requirements],
                permission_impact=(
                    graph.nodes[selected_destination].permission
                    if selected_destination is not None
                    else Permission.GREEN
                ),
            )
            transitions.append(transition)
            move(
                MissionState.TRANSITIONING,
                "TRANSITION_DECIDED",
                {
                    "skill_id": skill_id,
                    "transition_id": transition.transition_id,
                    "decided": decision.kind.value,
                    "proposed": proposal.kind.value,
                    "rule": decision.rule_id,
                    "authority": "RUNTIME_POLICY_ENGINE",
                },
            )
            if decision.holds_mission:
                move(
                    MissionState.BLOCKED,
                    "SKILL_BLOCKED",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if intent.kind == TransitionType.ASK_USER:
                move(
                    MissionState.WAITING_FOR_USER,
                    "WAITING_FOR_USER",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if intent.kind == TransitionType.HOST_ACTION_REQUIRED:
                if context.pending_host_action is None:
                    move(MissionState.BLOCKED, "HOST_ACTION_MISSING", {"skill_id": skill_id})
                    break
                move(
                    MissionState.HOST_ACTION_REQUIRED,
                    "HOST_ACTION_REQUIRED",
                    {
                        "skill_id": skill_id,
                        "transition_id": transition.transition_id,
                        "action_id": context.pending_host_action.action_id,
                    },
                )
                break
            if intent.kind == TransitionType.REQUIRE_APPROVAL:
                move(
                    MissionState.WAITING_FOR_APPROVAL,
                    "WAITING_FOR_APPROVAL",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if intent.kind == TransitionType.RETRY:
                retries[skill_id] = retries.get(skill_id, 0) + 1
                if retries[skill_id] > self.retry_limit:
                    move(MissionState.FAILED, "RETRY_EXHAUSTED", {"skill_id": skill_id})
                    break
                context.failed_skills = [item for item in context.failed_skills if item != skill_id]
                context.completed_skills = [item for item in context.completed_skills if item != skill_id]
                continue
            if intent.kind == TransitionType.REPLAN:
                move(MissionState.RESOLVING, "REPLAN_REQUESTED", {"skill_id": skill_id})
                move(MissionState.BLOCKED, "REPLAN_REQUIRES_NEW_INPUT", {"skill_id": skill_id})
                break
            if intent.kind == TransitionType.ROLLBACK:
                move(MissionState.ROLLING_BACK, "ROLLBACK_REQUESTED", {"skill_id": skill_id})
                if result.rollback_request is None or self.rollback_executor is None:
                    move(MissionState.BLOCKED, "ROLLBACK_UNSUPPORTED", {"skill_id": skill_id})
                    break
                try:
                    receipt = self.rollback_executor(
                        result.rollback_request,
                        context.model_copy(deep=True),
                    )
                except Exception as exc:  # typed adapter boundary is fail-closed
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_EXECUTOR_FAILED",
                        {"skill_id": skill_id, "error_type": type(exc).__name__},
                    )
                    break
                expected_request_fingerprint = _sha(result.rollback_request)
                if (
                    receipt.rollback_id != result.rollback_request.rollback_id
                    or receipt.idempotency_key != result.rollback_request.idempotency_key
                    or receipt.request_fingerprint != expected_request_fingerprint
                ):
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_RECEIPT_BINDING_INVALID",
                        {"skill_id": skill_id},
                    )
                    break
                if not receipt.execution_performed:
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_NOT_PERFORMED",
                        {"skill_id": skill_id, "reason": receipt.failure_reason},
                    )
                    break
                if not receipt.postcondition_verified:
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_POSTCONDITION_UNVERIFIED",
                        {"skill_id": skill_id, "reason": receipt.failure_reason},
                    )
                    break
                assert receipt.verifier_identity is not None
                assert receipt.verification_method is not None
                assert receipt.exact_assertion is not None
                assert receipt.artifact is not None
                assert receipt.artifact_sha256 is not None
                rollback_evidence = VerifiedEvidence(
                    execution_id=context.execution_id,
                    mission_id=context.mission_id,
                    skill_id=skill_id,
                    skill_version=contract.version,
                    contract_hash=contract.contract_hash,
                    commit_sha=context.commit_sha,
                    check_id=f"rollback.{result.rollback_request.rollback_type}.postcondition",
                    exact_assertion=receipt.exact_assertion,
                    artifact=receipt.artifact,
                    artifact_sha256=receipt.artifact_sha256,
                    command=receipt.command,
                    cwd=receipt.cwd,
                    exit_code=receipt.exit_code,
                    executor_identity=receipt.executor_identity,
                    verifier_identity=receipt.verifier_identity,
                    verification_method=receipt.verification_method,
                    authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                    verification_details={
                        "rollback_id": receipt.rollback_id,
                        "idempotency_key_sha256": _sha(receipt.idempotency_key),
                        "target_identity": receipt.target_identity,
                        "pre_state": cast(JsonValue, receipt.pre_state),
                        "operation": receipt.operation,
                        "post_state": cast(JsonValue, receipt.post_state),
                        "request_fingerprint": receipt.request_fingerprint,
                    },
                )
                evidence.append(rollback_evidence)
                context.evidence_refs.append(rollback_evidence.evidence_id)
                move(
                    MissionState.TRANSITIONING,
                    "ROLLBACK_COMPLETED_VERIFIED",
                    {"skill_id": skill_id, "evidence_id": rollback_evidence.evidence_id},
                )
                continue
            if intent.kind == TransitionType.DEBUG:
                if selected_destination is None:
                    move(MissionState.BLOCKED, "DEBUG_DESTINATION_MISSING", {"skill_id": skill_id})
                    break
                continue
            if intent.kind == TransitionType.ABORT:
                if skill_id not in context.failed_skills:
                    context.failed_skills.append(skill_id)
                move(MissionState.FAILED, "MISSION_ABORTED", {"skill_id": skill_id})
                break
            if intent.kind == TransitionType.COMPLETE:
                completion_checks = self._completion_checks(graph, evidence, context)
                if (
                    all(item in context.completed_skills for item in graph.nodes)
                    and all(completion_checks.values())
                    and not context.open_questions
                    and not context.blockers
                    and self._global_truth_gate(graph, evidence, context)
                ):
                    move(
                        MissionState.COMPLETED,
                        "MISSION_COMPLETED",
                        {key: value for key, value in completion_checks.items()},
                    )
                else:
                    move(
                        MissionState.BLOCKED,
                        "COMPLETION_REJECTED",
                        {key: value for key, value in completion_checks.items()},
                    )
                break
            if intent.kind == TransitionType.NEXT_SKILL:
                if selected_destination is None:
                    move(MissionState.BLOCKED, "NEXT_SKILL_MISSING", {"skill_id": skill_id})
                    break
                continue
        else:
            if state == MissionState.TRANSITIONING:
                move(MissionState.BLOCKED, "STEP_LIMIT", {"max_steps": max_steps})
        return MissionRunResult(
            state=state,
            context=context,
            resolution=resolution,
            graph=graph,
            transitions=transitions,
            evidence=evidence,
            events=events,
            completion_checks=completion_checks,
            truth_status=self._truth_status(state, graph, evidence, context, events),
        )

    def prepare_resume(
        self,
        snapshot: MissionRunResult,
        command: MissionResumeCommand,
        *,
        input_evidence: VerifiedEvidence | None = None,
    ) -> PreparedMissionResume:
        if command.expected_mission_version != snapshot.mission_version:
            raise StateTransitionError("Stale mission version")
        if command.expected_execution_id != snapshot.context.execution_id:
            raise StateTransitionError("Stale execution ID")
        if snapshot.state not in {
            MissionState.WAITING_FOR_USER,
            MissionState.WAITING_FOR_APPROVAL,
            MissionState.HOST_ACTION_REQUIRED,
        }:
            raise StateTransitionError(f"Mission state is not resumable: {snapshot.state.value}")
        self.verify_snapshot_integrity(snapshot)

        context = snapshot.context.model_copy(deep=True)
        contract: SkillContractV2 | None = None
        resolution_task: str | None = None
        if command.kind == ResumeInputKind.USER_RESPONSE:
            if snapshot.state != MissionState.WAITING_FOR_USER:
                raise StateTransitionError("USER_RESPONSE cannot resume approval wait")
            assert command.user_response is not None
            questions = {item.id: item for item in context.open_questions}
            supplied_ids = set(command.user_response.answers)
            if not supplied_ids or not supplied_ids <= set(questions):
                raise StateTransitionError("Response references unknown mission question")
            routing_fragments: list[str] = []
            for question_id, answer in command.user_response.answers.items():
                question = questions[question_id]
                path = question.required_context_path
                if path == "requirements":
                    values = answer if isinstance(answer, list) else [answer]
                    if not values or not all(isinstance(item, str) and item.strip() for item in values):
                        raise StateTransitionError("requirements response must be non-empty strings")
                    for value in cast(list[str], values):
                        if value not in context.requirements:
                            context.requirements.append(value)
                elif path == "constraints":
                    values = answer if isinstance(answer, list) else [answer]
                    if not values or not all(isinstance(item, str) and item.strip() for item in values):
                        raise StateTransitionError("constraints response must be non-empty strings")
                    for value in cast(list[str], values):
                        if value not in context.constraints:
                            context.constraints.append(value)
                elif path == "repository":
                    if not isinstance(answer, str) or not answer.strip():
                        raise StateTransitionError("repository response must be a non-empty path")
                    context.repository = answer
                elif path and path.startswith("known_facts."):
                    fact_key = path.removeprefix("known_facts.")
                    existing = context.known_facts.get(fact_key)
                    if existing is not None and existing != answer:
                        raise StateTransitionError(f"Response conflicts with known fact: {fact_key}")
                    context.known_facts[fact_key] = answer
                else:
                    context.known_facts[f"mission.user-response.{question_id}"] = answer
                routing_fragments.append(json.dumps(answer, ensure_ascii=False, sort_keys=True))
            context.open_questions = [item for item in context.open_questions if item.id not in supplied_ids]
            resolution_task = f"{context.original_intent}\nUser clarification: " + " | ".join(
                routing_fragments
            )
            if context.current_skill:
                contract = self.catalog[context.current_skill]
        elif command.kind == ResumeInputKind.APPROVAL:
            if snapshot.state != MissionState.WAITING_FOR_APPROVAL:
                raise StateTransitionError("APPROVAL cannot resume user wait")
            assert command.approval is not None
            waiting_skill = self._waiting_approval_skill(snapshot)
            contract = self.catalog[waiting_skill]
            approval = command.approval
            if (
                approval.skill_id != waiting_skill
                or approval.permission != contract.permission
                or not approval.verified_by_engine
                or not approval.actor_id
            ):
                raise StateTransitionError("Approval is not bound to the waiting skill")
            if approval.approval_id in {item.approval_id for item in context.approvals}:
                raise StateTransitionError("Approval replay detected")
            context.approvals.append(approval)
        else:
            if snapshot.state != MissionState.HOST_ACTION_REQUIRED:
                raise StateTransitionError("HOST_ACTION_RESULT cannot resume this wait")
            assert command.host_action_result is not None
            pending = context.pending_host_action
            if pending is None:
                raise StateTransitionError("No pending host action to resume")
            result = command.host_action_result
            if result.action_id != pending.action_id:
                raise StateTransitionError("Unknown host action_id")
            if result.mission_id != context.mission_id:
                raise StateTransitionError("Host action result is bound to another mission")
            if result.attempt != pending.attempt:
                raise StateTransitionError("Stale host action attempt")
            if pending.action_id in context.host_action_ledger:
                raise StateTransitionError("Host action already resolved (replay)")
            if (
                pending.expected_source_commit is not None
                and result.source_commit_before is not None
                and result.source_commit_before != pending.expected_source_commit
            ):
                raise StateTransitionError("Host action result source commit drift")
            if pending.allowed_scope:
                out_of_scope = [
                    path
                    for path in result.changed_files
                    if not any(
                        path == scope or path.startswith(scope.rstrip("/") + "/")
                        for scope in pending.allowed_scope
                    )
                ]
                if out_of_scope:
                    raise StateTransitionError(f"Host action result violates allowed_scope: {out_of_scope}")
            context.host_action_ledger[pending.action_id] = result
            context.pending_host_action = None
            contract = self.catalog[pending.skill_id]
            resolution_task = (
                f"{context.original_intent}\nHost action result received for {pending.action_id}"
            )

        expected_evidence = self.evidence_verifier.record_resume_input(context, command, contract)
        if input_evidence is not None:
            comparable_fields = (
                "execution_id",
                "mission_id",
                "skill_id",
                "skill_version",
                "contract_hash",
                "commit_sha",
                "check_id",
                "exact_assertion",
                "artifact",
                "artifact_sha256",
                "command",
                "cwd",
                "exit_code",
                "executor_identity",
                "verifier_identity",
                "verification_method",
                "authority",
                "source_evidence_id",
                "verification_details",
            )
            if any(
                getattr(input_evidence, field) != getattr(expected_evidence, field)
                for field in comparable_fields
            ):
                raise EvidenceError("Persisted resume input evidence does not match the command")
            resume_evidence = input_evidence.model_copy(deep=True)
        else:
            resume_evidence = expected_evidence
        if resume_evidence.evidence_id not in context.evidence_refs:
            context.evidence_refs.append(resume_evidence.evidence_id)

        return PreparedMissionResume(
            context=context,
            contract=contract,
            resolution_task=resolution_task,
            input_evidence=resume_evidence,
        )

    def resume(
        self,
        snapshot: MissionRunResult,
        command: MissionResumeCommand,
        environment: str = "development",
        requested_operation: str | None = None,
        max_steps: int = 20,
        *,
        prepared: PreparedMissionResume | None = None,
        claimed_events: Iterable[ExecutionEvent] | None = None,
    ) -> MissionRunResult:
        prepared_resume = prepared or self.prepare_resume(snapshot, command)
        if (
            prepared_resume.context.mission_id != snapshot.context.mission_id
            or prepared_resume.context.execution_id != snapshot.context.execution_id
        ):
            raise StateTransitionError("Prepared resume identity does not match mission snapshot")

        chained_events = [item.model_copy(deep=True) for item in snapshot.events]
        durable_claim_events = [item.model_copy(deep=True) for item in (claimed_events or [])]
        if durable_claim_events:
            chained_events.extend(durable_claim_events)
            claimed_snapshot = snapshot.model_copy(
                update={
                    "mission_version": snapshot.mission_version + 1,
                    "state": chained_events[-1].state,
                    "events": chained_events,
                }
            )
            self.verify_snapshot_integrity(claimed_snapshot)
        self._append_chained_event(
            chained_events,
            prepared_resume.context,
            MissionState.RESUMING,
            "MISSION_RESUME_CLAIMED",
            {
                "kind": command.kind.value,
                "idempotency_key_sha256": _sha(command.idempotency_key),
                "input_evidence_id": prepared_resume.input_evidence.evidence_id,
                "previous_mission_version": snapshot.mission_version,
            },
        )
        initial_evidence = [item.model_copy(deep=True) for item in snapshot.evidence]
        if prepared_resume.input_evidence.evidence_id not in {item.evidence_id for item in initial_evidence}:
            initial_evidence.append(prepared_resume.input_evidence.model_copy(deep=True))
        resumed = self.run(
            prepared_resume.context,
            environment=environment,
            requested_operation=requested_operation,
            max_steps=max_steps,
            initial_evidence=initial_evidence,
            resolution_task=prepared_resume.resolution_task,
            _initial_state=MissionState.RESUMING,
        )
        for event_item in resumed.events:
            self._append_chained_event(
                chained_events,
                resumed.context,
                event_item.state,
                event_item.event_type,
                event_item.payload,
                created_at=event_item.created_at,
                event_id=event_item.event_id,
            )
        result = resumed.model_copy(
            update={
                "mission_version": snapshot.mission_version + 1,
                "events": chained_events,
                "transitions": [
                    *[item.model_copy(deep=True) for item in snapshot.transitions],
                    *resumed.transitions,
                ],
            }
        )
        self.verify_snapshot_integrity(result)
        return result

    @staticmethod
    def _waiting_approval_skill(snapshot: MissionRunResult) -> str:
        for transition in reversed(snapshot.transitions):
            if transition.kind == TransitionType.REQUIRE_APPROVAL and transition.selected_destination:
                return transition.selected_destination
        for event_item in reversed(snapshot.events):
            skill_id = event_item.payload.get("skill_id")
            if event_item.event_type in {"PERMISSION_GATE", "WAITING_FOR_APPROVAL"} and isinstance(
                skill_id, str
            ):
                return skill_id
        raise StateTransitionError("Waiting approval snapshot has no bound skill")

    @staticmethod
    def _append_chained_event(
        events: list[ExecutionEvent],
        context: MissionContext,
        new_state: MissionState,
        event_type: str,
        payload: dict[str, JsonValue],
        *,
        created_at: datetime | None = None,
        event_id: str | None = None,
    ) -> None:
        events.append(
            RuntimeV2.build_chained_event(
                events[-1] if events else None,
                context,
                new_state,
                event_type,
                payload,
                created_at=created_at,
                event_id=event_id,
            )
        )

    @staticmethod
    def build_chained_event(
        previous_event: ExecutionEvent | None,
        context: MissionContext,
        new_state: MissionState,
        event_type: str,
        payload: dict[str, JsonValue],
        *,
        created_at: datetime | None = None,
        event_id: str | None = None,
    ) -> ExecutionEvent:
        previous_state = previous_event.state if previous_event else MissionState.PLANNED
        state_preserving_audit = new_state == previous_state and event_type in STATE_PRESERVING_AUDIT_EVENTS
        if new_state not in ALLOWED_STATE_TRANSITIONS[previous_state] and not state_preserving_audit:
            raise StateTransitionError(
                f"Niedozwolony resumed state: {previous_state.value} -> {new_state.value}"
            )
        previous_hash = previous_event.event_hash if previous_event else ZERO_HASH
        created = created_at or datetime.now(UTC)
        sequence = previous_event.sequence + 1 if previous_event else 1
        event_payload = {
            "mission_id": context.mission_id,
            "execution_id": context.execution_id,
            "sequence": sequence,
            "event_type": event_type,
            "state": new_state.value,
            "payload": payload,
            "previous_hash": previous_hash,
            "created_at": created.isoformat(),
        }
        values: dict[str, Any] = {
            "mission_id": context.mission_id,
            "execution_id": context.execution_id,
            "sequence": sequence,
            "event_type": event_type,
            "state": new_state,
            "payload": payload,
            "previous_hash": previous_hash,
            "event_hash": _sha(event_payload),
            "created_at": created,
        }
        if event_id is not None:
            values["event_id"] = event_id
        return ExecutionEvent(**values)

    @staticmethod
    def verify_snapshot_integrity(snapshot: MissionRunResult) -> None:
        seen_events: set[str] = set()
        previous_hash = ZERO_HASH
        previous_state = MissionState.PLANNED
        for sequence, event_item in enumerate(snapshot.events, 1):
            if event_item.event_id in seen_events:
                raise StateTransitionError("Duplicate execution event ID")
            seen_events.add(event_item.event_id)
            if (
                event_item.sequence != sequence
                or event_item.mission_id != snapshot.context.mission_id
                or event_item.execution_id != snapshot.context.execution_id
                or event_item.previous_hash != previous_hash
            ):
                raise StateTransitionError("Execution event chain identity/sequence mismatch")
            state_preserving_audit = (
                event_item.state == previous_state and event_item.event_type in STATE_PRESERVING_AUDIT_EVENTS
            )
            if (
                event_item.state not in ALLOWED_STATE_TRANSITIONS[previous_state]
                and not state_preserving_audit
            ):
                raise StateTransitionError("Execution event chain has impossible state transition")
            payload = {
                "mission_id": event_item.mission_id,
                "execution_id": event_item.execution_id,
                "sequence": event_item.sequence,
                "event_type": event_item.event_type,
                "state": event_item.state.value,
                "payload": event_item.payload,
                "previous_hash": event_item.previous_hash,
                "created_at": event_item.created_at.isoformat(),
            }
            if event_item.event_hash != _sha(payload):
                raise StateTransitionError("Execution event hash mismatch")
            previous_hash = event_item.event_hash
            previous_state = event_item.state
        if snapshot.events and snapshot.events[-1].state != snapshot.state:
            raise StateTransitionError("Snapshot state does not match event chain tail")
        evidence_ids = [item.evidence_id for item in snapshot.evidence]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise EvidenceError("Snapshot has duplicate evidence IDs")
        known_evidence = set(evidence_ids)
        for evidence_item in snapshot.evidence:
            if (
                evidence_item.mission_id != snapshot.context.mission_id
                or evidence_item.execution_id != snapshot.context.execution_id
            ):
                raise EvidenceError("Evidence identity does not match snapshot")
            if evidence_item.source_evidence_id and evidence_item.source_evidence_id not in known_evidence:
                raise EvidenceError("Evidence source reference is missing")

    @staticmethod
    def _apply_god_layer_control(
        context: MissionContext,
        operator_message: str,
    ) -> dict[str, dict[str, JsonValue]]:
        projection = {
            "operator_message": operator_message,
            "original_intent": context.original_intent,
            "active_mission": context.active_mission,
        }
        intent = build_operator_intent(projection)
        mode = build_session_mode(projection)
        anti_drift = build_anti_drift(projection)
        context.primary_mode = SessionMode(str(mode["primary_mode"]))
        support_state = mode["support_state"]
        if not isinstance(support_state, dict):
            raise StateTransitionError("SESSION_MODE_UNKNOWN: support_state is invalid")
        context.support_state = cast(dict[str, JsonValue], support_state)
        projected_mission = anti_drift["active_mission_projection"]
        if anti_drift["mission_mutation_allowed"]:
            if not isinstance(projected_mission, str) or not projected_mission.strip():
                raise StateTransitionError("ANTI_DRIFT_UNKNOWN: projected mission is invalid")
            context.active_mission = projected_mission
            context.goal = projected_mission
        if anti_drift["garage_item_created"] and operator_message not in context.garage_items:
            context.garage_items.append(operator_message)
        context.known_facts["core.operator-intent.result"] = cast(JsonValue, intent)
        context.known_facts["core.session-mode.result"] = cast(JsonValue, mode)
        context.known_facts["core.anti-drift.result"] = cast(JsonValue, anti_drift)
        return {"intent": intent, "mode": mode, "anti_drift": anti_drift}

    def _global_truth_gate(
        self,
        graph: SkillGraph,
        evidence: list[VerifiedEvidence],
        context: MissionContext,
    ) -> bool:
        if context.known_facts.get("policy.constitution") != self.constitution.as_fact():
            return False
        if context.open_questions or context.blockers:
            return False
        for skill_id in graph.topological_order:
            if skill_id not in context.completed_skills:
                return False
            contract = self.catalog[skill_id]
            for requirement in contract.evidence_requirements:
                if not requirement.required_for_pass:
                    continue
                matching = [
                    item
                    for item in evidence
                    if item.skill_id == skill_id and item.check_id == requirement.check_id
                ]
                if not any(
                    item.exact_assertion == requirement.exact_assertion
                    and AUTHORITY_RANK[item.authority]
                    >= AUTHORITY_RANK[requirement.minimum_authority]
                    for item in matching
                ):
                    return False
        return True

    def _truth_status(
        self,
        state: MissionState,
        graph: SkillGraph,
        evidence: list[VerifiedEvidence],
        context: MissionContext,
        events: list[ExecutionEvent],
    ) -> TruthStatus:
        if state == MissionState.COMPLETED:
            return (
                TruthStatus.PASS
                if self._global_truth_gate(graph, evidence, context)
                else TruthStatus.UNKNOWN
            )
        rejection_reasons = [
            str(event.payload.get("reason", ""))
            for event in events
            if event.event_type == "RESULT_REJECTED"
        ]
        if any("Brak evidence gates" in reason for reason in rejection_reasons):
            return TruthStatus.UNKNOWN
        if state == MissionState.FAILED or rejection_reasons:
            return TruthStatus.FAIL
        return TruthStatus.UNKNOWN

    @staticmethod
    def _project_context(context: MissionContext, contract: SkillContractV2) -> dict[str, Any]:
        paths = {"mission_id", "execution_id", "goal", "original_intent", *contract.required_context}
        return {path: _context_value(context, path) for path in sorted(paths)}

    def _select_destination(self, intent: TransitionIntent, ready: list[str]) -> str | None:
        allowed = [item for item in intent.candidate_destinations if item in ready]
        if allowed:
            return allowed[0]
        if intent.preferred_capability:
            for skill_id in ready:
                if intent.preferred_capability in self.catalog[skill_id].capabilities:
                    return skill_id
        return ready[0] if ready else None

    @staticmethod
    def _has_approval(approvals: list[ApprovalGrant], skill_id: str, permission: Permission) -> bool:
        return any(
            item.skill_id == skill_id and item.permission == permission and item.verified_by_engine
            for item in approvals
        )

    @staticmethod
    def _add_usage(current: TokenUsage, delta: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=current.prompt_tokens + delta.prompt_tokens,
            completion_tokens=current.completion_tokens + delta.completion_tokens,
            total_tokens=current.total_tokens + delta.total_tokens,
        )

    def _completion_checks(
        self,
        graph: SkillGraph,
        evidence: list[VerifiedEvidence],
        context: MissionContext,
    ) -> dict[str, bool]:
        checks: dict[str, bool] = {}
        for skill_id in graph.topological_order:
            contract = self.catalog[skill_id]
            for criterion in contract.completion_criteria:
                matching = [
                    item
                    for item in evidence
                    if item.skill_id == skill_id and item.check_id == criterion.check_id
                ]
                checks[f"{skill_id}:{criterion.check_id}"] = any(
                    item.exact_assertion == criterion.exact_assertion
                    and AUTHORITY_RANK[item.authority] >= AUTHORITY_RANK[criterion.minimum_authority]
                    for item in matching
                )
        checks["mission:no_open_questions"] = not context.open_questions
        checks["mission:no_blockers"] = not context.blockers
        return checks


def build_runtime_v2() -> RuntimeV2:
    try:
        return RuntimeV2()
    except RegistryError as exc:
        raise RuntimeV2Error(f"Registry v1 blokuje Runtime v2: {exc}") from exc
