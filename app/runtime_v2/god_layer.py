from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from pydantic import JsonValue

from app.runtime_v2.contracts import MessageClassification, SessionMode

DEFAULT_CONSTITUTION_PATH = (
    Path(__file__).resolve().parents[2] / "god_layer" / "OPERATOR_CONSTITUTION.md"
)
LOCKED_CONSTITUTION_SHA256 = "d81274cb2cb3ae10861774c75606af943a45591cca6220523e01932b5c6fee5b"

_REQUIRED_CONSTITUTION_MARKERS = (
    "# OSA GOD LAYER — OPERATOR CONSTITUTION v1",
    "Status: LOCKED",
    "Runtime authority: RuntimeV2",
    "`STOP` has precedence over every workflow and queued action.",
    "If evidence is missing, the value is `UNKNOWN`.",
    "One runtime authority.",
    "No silent mission mutation.",
)


class ConstitutionLoadError(ValueError):
    """The locked control policy could not be proven before routing."""


@dataclass(frozen=True)
class ConstitutionSnapshot:
    path: str
    sha256: str
    version: str
    runtime_authority: str

    def as_fact(self) -> dict[str, str]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "version": self.version,
            "runtime_authority": self.runtime_authority,
            "status": "LOADED_AND_LOCKED",
        }


