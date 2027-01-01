"""Small declarative automation language. No shell, eval, paths, or unbounded loops."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import Field, model_validator

from .config import Strict
from .screen import Screen, expand_keys
from .store import Data, encode

type Text = Annotated[str, Field(max_length=300, min_length=1)]
type Index = Annotated[int, Field(ge=1, le=128)]
type Params = dict[str, str | int]
MAX_KEYS = 128
MAX_STEPS = 100


class Check(Strict):
    at: Index
    expect: Text


class Capture(Strict):
    label: Text = "screen"
    first: Index = 1
    last: Index | None = None
    contains: Text | None = None
    columns: dict[Text, tuple[Index, Index]] = Field(default_factory=dict, max_length=12)
    group_by: Text | None = None
    summary_only: bool = False

    @model_validator(mode="after")
    def ranges(self):
        if self.last is not None and self.first > self.last:
            raise ValueError("Capture first row must not exceed last row")
        if any(end < start for start, end in self.columns.values()):
            raise ValueError("Use inclusive [first, last] column positions in ascending order")
        if self.group_by and self.group_by not in self.columns:
            raise ValueError("group_by must name a captured column")
        return self

    def read(self, screen: Screen) -> Data:
        lines = [
            line
            for line in screen.lines[self.first - 1 : self.last]
            if line.strip() and (not self.contains or self.contains.casefold() in line.casefold())
        ]
        result: Data = {"label": self.label, "count": len(lines)}
        if self.columns:
            rows = [
                {key: line[start - 1 : end].strip() for key, (start, end) in self.columns.items()} for line in lines
            ]
            if self.group_by:
                result["counts"] = dict(Counter(row[self.group_by] for row in rows))
            if not self.summary_only:
                result["rows"] = rows
        elif not self.summary_only:
            result["lines"] = lines
        return result


class Step(Strict):
    keys: list[Text] = Field(default_factory=list, max_length=MAX_KEYS)
    guard: Text | None = None
    after: Text | None = None
    when: Text | None = None
    stop_on: list[Text] = Field(default_factory=list, max_length=12)
    inspect: list[Index] = Field(default_factory=list, max_length=12)
    checks: list[Check] = Field(default_factory=list, max_length=20)
    capture: Capture | None = None

    @model_validator(mode="after")
    def valid(self):
        if not self.keys and not self.capture:
            raise ValueError("Provide keys or a capture")
        return self


class Procedure(Strict):
    literal: bool = False
    description: str = Field(default="", max_length=500)
    steps: list[Step] = Field(min_length=1, max_length=32)


@dataclass
class Instruction:
    spec: Step
    keys: list[str]


def substitute(value: Any, params: Params) -> Any:
    def replace(match: re.Match) -> str:
        key = match.group(1)
        if key not in params:
            raise ValueError(f"Missing procedure parameter {key}")
        return str(params[key])

    if isinstance(value, str):
        return re.sub(r"\{([a-zA-Z_]\w*)\}", replace, value)
    if isinstance(value, list):
        return [substitute(item, params) for item in value]
    if isinstance(value, dict):
        return {k: substitute(v, params) for k, v in value.items()}
    return value


def compile_steps(script: Procedure, args: Params | None = None, rows: list[Params] | None = None) -> list[Instruction]:
    """Check every row before doing any I/O. Keep the same budget even on conditional paths."""
    if rows is None:
        rows = [{}]
    if not rows or len(rows) * len(script.steps) > MAX_STEPS:
        raise ValueError(f"Supply 1 to {MAX_STEPS} expanded steps")
    if len(encode([args, rows, script.model_dump()])) > 24000:
        raise ValueError("Procedure or arguments too large")
    instructions = []
    total = 0
    for row in rows:
        params = {**(args or {}), **row}
        if any(not isinstance(v, (int, str)) or len(str(v)) > 300 for v in params.values()):
            raise ValueError("Parameters must be short strings or numbers")
        for step in script.steps:
            spec = step if script.literal else Step.model_validate(substitute(step.model_dump(), params))
            keys = expand_keys(spec.keys) if spec.keys else []
            total += len(keys)
            if total > MAX_KEYS:
                raise ValueError(f"Batch exceeds {MAX_KEYS} individual keys")
            if any(i > len(keys) for i in [*spec.inspect, *(c.at for c in spec.checks)]):
                raise ValueError("Check or inspection exceeds this step's expanded key count")
            instructions.append(Instruction(spec, keys))
    return instructions


def matches(screen: Screen, text: str) -> bool:
    return text.casefold() in screen.text.casefold()


async def execute(
    instructions: list[Instruction],
    screen: Screen,
    press: Callable[[str], Awaitable[Screen]],
    stopped: Callable[[], bool],
    unsettled: Callable[[], bool],
) -> Data:
    result: Data = {"sent": 0, "captures": [], "inspected": []}

    def finish(reason: str = "") -> Data:
        result["final"] = screen.describe()
        if reason:
            result["interrupted"] = reason
        return result

    for number, instruction in enumerate(instructions, 1):
        capture = instruction.spec.capture
        if capture and (
            (capture.last or capture.first) > len(screen.lines)
            or any(end > screen.width for _, end in capture.columns.values())
        ):
            return finish(f"Step {number} capture is outside the {screen.width}x{len(screen.lines)} grid")

    for number, instruction in enumerate(instructions, 1):
        step = instruction.spec
        if step.when and not matches(screen, step.when):
            continue
        if step.guard and not matches(screen, step.guard):
            return finish(f"Step {number} guard needs {step.guard!r} BEFORE its keys. Use after for a destination.")
        for index, key in enumerate(instruction.keys, 1):
            if stopped():
                return finish("Operator interrupted the batch")
            try:
                screen = await press(key)
            except ValueError as exc:
                return finish(str(exc))
            result["sent"] += 1
            if unsettled():
                return finish("Display did not settle. Observe before continuing.")
            if index in step.inspect:
                result["inspected"].append({"key": result["sent"], "screen": screen.describe()})
            for phrase in step.stop_on:
                if matches(screen, phrase):
                    return finish(f"Encountered {phrase!r} after key {result['sent']}")
            for check in step.checks:
                if check.at == index and not matches(screen, check.expect):
                    return finish(f"Expected {check.expect!r} after key {result['sent']}")
        if step.after and not matches(screen, step.after):
            return finish(f"Step {number} expected {step.after!r} AFTER its keys. Check the literal screen text.")
        if c := step.capture:
            result["captures"].append(c.read(screen))
    return finish()
