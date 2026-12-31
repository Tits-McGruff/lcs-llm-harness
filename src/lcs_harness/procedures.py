"""Small declarative automation language. No shell, eval, paths, or unbounded loops."""

from __future__ import annotations

import re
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
            spec = Step.model_validate(substitute(step.model_dump(), params))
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
        step = instruction.spec
        if step.when and not matches(screen, step.when):
            continue
        if step.guard and not matches(screen, step.guard):
            return finish(f"Step {number} requires {step.guard!r}")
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
            return finish(f"Step {number} expected {step.after!r}")
        if c := step.capture:
            lines = [
                line
                for line in screen.lines[c.first - 1 : c.last]
                if line.strip() and (not c.contains or c.contains.casefold() in line.casefold())
            ]
            result["captures"].append({"label": c.label, "count": len(lines), "lines": lines})
    return finish()
