"""Bounded Monty workers. The host answers a closed set of JSON requests, one at a time."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

import pydantic_monty as monty
from pydantic import Field

from .config import Strict
from .memory import valid_name
from .procedures import MAX_KEYS, Instruction, Procedure, Step, compile_steps, execute, matches
from .rehearsal import Recording
from .screen import Screen
from .session import Session
from .store import Data, Store, encode

LIMITS: monty.ResourceLimits = {
    "max_feed_duration_secs": 1.0,
    "max_turn_duration_secs": 0.4,
    "max_memory": 12 * 1024 * 1024,
    "max_recursion_depth": 48,
    "max_suspensions": 128,
    "max_total_sleep_secs": 0,
}
POLICY: monty.OSPolicy = {
    "sleep": "zero",
    "random_start": {"seed": 0},
    "datetime": datetime(2000, 1, 1, tzinfo=UTC),
    "timezone": "UTC",
}
CAPABILITIES = ("screen", "grid", "play", "procedure", "get", "put", "run")


def external(*args: Any, **kwargs: Any) -> None:
    raise AssertionError("External calls must be handled as snapshots")


def bounded(value: Any, size: int = 16000) -> Any:
    """Only exchange bounded JSON data. Never hand Python objects back to a script."""

    def check(item: Any, depth: int = 0) -> None:
        nonlocal size
        if depth > 16 or size < 0:
            raise ValueError("Value too large or nested")
        size -= 1
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("Use string dictionary keys")
                check(key, depth + 1)
                check(child, depth + 1)
        elif type(item) in (list, tuple):
            for child in item:
                check(child, depth + 1)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise ValueError("Use plain JSON data")
        elif type(item) is str:
            size -= len(item.encode())

    limit = size
    check(value)
    if size < 0 or len(encode(value).encode()) > limit:
        raise ValueError(f"Use at most {limit} bytes of JSON")
    return value


class Script(Strict):
    action: Literal["list", "read", "save", "delete", "test", "run", "arm", "disarm", "help"]
    name: str = ""
    code: str = Field("", max_length=12000)
    description: str = Field("", max_length=400)
    args: Data = Field(default_factory=dict)
    at: int | None = Field(default=None, ge=1, le=2**63 - 1)
    when: str = Field("", max_length=200)
    times: int = Field(1, ge=1, le=25)

    async def invoke(self, session: Session, stopped: Callable[[], bool]) -> Data:
        db = session.store
        armed = db.get("armed", {})
        if self.action == "help":
            return {"syntax": HELP, "example": EXAMPLE}
        if self.action == "list":
            return {"scripts": [i for i in db.items(values=False) if i["kind"] == "script"], "armed": armed}
        name = valid_name(self.name or ("draft" if self.action == "test" else ""))
        if self.at is not None and self.action != "test":
            raise ValueError("Only test accepts a historical screen ID")
        if self.code and self.action not in ("test", "save"):
            raise ValueError("Use test for a draft or save to replace code before run")
        bounded(self.args)
        old = db.revision("script", name)
        spec: Data = (old["body"]["value"] if old else None) or {}
        if self.action in {"save", "delete", "disarm"}:
            if self.action == "save" and not self.code.strip():
                raise ValueError("Supply Python source in code")
            if self.action == "delete" and not spec:
                raise ValueError("Unknown script")
            if name in armed:
                del armed[name]
                db.record("hook", {"disarmed": name}, state={"armed": armed})
            if self.action == "disarm":
                return {"disarmed": name}
            value = {"code": self.code, "description": self.description} if self.action == "save" else None
            return {"name": name, "revision": db.put("script", name, value)}
        if not spec and not self.code:
            raise ValueError("Unknown script. Use list or test a draft.")
        if self.action == "read":
            assert old
            return {**spec, "source": old["body"]["source"], "revision": old["id"], "armed": armed.get(name)}
        if self.action == "arm":
            assert old
            if not self.when.strip() or (len(armed) >= 4 and name not in armed):
                raise ValueError("Supply visible trigger text in when. Up to four triggers.")
            armed[name] = {
                "when": self.when,
                "times": self.times,
                "args": self.args,
                "revision": old["id"],
                "last": fingerprint(session.screen),
            }
            db.record("hook", {"armed": name, **armed[name]}, state={"armed": armed})
            return {"armed": name, "times": self.times, "when": self.when}
        test = self.action == "test"
        runtime = Execution(session, stopped, test, self.at)
        start = self.at or session.frame_id
        try:
            output = await runtime.program(name, self.code or spec["code"], self.args)
            outcome = {"report": bounded(output)}
        except (monty.MontyError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            outcome = {"interrupted": f"{type(exc).__name__} {str(exc)[:900]}"}
        return {
            **outcome,
            "script": name,
            "revision": old["id"] if old and not self.code else None,
            "log": runtime.log,
            "rehearsal": test,
            "sent": 0 if test else runtime.used,
            "matched_keys": runtime.used if test else 0,
            "calls": runtime.calls,
            "start_screen": start,
            "end_screen": runtime.recording.last if runtime.recording else session.frame_id,
            "changed_records": list(runtime.writes),
            "final": session.screen.describe(),
        }


def fingerprint(frame: Screen) -> str:
    return hashlib.sha256(encode([frame.lines, frame.runs]).encode()).hexdigest()


def trigger(db: Store, frame: Screen) -> Script | None:
    """Reserve a firing before any action. A restart never repeats the same reservation."""
    armed = db.get("armed", {})
    if not armed:
        return None
    key = fingerprint(frame)
    for name, item in list(armed.items()):
        rev = db.revision("script", name)
        if not rev or rev["id"] != item["revision"] or not rev["body"]["value"]:
            del armed[name]
            db.record("hook", {"disarmed": name, "reason": "revision changed"}, state={"armed": armed})
            continue
        if item["last"] == key or not matches(frame, item["when"]):
            continue
        item.update(last=key, times=item["times"] - 1)
        if not item["times"]:
            del armed[name]
        db.record("hook", {"firing": name, **item}, state={"armed": armed})
        return Script(action="run", name=name, args=item["args"])
    return None


class Execution:
    def __init__(self, session: Session, stopped: Callable[[], bool], test: bool, at: int | None):
        self.session = session
        self.store = session.store
        self.stop = stopped
        self.test = test
        self.at = at
        self.recording = Recording(self.store, at or session.frame_id) if test else None
        self.used = 0
        self.calls = 0
        self.stack: list[str] = []
        self.writes: Data = {}
        self.log = ""
        self.deadline = time.monotonic() + 45

    @property
    def frame(self) -> Screen:
        return self.recording.frame if self.recording else self.session.screen

    def stopped(self) -> bool:
        return self.stop() or time.monotonic() > self.deadline

    def collect(self, stream: str, text: str) -> None:
        if len(self.log) + len(text) > 2048:
            raise ValueError("Print limit reached. Return a short final expression.")
        self.log += text

    async def program(self, name: str, code: str, args: Data) -> Any:
        if name in self.stack or len(self.stack) >= 3:
            raise ValueError("No circular script calls. Maximum nesting is three.")
        self.stack.append(name)
        try:
            async with (
                monty.AsyncMonty(max_processes=1, request_timeout=4) as pool,
                pool.checkout(limits=LIMITS, os_policy=POLICY) as worker,
            ):
                state = await worker.feed_start(
                    code,
                    inputs={"args": args},
                    print_callback=self.collect,
                    external_lookup=dict.fromkeys(CAPABILITIES, external),
                )
                while isinstance(state, monty.AsyncFunctionSnapshot):
                    if state.is_os_function or state.function_name not in CAPABILITIES:
                        raise ValueError("No host access")
                    if self.stopped() or self.calls >= 64:
                        raise ValueError("Script stopped or call budget exhausted")
                    self.calls += 1
                    bounded([state.args, state.kwargs])
                    result = await self.call(state.function_name, *state.args, **state.kwargs)
                    state = await state.resume({"return_value": bounded(result, 96000)})
                if isinstance(state, monty.AsyncNameLookupSnapshot):
                    raise ValueError(f"Unknown name {state.variable_name}. Use script help.")
                if not isinstance(state, monty.MontyComplete):
                    raise ValueError("Asynchronous scripts are unsupported")
                return state.output
        finally:
            self.stack.pop()

    async def call(self, capability: str, /, *args: Any, **kwargs: Any) -> Any:
        # Explicit capability table. No lookup of a model-provided Python attribute.
        if capability == "screen":
            return self.frame.text
        if capability == "grid":
            return self.frame.as_dict()
        if capability == "play":
            return await self.play(*args, **kwargs)
        if capability == "procedure":
            return await self.procedure(*args, **kwargs)
        if capability == "get":
            return self.get(*args, **kwargs)
        if capability == "put":
            return self.put(*args, **kwargs)
        if capability == "run":
            return await self.child(*args, **kwargs)
        raise ValueError("Unknown capability")

    async def child(self, name: str, args: Data | None = None) -> Any:
        code = self.store.item("script", valid_name(name), self.at)
        if not code or (args is not None and not isinstance(args, dict)):
            raise ValueError("Use run(name, args_dict) with a saved script")
        return await self.program(name, code["code"], args or {})

    def get(self, name: str, default: Any = None) -> Any:
        key = valid_name(name)
        if key in self.writes:
            return self.writes[key]
        saved = self.store.item("record", key, self.at)
        return default if saved is None else saved

    def put(self, name: str, value: Any) -> None:
        key = valid_name(name)
        self.writes[key] = bounded(value)
        bounded(self.writes, 64000)
        if not self.test:
            self.store.put("record", key, value, "script " + self.stack[-1])

    async def play(self, keys: str | list[str], guard: str, **checks: Any) -> str:
        if not isinstance(guard, str) or not guard.strip():
            raise ValueError("Supply visible text in guard before pressing keys")
        step = Step(keys=[keys] if isinstance(keys, str) else keys, guard=guard, **checks)
        await self.batch(compile_steps(Procedure(steps=[step], literal=True)))
        return self.frame.text

    async def procedure(self, name: str, args: Data | None = None, rows: list[Data] | None = None) -> Data:
        saved = self.store.item("procedure", valid_name(name), self.at)
        if not saved:
            raise ValueError("Unknown procedure at this point")
        plan = compile_steps(Procedure.model_validate(saved), args, rows)
        if any(i.keys and (not i.spec.guard or not i.spec.guard.strip()) for i in plan):
            raise ValueError("Scripts can only call procedures with a guard on each input step")
        return await self.batch(plan)

    async def batch(self, plan: list[Instruction]) -> Data:
        if self.used + sum(len(i.keys) for i in plan) > MAX_KEYS:
            raise ValueError("Combined script budget is 128 keys")
        if self.recording:
            outcome = await execute(plan, self.frame, self.recording.match, self.stopped, lambda: False)
        else:
            if await self.session.refresh():
                raise ValueError("Screen changed while computing. Reassess.")
            outcome = await self.session.batch(plan, self.stopped)
        self.used += outcome.get("sent", 0)
        if reason := outcome.get("interrupted"):
            raise ValueError(reason)
        return outcome


HELP = """Python in a fresh sandbox. No host files, network, packages or async. Last expression returns a JSON report.
args is your input dict. screen() gives multiline text. grid() gives lines, width, runs and cursor.
play(keys, guard, after=...) requires text visible BEFORE input. Returns resulting text. A failed check stops the program.
procedure(name, args={}, rows=None) returns a guarded route's results. run(name, args={}) calls another saved script.
get(name, default=None) and put(name, value) read and persist campaign JSON records. None deletes.
Use test with code or name on a recorded screen ID at. Only exact recorded keys advance it. Test writes are temporary.
For test without at, start at the live screen without sending input. For live play save, then run by name.
arm with when=text fires on a new matching screen between turns, at most times (1..25). Edits disarm the trigger.
Limits per run include 64 calls, 128 keys, 45 seconds elapsed, 1 second of compute per worker and 16 KB per record."""
EXAMPLE = """def rows(text):
    return [line.strip() for line in text.splitlines() if 'Idle' in line]
idle = rows(screen())
put('last_idle', idle)
if idle and 'Next page' in screen():
    play(['n'], guard='Next page')
len(idle)"""
