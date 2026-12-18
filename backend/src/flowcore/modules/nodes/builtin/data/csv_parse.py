"""CSV Parser: turns CSV text into one item per row.

The text comes from ``field`` of every input item (for example the body of a downloaded
file); the rows of all items are output in order. Column names come from the header row,
from ``columns``, or are ``column_1``, ``column_2``… Values are strings unless
``infer_types`` turns numbers and booleans into their JSON types.
"""

import csv
import io
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.paths import MISSING, FieldPath, get_path

_INTEGER = re.compile(r"-?(0|[1-9][0-9]{0,17})")
_DECIMAL = re.compile(r"-?(0|[1-9][0-9]{0,17})\.[0-9]{1,17}")
_BOOLEANS = {"true": True, "false": False}


class CsvParseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldPath = "body"
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    has_header: bool = True
    columns: list[str] | None = Field(
        default=None, max_length=500, description="Column names; replaces the header row"
    )
    infer_types: bool = Field(default=False, description="Turn numbers and true/false into JSON")
    skip_empty_rows: bool = True
    max_rows: int = Field(default=10_000, ge=1, le=100_000)


def _infer(value: str) -> Any:
    if _INTEGER.fullmatch(value):
        return int(value)
    if _DECIMAL.fullmatch(value):
        return float(value)
    return _BOOLEANS.get(value.lower(), value)


class CsvParseNode(Node[CsvParseConfig]):
    type = "data.csv_parse"
    category = NodeCategory.DATA
    title = "CSV Parser"
    description = "Turns CSV text into one item per row."
    config_model = CsvParseConfig
    default_timeout_seconds = 30

    def validate(self) -> list[ValidationIssue]:
        columns = self.config.columns
        if columns is not None and len(set(columns)) != len(columns):
            return [ValidationIssue("config.duplicate_column", "Column names repeat", ("columns",))]
        return []

    def parse(self, text: str) -> list[Item]:
        """Rows of one CSV text; raises ``ValueError`` with a readable message."""
        config = self.config
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=config.delimiter, strict=True)
        columns = config.columns
        header_pending = config.has_header
        rows: list[Item] = []
        try:
            for line in reader:
                if config.skip_empty_rows and not any(cell.strip() for cell in line):
                    continue
                if header_pending:
                    header_pending = False
                    if columns is None:
                        if len(set(line)) != len(line):
                            raise ValueError("the header row repeats a column name")
                        columns = line
                    continue
                if columns is None:
                    columns = [f"column_{n}" for n in range(1, len(line) + 1)]
                if len(line) > len(columns):
                    raise ValueError(
                        f"line {reader.line_num} has {len(line)} values for {len(columns)} columns"
                    )
                if len(rows) >= config.max_rows:
                    raise ValueError(f"more than {config.max_rows} rows")
                values = [_infer(cell) if config.infer_types else cell for cell in line]
                row: Item = dict.fromkeys(columns)  # short lines leave the rest null
                row.update(zip(columns, values, strict=False))
                rows.append(row)
        except csv.Error as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from exc
        return rows

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        output: list[Item] = []
        for index, item in enumerate(items):
            text = get_path(item, self.config.field)
            if text is MISSING or not isinstance(text, str):
                raise NodeError(
                    f"Item {index}: field {self.config.field!r} is not a string",
                    kind=ErrorKind.USER,
                )
            try:
                output.extend(self.parse(text))
            except ValueError as exc:
                raise NodeError(f"Item {index}: {exc}", kind=ErrorKind.USER) from exc
            if len(output) > self.config.max_rows:
                raise NodeError(f"More than {self.config.max_rows} rows", kind=ErrorKind.USER)
        return NodeResult.main(output, rows=len(output))
