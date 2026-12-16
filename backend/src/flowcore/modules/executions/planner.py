"""Scheduling decisions, without any I/O (docs/architecture/04-execution-engine.md §3).

The orchestrator loads the latest attempt of every node, asks :func:`plan` which nodes
to skip and which to queue, and applies the answer. Keeping the rules here makes them
testable without a database.
"""

import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from flowcore.modules.executions.dag import CompiledDag
from flowcore.modules.executions.data import has_active_input, load_result
from flowcore.modules.executions.models import NodeRun
from flowcore.modules.executions.state import NODE_RUN_TERMINAL, NodeRunStatus
from flowcore.modules.nodes.base import ErrorKind, NodeResult
from flowcore.modules.workflows.definition import RetryPolicy

MAX_RETRY_DELAY_SECONDS = 300.0


@dataclass(frozen=True, slots=True)
class Plan:
    skip: list[str]
    ready: list[str]


def latest_attempts(runs: Iterable[NodeRun]) -> dict[str, NodeRun]:
    """The highest attempt of each node: the one that counts."""
    latest: dict[str, NodeRun] = {}
    for run in runs:
        current = latest.get(run.node_id)
        if current is None or run.attempt > current.attempt:
            latest[run.node_id] = run
    return latest


def succeeded_results(latest: Mapping[str, NodeRun]) -> dict[str, NodeResult]:
    return {
        node_id: load_result(run.output)
        for node_id, run in latest.items()
        if run.status is NodeRunStatus.SUCCEEDED and run.output is not None
    }


def plan(
    dag: CompiledDag,
    statuses: Mapping[str, NodeRunStatus],
    results: Mapping[str, NodeResult],
) -> Plan:
    """Which pending nodes to skip and which to run now.

    A pending node is decided once all its parents are terminal: it runs if any incoming
    edge carries items, otherwise it is skipped. Walking in topological order lets a
    skip reach the whole subtree in one pass; a node queued here is not terminal, so its
    children wait for it.
    """
    status = dict(statuses)
    skip: list[str] = []
    ready: list[str] = []
    for node_id in dag.order:
        if status[node_id] is not NodeRunStatus.PENDING:
            continue
        if not all(status[parent] in NODE_RUN_TERMINAL for parent in dag.parents(node_id)):
            continue
        if has_active_input(dag, node_id, results):
            ready.append(node_id)
            status[node_id] = NodeRunStatus.QUEUED
        else:
            skip.append(node_id)
            status[node_id] = NodeRunStatus.SKIPPED
    return Plan(skip=skip, ready=ready)


def should_retry(policy: RetryPolicy | None, attempt: int, kind: ErrorKind) -> bool:
    """Only transient errors are retried; bad config or bad requests fail the same way."""
    return kind is ErrorKind.TRANSIENT and policy is not None and attempt < policy.max_attempts


def retry_delay(policy: RetryPolicy, attempt: int) -> float:
    """Seconds before ``attempt + 1``, with "equal jitter" so retries do not align."""
    delay = policy.delay_seconds
    if policy.backoff == "exponential":
        delay *= 2 ** (attempt - 1)
    # Not security-sensitive: jitter only spreads retries out.
    return min(MAX_RETRY_DELAY_SECONDS, delay) * random.uniform(0.5, 1.0)  # noqa: S311
