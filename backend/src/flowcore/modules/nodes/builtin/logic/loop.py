"""Loop and Parallel: run a small sub-flow once per input item.

The sub-flow is a list of steps inside the node's config, not edges of the workflow, so
the workflow graph stays acyclic (docs/implementation_plan.md §6). Each item enters the
first step on its own; every step gets the items of the previous step's ``main`` port,
and an iteration ends early when a step outputs nothing. The node outputs the items of
the last step of every iteration, in input order.

Loop runs the iterations one after another; Parallel runs up to ``concurrency`` of them
at once. If any iteration fails, the node fails with that error's kind.

Step configs are resolved per step, not by the engine: there ``$input`` is the step's
own input, ``$loop.item`` the item the iteration started with and ``$loop.index`` its
position. Values from other nodes must be put on the items before the loop.

Loops can be nested up to :data:`MAX_DEPTH` levels (docs/architecture/08-risks.md).
"""

import asyncio
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from flowcore.modules.expressions import ExpressionError, find_templates, parse, variables
from flowcore.modules.nodes.base import (
    MAIN_PORT,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.templating import render_config

MAX_DEPTH = 3
STEP_VARIABLES = frozenset({"input", "loop"})
_LOOP_TYPES = frozenset({"logic.loop", "logic.parallel"})


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=100, description="A node type, e.g. data.transform")
    config: dict[str, Any] = Field(default_factory=dict)


class LoopConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[Step] = Field(min_length=1, max_length=20)
    max_items: int = Field(default=1000, ge=1, le=10_000, description="Fail beyond this")


class ParallelConfig(LoopConfig):
    concurrency: int = Field(default=5, ge=1, le=50, description="Iterations at once")


def _registry() -> Any:
    # The registry imports every built-in node, this one included, so it is imported
    # when first needed rather than at module load.
    from flowcore.modules.nodes.registry import get_registry

    return get_registry()


def _depth(steps: list[Step]) -> int:
    """Loop levels below and including this one, read from the raw step configs."""
    inner = [
        _depth([Step.model_validate(s) for s in step.config.get("steps", [])])
        for step in steps
        if step.type in _LOOP_TYPES and isinstance(step.config.get("steps"), list)
    ]
    return 1 + max(inner, default=0)


class _SubflowNode[ConfigT: LoopConfig](Node[ConfigT]):
    category = NodeCategory.LOGIC
    raw_config_fields = frozenset({"steps"})
    default_timeout_seconds = 300
    concurrent: ClassVar[bool] = False

    def validate(self) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        try:
            too_deep = _depth(self.config.steps) > MAX_DEPTH
        except ValidationError:
            too_deep = False  # the malformed step is reported below
        if too_deep:
            issues.append(
                ValidationIssue(
                    code="config.too_deep",
                    message=f"Loops can be nested at most {MAX_DEPTH} levels deep",
                    path=("steps",),
                )
            )
        for index, step in enumerate(self.config.steps):
            issues.extend(self._step_issues(step, ("steps", index)))
        return issues

    def _step_issues(self, step: Step, path: tuple[str | int, ...]) -> list[ValidationIssue]:
        node_class = _registry().get(step.type)
        if node_class is None:
            return [ValidationIssue("node.unknown_type", f"Unknown node type {step.type!r}", path)]
        if node_class.category is NodeCategory.TRIGGER or (
            node_class.input_ports != (MAIN_PORT,)
            or node_class.output_ports != (MAIN_PORT,)
            or node_class.dynamic_outputs
        ):
            message = f"{node_class.title} cannot be a step: steps need one input and output"
            return [ValidationIssue("config.invalid_step", message, (*path, "type"))]
        if node_class.can_wait:
            message = f"{node_class.title} cannot be a step: a loop cannot be paused"
            return [ValidationIssue("config.invalid_step", message, (*path, "type"))]

        issues = []
        for sub_path, source in find_templates(step.config, (*path, "config")):
            try:
                names = variables(parse(source))
            except ExpressionError as exc:
                issues.append(ValidationIssue("expression.invalid", str(exc), sub_path))
                continue
            for name in sorted(names - STEP_VARIABLES):
                issues.append(
                    ValidationIssue(
                        "expression.unknown_variable",
                        f"Unknown variable ${name} in a step (available: $input, $loop)",
                        sub_path,
                    )
                )
        try:
            instance = node_class.from_config(step.config)
        except ValidationError as exc:
            for error in exc.errors():
                loc = (*path, "config", *error["loc"])
                issues.append(ValidationIssue("node.invalid_config", error["msg"], loc))
            return issues
        for issue in instance.validate():
            issues.append(
                ValidationIssue(issue.code, issue.message, (*path, "config", *issue.path))
            )
        return issues

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        if len(items) > config.max_items:
            raise NodeError(
                f"{len(items)} items exceed max_items ({config.max_items})", kind=ErrorKind.USER
            )
        if self.concurrent:
            limit = asyncio.Semaphore(getattr(config, "concurrency", 1))

            async def limited(index: int, item: Item) -> list[Item]:
                async with limit:
                    return await self._iterate(ctx, index, item)

            try:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(limited(i, item)) for i, item in enumerate(items)]
            except ExceptionGroup as failed:
                # The first failure cancels the other iterations; report that one.
                first = failed.exceptions[0]
                if isinstance(first, NodeError):
                    raise first from None
                raise
            outputs = [task.result() for task in tasks]
        else:
            outputs = [await self._iterate(ctx, i, item) for i, item in enumerate(items)]
        return NodeResult.main(
            [item for output in outputs for item in output], iterations=len(items)
        )

    async def _iterate(self, ctx: NodeContext, index: int, item: Item) -> list[Item]:
        registry = _registry()
        current = [item]
        for number, step in enumerate(self.config.steps):
            where = f"Item {index}, step {number} ({step.type})"
            node_class = registry.require(step.type)
            scope = {
                "input": {"items": current, "item": current[0] if current else None},
                "loop": {"index": index, "item": item},
            }
            node: Node[Any] | None = None
            try:
                node = node_class.from_config(render_config(node_class, step.config, scope))
                step_ctx = NodeContext(
                    # Item and step: the idempotency key must differ for every item, also
                    # in nested loops, and stay the same when this attempt is delivered again.
                    node_id=f"{ctx.node_id}.{index}.{number}",
                    execution_id=ctx.execution_id,
                    attempt=ctx.attempt,
                    logger=ctx.logger,
                )
                result = await node.run(step_ctx, current)
            except (ExpressionError, ValidationError) as exc:
                raise NodeError(f"{where}: {exc}", kind=ErrorKind.USER) from exc
            except Exception as exc:
                kind = node.classify_error(exc) if node is not None else ErrorKind.PERMANENT
                raise NodeError(f"{where}: {str(exc) or type(exc).__name__}", kind=kind) from exc
            current = list(result.outputs.get(MAIN_PORT, []))
            if not current:
                break
        return current


class LoopNode(_SubflowNode[LoopConfig]):
    type = "logic.loop"
    title = "Loop"
    description = "Runs its steps once per item, one item after another."
    config_model = LoopConfig


class ParallelNode(_SubflowNode[ParallelConfig]):
    type = "logic.parallel"
    title = "Parallel"
    description = "Runs its steps once per item, several items at once."
    config_model = ParallelConfig
    concurrent = True
