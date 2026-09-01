"""The economically authorized scope must survive into the HostActionRequest.

Before this, `allowed_scope` was inferred purely from requirement text, so an
ACTION authorized for `src/planning/` handed the host an empty scope -- which
`_path_within_scope` treats as "no restriction". A declared scope is now the
ceiling: it replaces inference and is never widened by it.
"""

from __future__ import annotations

import pytest

from app.runtime_v2.engine import (
    HOST_ACTION_ALLOWED_SCOPE_FACT,
    AllowedScopeError,
    resolve_declared_allowed_scope,
)


def test_absent_declaration_falls_back_to_inference() -> None:
    assert resolve_declared_allowed_scope(None) is None


def test_declared_scope_is_normalised_and_deduplicated() -> None:
    assert resolve_declared_allowed_scope(["src/planning/", "src/planning/", "app/api/"]) == [
        "app/api/",
        "src/planning/",
    ]


@pytest.mark.parametrize(
    "value",
    [
        [],
        "src/planning/",
        ["   "],
        [123],
        ["/etc/passwd"],
        ["../../etc"],
        ["src/../../outside"],
    ],
)
def test_malformed_declarations_are_rejected_rather_than_ignored(value: object) -> None:
    # Silently ignoring a malformed declaration would widen the host's scope,
    # which is the exact failure this guard exists to prevent.
    with pytest.raises(AllowedScopeError):
        resolve_declared_allowed_scope(value)


def test_the_fact_key_is_the_one_the_bridge_writes() -> None:
    assert HOST_ACTION_ALLOWED_SCOPE_FACT == "backend.platform-engineering.allowed_scope"


def test_declared_scope_reaches_a_real_host_action_request() -> None:
    from app.runtime_v2.contracts import MissionContext
    from app.runtime_v2.engine import RuntimeV2

    runtime = RuntimeV2()
    task = (
        "Add the endpoint: a versioned planning API service with request validation "
        "and mapped error codes for one manufacturing line"
    )
    context = MissionContext(
        goal="Deliver the economically authorized action",
        original_intent=task,
        repository="acme/plant",
        requirements=["one manufacturing line can be planned through the endpoint"],
        known_facts={HOST_ACTION_ALLOWED_SCOPE_FACT: ["src/planning/"]},
    )
    result = runtime.run(context, environment="production", resolution_task=task)

    assert result.state.value == "HOST_ACTION_REQUIRED"
    request = result.context.pending_host_action
    assert request is not None
    assert request.allowed_scope == ["src/planning/"]
    assert request.repository == "acme/plant"


def test_an_invalid_declared_scope_aborts_instead_of_opening_a_wide_host_action() -> None:
    from app.runtime_v2.contracts import MissionContext
    from app.runtime_v2.engine import RuntimeV2

    runtime = RuntimeV2()
    task = (
        "Add the endpoint: a versioned planning API service with request validation "
        "and mapped error codes for one manufacturing line"
    )
    context = MissionContext(
        goal="Deliver the economically authorized action",
        original_intent=task,
        repository="acme/plant",
        requirements=["one manufacturing line can be planned through the endpoint"],
        known_facts={HOST_ACTION_ALLOWED_SCOPE_FACT: ["../escape"]},
    )
    result = runtime.run(context, environment="production", resolution_task=task)

    assert result.state.value != "HOST_ACTION_REQUIRED"
    assert result.context.pending_host_action is None
