"""Guards in app.main that only fire on tampering, races, or malformed input.

Three groups, all of them refusals:

* the append-only ledger listeners, which are the reason a persisted event or
  evidence row cannot be rewritten after the fact;
* request-model validation that keeps an ambiguous resume from ever reaching
  the runtime;
* the HTTP surfaces that must answer 4xx rather than act on a stale worker, a
  missing mission, or an approval whose stored record disagrees with its
  signed binding.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

import app.main as main_module
from app.runtime_v2.engine import StateTransitionError

# --- append-only ledgers -----------------------------------------------------


@pytest.mark.parametrize(
    "listener",
    [
        "_deny_runtime_event_update",
        "_deny_runtime_event_delete",
        "_deny_runtime_evidence_update",
        "_deny_runtime_evidence_delete",
        "_deny_evidence_update",
        "_deny_evidence_delete",
    ],
)
def test_runtime_ledgers_refuse_rewrites(listener):
    with pytest.raises(RuntimeError, match="append-only"):
        getattr(main_module, listener)()


# --- resume request validation ----------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {
            "user_response": {"actor_id": "a", "answers": {"q": "v"}},
            "host_action_result": {
                "action_id": "action-1",
                "mission_id": "mission-1",
                "status": "SUCCEEDED",
                "changed_files": ["app/main.py"],
                "commands_run": ["pytest -q"],
                "host_identity": "claude-code:test",
                "attempt": 1,
            },
        },
    ],
)
def test_a_resume_request_must_carry_exactly_one_input(payload):
    with pytest.raises(ValidationError, match="dokładnie jednego"):
        main_module.ResumeMissionV2In(
            kind="USER_RESPONSE",
            expected_mission_version=1,
            expected_execution_id="execution-1234",
            idempotency_key="idempotency-1234",
            **payload,
        )


# --- database clock authority ------------------------------------------------


class _FakeSession:
    def __init__(self, value):
        self._value = value

    def scalar(self, *_args, **_kwargs):
        return self._value


def test_a_string_timestamp_from_the_database_is_parsed_not_rejected():
    parsed = main_module._database_now(_FakeSession("2026-01-02T03:04:05"))
    assert parsed == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def test_a_database_that_returns_no_timestamp_cannot_authorize_a_lease():
    with pytest.raises(StateTransitionError, match="did not provide a timestamp"):
        main_module._database_now(_FakeSession(None))


def test_naive_timestamps_are_normalised_to_utc():
    assert main_module._aware(datetime(2026, 1, 1)).tzinfo is UTC
    already = datetime(2026, 1, 1, tzinfo=UTC)
    assert main_module._aware(already) == already


# --- stale worker bookkeeping ------------------------------------------------


def test_recording_a_stale_worker_is_a_no_op_when_the_mission_is_gone():
    class _Session:
        def rollback(self):
            self.rolled_back = True

        def scalar(self, *_args, **_kwargs):
            return None

    class _Lease:
        request_id = "request-1"
        worker_id = "worker-1"

    session = _Session()
    assert main_module._record_stale_resume_worker(session, "missing-mission", _Lease(), "gone") is None
    assert session.rolled_back is True