def _canonical_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def load_locked_constitution(path: Path = DEFAULT_CONSTITUTION_PATH) -> ConstitutionSnapshot:
    try:
        text = _canonical_text(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ConstitutionLoadError(f"CONSTITUTION_UNAVAILABLE: {path}: {exc}") from exc
    missing = [marker for marker in _REQUIRED_CONSTITUTION_MARKERS if marker not in text]
    if missing:
        raise ConstitutionLoadError(f"CONSTITUTION_INVALID: missing markers: {missing}")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if digest != LOCKED_CONSTITUTION_SHA256:
        raise ConstitutionLoadError(
            "CONSTITUTION_HASH_MISMATCH: "
            f"expected {LOCKED_CONSTITUTION_SHA256}, observed {digest}"
        )
    return ConstitutionSnapshot(
        path=str(path.resolve()),
        sha256=digest,
        version="1.0.0",
        runtime_authority="RuntimeV2",
    )


def is_stop_command(message: str) -> bool:
    """Recognise only an explicit standalone STOP control command."""

    return re.fullmatch(r"\s*STOP(?:\s*[.!?])?\s*", message, flags=re.IGNORECASE) is not None


class GodLayerBackingError(ValueError):
    """A native GOD LAYER builder lacks the state required for an honest result."""


_SIDE_IDEA_MARKERS = (
    "a swoja droga",
    "a swoją drogą",
    "by the way",
    "separate idea",
    "side idea",
    "poboczny pomysl",
    "poboczny pomysł",
    "zrobmy tez",
    "zróbmy też",
    "also let us",
)
_GARAGE_MARKERS = ("garage:", "garage item", "do garazu", "do garażu", "zapisz w garage")
_NEW_PRIORITY_MARKERS = (
    "new priority",
    "change priority",
    "now our priority",
    "nowy priorytet",
    "zmien priorytet",
    "zmień priorytet",
    "od teraz priorytet",
)
_CORRECTION_MARKERS = (
    "mission correction",
    "correct the mission",
    "change the mission scope",
    "replace the mission",
    "instead of the current mission",
    "korekta misji",
    "zmien zakres misji",
    "zmień zakres misji",
    "zastap obecna misje",
    "zastąp obecną misję",
)
_SESSION_CLOSE_MARKERS = (
    "close session",
    "session closeout",
    "end session",
    "zamknij sesje",
    "zamknij sesję",
    "zakoncz sesje",
    "zakończ sesję",
)


def _normalise_message(message: str) -> str:
    return " ".join(message.strip().casefold().split())


def _contains_any(message: str, markers: tuple[str, ...]) -> bool:
    return any(marker in message for marker in markers)


def _operator_message(projection: Mapping[str, Any]) -> str:
    message = projection.get("operator_message") or projection.get("original_intent")
    if not isinstance(message, str) or not message.strip():
        raise GodLayerBackingError("OPERATOR_MESSAGE_UNKNOWN: operator message is missing")
    return message


def classify_operator_message(
    message: str,
    active_mission: str | None,
) -> MessageClassification:
    normal = _normalise_message(message)
    if not normal:
        return MessageClassification.CONVERSATION
    if is_stop_command(message):
        return MessageClassification.STOP_COMMAND
    if _contains_any(normal, _SESSION_CLOSE_MARKERS):
        return MessageClassification.SESSION_CLOSE
    if _contains_any(normal, _GARAGE_MARKERS):
        return MessageClassification.GARAGE_ITEM
    if _contains_any(normal, _SIDE_IDEA_MARKERS):
        return MessageClassification.SIDE_IDEA
    if _contains_any(normal, _NEW_PRIORITY_MARKERS):
        return MessageClassification.NEW_PRIORITY
    if _contains_any(normal, _CORRECTION_MARKERS):
        return MessageClassification.MISSION_CORRECTION
    if active_mission:
        return MessageClassification.MISSION_INPUT
    return MessageClassification.CONVERSATION


def build_operator_intent(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    message = _operator_message(projection)
    active_mission = projection.get("active_mission")
    if active_mission is not None and not isinstance(active_mission, str):
        raise GodLayerBackingError("OPERATOR_INTENT_UNKNOWN: active_mission has invalid type")
    classification = classify_operator_message(message, active_mission)
    return {
        "interpreted_intent": {
            "operator_text": message.strip(),
            "normalised_text": _normalise_message(message),
            "active_mission_present": bool(active_mission),
        },
        "message_classification": classification.value,
    }


def classify_session_mode(message: str, active_mission: str | None) -> SessionMode:
    normal = _normalise_message(message)
    if is_stop_command(message):
        return SessionMode.EMERGENCY
    if any(marker in normal for marker in ("active outage", "emergency", "awaria krytyczna")):
        return SessionMode.EMERGENCY
    if any(marker in normal for marker in ("debug", "diagnose", "diagnosis", "napraw blad", "napraw błąd")):
        return SessionMode.DEBUG
    if any(marker in normal for marker in ("audit", "audyt", "read-only review")):
        return SessionMode.AUDIT
    if any(marker in normal for marker in ("implement", "build", "write the code", "zaimplementuj")):
        return SessionMode.BUILD
    if any(marker in normal for marker in ("architecture", "architektura", "architecture lock")):
        return SessionMode.ARCHITECTURE
    if any(marker in normal for marker in ("brainstorm", "ideation", "pomysl", "pomysł")):
        return SessionMode.IDEATION
    if any(marker in normal for marker in ("execute", "deploy", "uruchom", "wykonaj")):
        return SessionMode.EXECUTE
    if active_mission:
        return SessionMode.MISSION
    return SessionMode.CONVERSATION


def build_session_mode(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    message = _operator_message(projection)
    active_mission = projection.get("active_mission")
    if active_mission is not None and not isinstance(active_mission, str):
        raise GodLayerBackingError("SESSION_MODE_UNKNOWN: active_mission has invalid type")
    primary = classify_session_mode(message, active_mission)
    support_modes = [SessionMode.MISSION.value] if active_mission and primary != SessionMode.MISSION else []
    return {
        "primary_mode": primary.value,
        "support_state": cast(
            JsonValue,
            {
                "mission_active": bool(active_mission),
                "support_modes": support_modes,
            },
        ),
    }


def build_anti_drift(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    message = _operator_message(projection)
    active_mission = projection.get("active_mission")
    if not isinstance(active_mission, str) or not active_mission.strip():
        raise GodLayerBackingError("ANTI_DRIFT_UNKNOWN: active_mission is missing")
    classification = classify_operator_message(message, active_mission)
    mutation_allowed = classification in {
        MessageClassification.MISSION_CORRECTION,
        MessageClassification.NEW_PRIORITY,
    }
    projected_mission = message.strip() if mutation_allowed else active_mission
    return {
        "active_mission_projection": projected_mission,
        "message_classification": classification.value,
        "mission_mutation_allowed": mutation_allowed,
        "garage_item_created": classification
        in {MessageClassification.SIDE_IDEA, MessageClassification.GARAGE_ITEM},
        "execution_allowed": classification
        not in {
            MessageClassification.SIDE_IDEA,
            MessageClassification.GARAGE_ITEM,
            MessageClassification.STOP_COMMAND,
        },
    }


def build_session_closeout(projection: Mapping[str, Any]) -> dict[str, JsonValue]:
    known_facts = projection.get("known_facts")
    if not isinstance(known_facts, dict):
        raise GodLayerBackingError("SESSION_CLOSEOUT_UNKNOWN: known_facts are missing")
    handover = known_facts.get("professional.handover.report")
    if not isinstance(handover, dict):
        raise GodLayerBackingError("SESSION_CLOSEOUT_UNKNOWN: verified handover backing is missing")
    required_handover_fields = {
        "summary_of_completed_work",
        "decisions_log",
        "open_risks",
        "unresolved_questions",
        "evidence_index",
        "artifacts_index",
    }
    if not required_handover_fields <= set(handover):
        raise GodLayerBackingError("SESSION_CLOSEOUT_UNKNOWN: handover backing is incomplete")
    garage_items = projection.get("garage_items")
    if not isinstance(garage_items, list) or not all(isinstance(item, str) for item in garage_items):
        raise GodLayerBackingError("SESSION_CLOSEOUT_UNKNOWN: garage_items have invalid type")
    next_step = known_facts.get("next_concrete_step")
    if not isinstance(next_step, str) or not next_step.strip():
        next_step = "UNKNOWN"
    return {
        "session_summary": handover["summary_of_completed_work"],
        "decisions": handover["decisions_log"],
        "open_tasks": handover["unresolved_questions"],
        "garage_items": list(garage_items),
        "risks": handover["open_risks"],
        "context_handoff": handover,
        "next_concrete_step": next_step,
        "external_publishers": {
            "obsidian": {
                "status": "BLOCKED_UNTIL_VERIFIED_CONNECTOR",
                "execution_claimed": False,
            }
        },
    }


@dataclass(frozen=True)
class NativeControlSpec:
    skill_id: str
    check_id: str
    fact_key: str
    builder: Callable[[Mapping[str, Any]], dict[str, JsonValue]]


NATIVE_CONTROL_SPECS = (
    NativeControlSpec(
        skill_id="core.operator-intent",
        check_id="core.operator-intent.complete",
        fact_key="core.operator-intent.result",
        builder=build_operator_intent,
    ),
    NativeControlSpec(
        skill_id="core.session-mode",
        check_id="core.session-mode.complete",
        fact_key="core.session-mode.result",
        builder=build_session_mode,
    ),
    NativeControlSpec(
        skill_id="core.anti-drift",
        check_id="core.anti-drift.complete",
        fact_key="core.anti-drift.result",
        builder=build_anti_drift,
    ),
    NativeControlSpec(
        skill_id="session.closeout",
        check_id="session.closeout.complete",
        fact_key="session.closeout.result",
        builder=build_session_closeout,
    ),
)
NATIVE_CONTROL_BY_CHECK = {spec.check_id: spec for spec in NATIVE_CONTROL_SPECS}
