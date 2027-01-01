"""One keyboard batch shared by direct play and the container's Python API."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from pydantic import Field

from .config import Strict
from .screen import Screen, expand_keys
from .store import Data

type Text = Annotated[str, Field(max_length=300, min_length=1)]
type Index = Annotated[int, Field(ge=1, le=128)]
MAX_KEYS = 128


class Check(Strict):
    at: Index
    expect: Text


class PlayRequest(Strict):
    keys: list[Text] = Field(min_length=1, max_length=MAX_KEYS)
    guard: Text | None = None
    after: Text | None = None
    stop_on: list[Text] = Field(default_factory=list, max_length=12)
    inspect: list[Index] = Field(default_factory=list, max_length=12)
    checks: list[Check] = Field(default_factory=list, max_length=20)

    def expand(self, limit: int = MAX_KEYS) -> list[str]:
        keys = expand_keys(self.keys, limit)
        if any(i > len(keys) for i in [*self.inspect, *(c.at for c in self.checks)]):
            raise ValueError("Check or inspection exceeds this batch's expanded key count")
        return keys

    async def execute(
        self,
        keys: list[str],
        screen: Screen,
        press: Callable[[str], Awaitable[Screen]],
        stopped: Callable[[], bool],
        unsettled: Callable[[], bool],
    ) -> Data:
        result: Data = {"sent": 0, "inspected": []}

        def finish(reason: str = "") -> Data:
            result["final"] = screen.describe()
            if reason:
                result["interrupted"] = reason
            return result

        if self.guard and self.guard.casefold() not in screen.text.casefold():
            return finish(f"Guard needs {self.guard!r} BEFORE its keys. Use after for a destination.")
        for index, key in enumerate(keys, 1):
            if stopped():
                return finish("Operator interrupted before next key")
            try:
                screen = await press(key)
            except ValueError as exc:
                return finish(str(exc))
            result["sent"] += 1
            if index in self.inspect:
                result["inspected"].append({"key": index, "screen": screen.describe()})
            if unsettled():
                return finish("Display did not settle. Observe before continuing.")
            text = screen.text.casefold()
            for phrase in self.stop_on:
                if phrase.casefold() in text:
                    return finish(f"Encountered {phrase!r} after key {index}")
            for check in self.checks:
                if check.at == index and check.expect.casefold() not in text:
                    return finish(f"Expected {check.expect!r} after key {index}")
        if self.after and self.after.casefold() not in screen.text.casefold():
            return finish(f"Expected {self.after!r} AFTER the keys. Check the literal screen text.")
        return finish()
