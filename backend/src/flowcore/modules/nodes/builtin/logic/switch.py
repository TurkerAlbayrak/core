"""Switch: routes each item to the port of the rule it matches.

Every rule names its own output port, so a Switch has as many ports as it has rules, plus
an optional fallback port for items no rule matches. In ``first`` mode an item goes to
the first matching rule only; in ``all`` mode to every rule it matches.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import (
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.builtin.logic.conditions import (
    Combine,
    Condition,
    condition_issues,
    matches,
)

# Same rule as port names in workflow edges.
PortName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class SwitchRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    port: PortName = Field(description="Output port the matching items go to")
    conditions: list[Condition] = Field(min_length=1, max_length=20)
    combine: Combine = "all"


class SwitchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[SwitchRule] = Field(min_length=1, max_length=20)
    mode: Literal["first", "all"] = "first"
    fallback_port: PortName | None = Field(
        default="fallback", description="Port for items no rule matches; null drops them"
    )


class SwitchNode(Node[SwitchConfig]):
    type = "logic.switch"
    category = NodeCategory.LOGIC
    title = "Switch"
    description = "Sends each item to the port of the rule it matches."
    config_model = SwitchConfig
    output_ports = ()  # one per rule, see outputs()
    dynamic_outputs = True
    default_timeout_seconds = 10

    def outputs(self) -> tuple[str, ...]:
        ports = [rule.port for rule in self.config.rules]
        if self.config.fallback_port is not None:
            ports.append(self.config.fallback_port)
        return tuple(dict.fromkeys(ports))

    def validate(self) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        seen = {self.config.fallback_port}
        for index, rule in enumerate(self.config.rules):
            if rule.port in seen:
                issues.append(
                    ValidationIssue(
                        code="config.duplicate_port",
                        message=f"Port {rule.port!r} is used more than once",
                        path=("rules", index, "port"),
                    )
                )
            seen.add(rule.port)
            issues.extend(condition_issues(rule.conditions, ("rules", index, "conditions")))
        return issues

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        outputs: dict[str, list[Item]] = {port: [] for port in self.outputs()}
        dropped = 0
        for item in items:
            matched = False
            for rule in config.rules:
                if matches(item, rule.conditions, rule.combine):
                    outputs[rule.port].append(item)
                    matched = True
                    if config.mode == "first":
                        break
            if not matched:
                if config.fallback_port is None:
                    dropped += 1
                else:
                    outputs[config.fallback_port].append(item)
        counts = {port: len(port_items) for port, port_items in outputs.items()}
        return NodeResult(outputs=outputs, metadata={"counts": counts, "dropped": dropped})
