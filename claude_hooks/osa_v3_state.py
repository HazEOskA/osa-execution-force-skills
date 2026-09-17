"""Session-local OSA-EXECUTE V3 authority state.

This is a separate, fail-closed authority cache layered in front of the
existing RuntimeV2 host-action gate. RuntimeV2 remains the executor and
evidence verifier; V3 decides whether a repository mutation is even eligible
to reach that executor.

The state is intentionally kept separate from ``osa_gate_state.py`` so the
legacy RuntimeV2 gate can remain byte-for-byte compatible while V3 becomes the
canonical authority for project-scoped Claude Code enforcement.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_TTL_SECONDS = 3600
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_CARD_RE = re.compile(r"^[A-N][0-9]{2}$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def _state_root() -> Path:
    override = os.environ.get("OSA_ENFORCEMENT_STATE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".claude" / "osa-enforcement" / "state"


def _safe_session_id(session_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", session_id) or "unknown-session"


def _state_path(session_id: str) -> Path:
    return _state_root() / f"{_safe_session_id(session_id)}.v3.json"


def _ttl_seconds() -> int:
    raw = os.environ.get("OSA_V3_AUTHORITY_TTL")
    if not raw:
        return DEFAULT_TTL_SECONDS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_TTL_SECONDS
    return value if value > 0 else DEFAULT_TTL_SECONDS


def default_state(session_id: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "authorization": None,
        "updated_at": None,
    }


def load_state(session_id: str) -> dict[str, Any]:
    path = _state_path(session_id)
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return default_state(session_id)
    if not isinstance(data, dict):
        return default_state(session_id)
    if data.get("schema_version") != SCHEMA_VERSION:
        return default_state(session_id)
    if data.get("session_id") != session_id:
        return default_state(session_id)
    authorization = data.get("authorization")
    if authorization is not None and not isinstance(authorization, dict):
        return default_state(session_id)
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "authorization": authorization,
        "updated_at": data.get("updated_at"),
    }


def save_state(state: dict[str, Any]) -> None:
    session_id = str(state["session_id"])
    path = _state_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(state)
    payload["schema_version"] = SCHEMA_VERSION
    payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".osa-v3-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def clear_state(session_id: str) -> None:
    try:
        _state_path(session_id).unlink()
    except OSError:
        pass


def apply_authorization(payload: dict[str, Any], session_id: str) -> dict[str, Any] | None:
    """Validate an actual osagm_authorize response and persist only its claims."""
    if payload.get("authority") != "OSA-EXECUTE-V3":
        return None
    if payload.get("status") != "AUTHORIZED":
        return None

    authorization_id = payload.get("authorization_id")
    source_commit_sha = str(payload.get("source_commit_sha") or "").strip()
    repository = str(payload.get("repository") or "").strip()
    card_id = str(payload.get("card_id") or "").strip()
    task_digest = str(payload.get("task_digest") or "").strip()
    runtime_payload_digest = str(payload.get("runtime_payload_digest") or "").strip()
    allowed_scope = payload.get("allowed_scope") or []

    if not isinstance(authorization_id, str) or not authorization_id.strip():
        return None
    if not _SHA_RE.fullmatch(source_commit_sha):
        return None
    if not repository or not _CARD_RE.fullmatch(card_id):
        return None
    if not _DIGEST_RE.fullmatch(task_digest):
        return None
    if not _DIGEST_RE.fullmatch(runtime_payload_digest):
        return None
    if not isinstance(allowed_scope, list) or not all(isinstance(item, str) for item in allowed_scope):
        return None

    now = int(time.time())
    authorization = {
        "authority": "OSA-EXECUTE-V3",
        "status": "AUTHORIZED",
        "authorization_id": authorization_id.strip(),
        "source_commit_sha": source_commit_sha,
        "repository": repository,
        "allowed_scope": list(allowed_scope),
        "target_source_commit_before": payload.get("target_source_commit_before"),
        "card_id": card_id,
        "risk": payload.get("risk"),
        "task_digest": task_digest,
        "runtime_payload_digest": runtime_payload_digest,
        "authorized_at": now,
        "expires_at": now + _ttl_seconds(),
        "consumed": False,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "authorization": authorization,
        "updated_at": None,
    }


def live_authorization(state: dict[str, Any]) -> dict[str, Any] | None:
    authorization = state.get("authorization")
    if not isinstance(authorization, dict):
        return None
    if authorization.get("authority") != "OSA-EXECUTE-V3":
        return None
    if authorization.get("status") != "AUTHORIZED":
        return None
    if authorization.get("consumed"):
        return None
    source_commit_sha = str(authorization.get("source_commit_sha") or "").strip()
    card_id = str(authorization.get("card_id") or "").strip()
    task_digest = str(authorization.get("task_digest") or "").strip()
    runtime_payload_digest = str(authorization.get("runtime_payload_digest") or "").strip()
    if not _SHA_RE.fullmatch(source_commit_sha):
        return None
    if not _CARD_RE.fullmatch(card_id):
        return None
    if not _DIGEST_RE.fullmatch(task_digest) or not _DIGEST_RE.fullmatch(runtime_payload_digest):
        return None
    expires_at = authorization.get("expires_at")
    if not isinstance(expires_at, int) or int(time.time()) >= expires_at:
        return None
    if not authorization.get("repository") or not authorization.get("authorization_id"):
        return None
    return authorization


def runtime_payload_matches(state: dict[str, Any], tool_input: dict[str, Any]) -> bool:
    authorization = live_authorization(state)
    if authorization is None:
        return False
    candidate = tool_input.get("value")
    if not isinstance(candidate, dict):
        candidate = tool_input
    try:
        canonical = json.dumps(
            candidate,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return False
    digest = hashlib.sha256(canonical).hexdigest()
    return digest == authorization.get("runtime_payload_digest")


def consume(state: dict[str, Any]) -> dict[str, Any]:
    updated = dict(state)
    authorization = updated.get("authorization")
    if isinstance(authorization, dict):
        spent = dict(authorization)
        spent["consumed"] = True
        spent["consumed_at"] = int(time.time())
        updated["authorization"] = spent
    return updated


def _normalize_repository(value: str | None) -> str:
    raw = str(value or "").strip().replace("\\", "/").rstrip("/")
    for prefix in ("git@github.com:", "https://github.com/", "http://github.com/"):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    if raw.endswith(".git"):
        raw = raw[:-4]
    return raw.lower()


def _repository_matches(left: str | None, right: str | None) -> bool:
    a = _normalize_repository(left)
    b = _normalize_repository(right)
    return bool(a and b and a == b)


def _scope_contains(authority_scope: list[str], runtime_scope: list[str]) -> bool:
    if not authority_scope:
        return True
    if not runtime_scope:
        return False

    normalized_authority = [item.strip().lstrip("/").rstrip("/") for item in authority_scope if item.strip()]
    for runtime_item in runtime_scope:
        candidate = runtime_item.strip().lstrip("/").rstrip("/")
        if not candidate:
            return False
        if not any(
            candidate == allowed or candidate.startswith(allowed + "/")
            for allowed in normalized_authority
        ):
            return False
    return True


def authorize_open_runtime_action(
    v3_state: dict[str, Any],
    runtime_state: dict[str, Any],
) -> tuple[bool, str | None]:
    authorization = live_authorization(v3_state)
    if authorization is None:
        return False, (
            "OSA GODMODE V3 authority: no live osagm_authorize decision for this session. "
            "Call mcp__osa__osagm_authorize before opening a RuntimeV2 host action."
        )

    if runtime_state.get("mission_state") != "HOST_ACTION_REQUIRED" or not runtime_state.get("action_id"):
        return False, (
            "OSA GODMODE V3 authority: V3 authorization exists, but RuntimeV2 has no "
            "HOST_ACTION_REQUIRED action bound to it. Run the RuntimeV2 mission after authorization."
        )

    if not _repository_matches(authorization.get("repository"), runtime_state.get("allowed_repository")):
        return False, (
            "OSA GODMODE V3 authority: RuntimeV2 host action repository does not match "
            "the repository authorized by V3."
        )

    authority_scope = list(authorization.get("allowed_scope") or [])
    runtime_scope = list(runtime_state.get("allowed_scope") or [])
    if not _scope_contains(authority_scope, runtime_scope):
        return False, (
            "OSA GODMODE V3 authority: RuntimeV2 host action scope is broader than "
            "the scope authorized by V3."
        )

    v3_source_before = authorization.get("target_source_commit_before")
    runtime_source_before = runtime_state.get("source_commit_before")
    if v3_source_before and runtime_source_before and v3_source_before != runtime_source_before:
        return False, (
            "OSA GODMODE V3 authority: target source commit does not match "
            "RuntimeV2 expected_source_commit."
        )

    return True, None


def authorize_finalization(
    v3_state: dict[str, Any],
    repository: str | None,
    source_commit_before: str | None = None,
) -> tuple[bool, str | None]:
    authorization = live_authorization(v3_state)
    if authorization is None:
        return False, "OSA GODMODE V3 authority: no live V3 authorization exists for finalization."
    if not _repository_matches(authorization.get("repository"), repository):
        return False, "OSA GODMODE V3 authority: finalization repository differs from the V3 authorization."
    expected = authorization.get("target_source_commit_before")
    if expected and source_commit_before and expected != source_commit_before:
        return False, "OSA GODMODE V3 authority: finalization provenance does not match the V3 authorization."
    return True, None
