from typing import Any

import pytest

from flowcore.modules.executions.dag import CompiledDag, compile_dag
from flowcore.modules.executions.models import NodeRun
from flowcore.modules.executions.planner import (
    MAX_RETRY_DELAY_SECONDS,
    Plan,
    latest_attempts,
    plan,
    retry_delay,
    should_retry,
    succeeded_results,
)
from flowcore.modules.executions.state import NodeRunStatus
from flowcore.modules.nodes.base import ErrorKind, NodeResult
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.workflows.definition import RetryPolicy

P = NodeRunStatus.PENDING
S = NodeRunStatus.SUCCEEDED

IF_CONFIG = {"conditions": [{"field": "ok", "operator": "eq", "value": True}]}


def dag_of(nodes: list[tuple[str, str]], edges: list[dict[str, str]]) -> CompiledDag:
    configs: dict[str, dict[str, Any]] = {
        "trigger.manual": {},
        "logic.if": IF_CONFIG,
        "data.transform": {"set": {"x": 1}},
    }
    definition = {
        "nodes": [{"id": i, "type": t, "config": configs[t]} for i, t in nodes],
        "edges": edges,
    }
    return compile_dag(definition, get_registry())


def branching_dag() -> CompiledDag:
    """start → check ─true→ yes → after_yes;  check ─false→ no;  yes, no → join."""
    return dag_of(
        [
            ("start", "trigger.manual"),
            ("check", "logic.if"),
            ("yes", "data.transform"),
            ("after_yes", "data.transform"),
            ("no", "data.transform"),
            ("join", "data.transform"),
        ],
        [
            {"from": "start", "to": "check"},
            {"from": "check", "from_port": "true", "to": "yes"},
            {"from": "yes", "to": "after_yes"},
            {"from": "check", "from_port": "false", "to": "no"},
            {"from": "yes", "to": "join"},
            {"from": "no", "to": "join"},
        ],
    )


def test_only_the_trigger_is_ready_at_first() -> None:
    dag = branching_dag()
    decided = plan(dag, dict.fromkeys(dag.order, P), {})
    assert decided.ready == ["start"]
    assert decided.skip == []


def test_children_wait_while_a_parent_is_not_terminal() -> None:
    dag = branching_dag()
    statuses = dict.fromkeys(dag.order, P) | {"start": NodeRunStatus.RUNNING}
    assert plan(dag, statuses, {}) == Plan(skip=[], ready=[])


def test_unselected_branch_is_skipped_through_its_subtree() -> None:
    dag = branching_dag()
    statuses = dict.fromkeys(dag.order, P) | {"start": S, "check": S}
    results = {
        "start": NodeResult.main([{"ok": False}]),
        "check": NodeResult(outputs={"true": [], "false": [{"ok": False}]}),
    }
    decided = plan(dag, statuses, results)
    assert decided.skip == ["yes", "after_yes"]
    # ``join`` waits for ``no``, which only becomes terminal after it runs.
    assert decided.ready == ["no"]


def test_join_runs_when_any_incoming_edge_is_active() -> None:
    dag = branching_dag()
    statuses = dict.fromkeys(dag.order, S) | {
        "yes": NodeRunStatus.SKIPPED,
        "after_yes": NodeRunStatus.SKIPPED,
        "join": P,
    }
    results = {"no": NodeResult.main([{"x": 1}])}
    assert plan(dag, statuses, results).ready == ["join"]


def test_node_whose_parents_produced_nothing_is_skipped() -> None:
    dag = branching_dag()
    statuses = dict.fromkeys(dag.order, S) | {"join": P}
    results = {"yes": NodeResult.main([]), "no": NodeResult.main([])}
    assert plan(dag, statuses, results).skip == ["join"]


def test_latest_attempts_and_results() -> None:
    first = NodeRun(node_id="a", attempt=1, status=NodeRunStatus.FAILED)
    second = NodeRun(
        node_id="a",
        attempt=2,
        status=S,
        output={"ports": {"main": [{"v": 1}]}, "metadata": {}},
    )
    other = NodeRun(node_id="b", attempt=1, status=P)
    latest = latest_attempts([second, first, other])
    assert latest == {"a": second, "b": other}
    assert succeeded_results(latest) == {"a": NodeResult.main([{"v": 1}])}


@pytest.mark.parametrize(
    ("policy", "attempt", "kind", "expected"),
    [
        (RetryPolicy(max_attempts=3), 1, ErrorKind.TRANSIENT, True),
        (RetryPolicy(max_attempts=3), 3, ErrorKind.TRANSIENT, False),
        (RetryPolicy(max_attempts=3), 1, ErrorKind.PERMANENT, False),
        (RetryPolicy(max_attempts=3), 1, ErrorKind.USER, False),
        (None, 1, ErrorKind.TRANSIENT, False),
    ],
)
def test_should_retry(
    policy: RetryPolicy | None, attempt: int, kind: ErrorKind, expected: bool
) -> None:
    assert should_retry(policy, attempt, kind) is expected


def test_retry_delay_grows_with_jitter_and_is_capped() -> None:
    exponential = RetryPolicy(max_attempts=5, delay_seconds=2)
    assert 2 <= retry_delay(exponential, 2) <= 4  # 2 * 2^1, halved at most by jitter
    fixed = RetryPolicy(max_attempts=5, backoff="fixed", delay_seconds=2)
    assert 1 <= retry_delay(fixed, 4) <= 2
    huge = RetryPolicy(max_attempts=10, delay_seconds=3600)
    assert retry_delay(huge, 9) <= MAX_RETRY_DELAY_SECONDS
