"""Cancellable inference, ordered tool dispatch and recovery for one campaign."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import httpx
from openai import APIConnectionError, APIStatusError

from .config import Profile
from .context import LoopGuard, Window, clip, user
from .delivery import receipt, watermark
from .inference import Inference
from .memory import Memory
from .procedures import Procedure, compile_steps
from .program import Script, trigger
from .provenance import manifest
from .rehearsal import rehearse
from .screen import GameExited
from .session import Session
from .store import Data, encode
from .tools import Handoff, Observation, PlayRequest, ProcedureRequest, validate


def context_error(exc: Exception) -> bool:
    return any(
        word in str(exc).lower()
        for word in (
            "context length",
            "context window",
            "exceeds the available context",
            "context_length",
            "too many tokens",
            "n_ctx",
            "context size",
        )
    )


def delta_state() -> Data:
    return {"content": "", "reasoning": "", "call": ""}


class Agent:
    def __init__(self, session: Session, profile: Profile, *, factory: Callable[[Profile], Inference] = Inference):
        self.session = session
        self.store = session.store
        self.config = self.store.config
        self.profile = profile
        self.factory = factory
        self.window = Window(self.store, profile)
        self.guard = LoopGuard()
        self.stop = asyncio.Event()
        self.inflight: asyncio.Task[Data] | None = None
        self.streaming = delta_state()
        self.boundary: Callable[[], str] = lambda: ""
        self.output_cap: int | None = None
        self.key_cap: int | None = None
        self.phase = "ready"
        self.previous_request: list[Data] = []

    def interrupt(self) -> None:
        self.stop.set()
        if self.inflight:
            self.inflight.cancel()

    async def wait(self, seconds: float) -> None:
        if seconds:
            with suppress(TimeoutError):
                await asyncio.wait_for(self.stop.wait(), seconds)
        else:
            await asyncio.sleep(0)

    def stream(self, field: str, value: str) -> None:
        self.streaming[field] += value

    def partial(self, reason: str) -> None:
        if any(self.streaming.values()):
            self.store.record("partial", {**self.streaming, "reason": reason})
        self.streaming = delta_state()

    async def request(self, client: Inference) -> Data | None:
        # Only inference is retried. Retrying the last key request could spend a second day in-game.
        retries = 0
        reduced = False
        while not self.stop.is_set():
            self.phase = "generating"
            self.streaming = delta_state()
            shared = 0
            for old, new in zip(self.previous_request, self.window.messages, strict=False):
                if old != new:
                    break
                shared += 1
            config = self.config
            if self.output_cap:
                limit = min(config.max_tokens, self.output_cap - self.store.stats["completion"])
                if limit < 64:
                    return None
                config = config.model_copy(update={"max_tokens": limit})
            request = self.store.record(
                "request",
                {
                    "delivery": self.window.delivery.state(),
                    "shared_messages": shared,
                    "max_tokens": config.max_tokens,
                    "append": self.window.messages[shared:],
                    "sha256": hashlib.sha256(encode(self.window.messages).encode()).hexdigest(),
                    "estimated": self.window.size(),
                    "messages": len(self.window.messages),
                    "reasoning_field": self.window.field,
                },
                state={"delivery": watermark(self.store)} if self.store.get("delivery") is None else None,
            )
            self.previous_request = list(self.window.messages)
            started = time.monotonic()
            self.inflight = asyncio.create_task(client.generate(self.window.messages, config, self.stream))
            try:
                while not self.inflight.done():
                    done, _ = await asyncio.wait({self.inflight}, timeout=0.4)
                    if not done:
                        # Record unsolicited changes even during a long model response.
                        try:
                            await self.session.refresh()
                        except Exception:
                            self.inflight.cancel()
                            await asyncio.gather(self.inflight, return_exceptions=True)
                            raise
                response = await self.inflight
                response["request"] = request
                response["model"] = self.config.model
                return response
            except asyncio.CancelledError:
                self.partial("interrupted")
                if not self.stop.is_set():
                    raise
                return None
            except GameExited:
                self.partial("game exited")
                raise
            except Exception as exc:
                error = f"{type(exc).__name__} {str(exc)[:800]}"
                self.partial("inference error")
                if context_error(exc) and reduced:
                    raise
                if context_error(exc) and not reduced:
                    self.window.rebuild(self.config, self.session.screen, "server overflow", small=True)
                    reduced = True
                    continue
                if (
                    isinstance(exc, APIStatusError)
                    and exc.status_code < 500
                    and exc.status_code not in {408, 409, 425, 429}
                ):
                    raise
                transient = isinstance(
                    exc, (APIConnectionError, httpx.TransportError, TimeoutError, ConnectionError, APIStatusError)
                )
                persistent = (
                    transient and self.profile.recover_outages and self.profile.retries > 0 and not context_error(exc)
                )
                if retries >= self.profile.retries and not persistent:
                    raise
                delay = min(60, 2 ** min(5, retries) * 2)
                retries += 1
                self.store.record(
                    "retry",
                    {
                        "error": error,
                        "attempt": retries,
                        "seconds": delay,
                        "request": request,
                        "elapsed": time.monotonic() - started,
                    },
                )
                self.phase = "retrying"
                await self.wait(delay)
                if not self.stop.is_set() and await self.session.refresh():
                    self.window.rebuild(self.config, self.session.screen, "display changed during outage")
            finally:
                self.inflight = None
        return None

    async def dispatch(self, name: str, args: Any) -> Data:
        spec = validate(name, args)
        if isinstance(spec, Script):
            return await spec.invoke(self.session, self.stop.is_set)
        if isinstance(spec, Memory):
            return spec.run(self.store)
        if isinstance(spec, Handoff):
            return {"handoff": spec.summary}
        if isinstance(spec, Observation):
            frame = self.session.screen
            if spec.first != 1 or spec.last is not None:
                frame = frame.rows(spec.first, spec.last or len(frame.lines))
            return {"final": frame.describe(max_runs=2000)}
        if isinstance(spec, PlayRequest):
            route = spec.prepare(self.store)
            result = await self.session.batch(compile_steps(route), self.stop.is_set)
            if spec.save_as and result.get("sent") and "interrupted" not in result:
                revision = self.store.put("procedure", spec.save_as, route.model_dump(exclude_defaults=True))
                result["saved"] = {"name": spec.save_as, "revision": revision}
                result["repeat_with_procedure"] = {"action": "run", "name": spec.save_as}
            return result
        assert isinstance(spec, ProcedureRequest)
        outcome = spec.resolve(self.store)
        if isinstance(outcome, Procedure):
            plan = compile_steps(outcome, spec.args, spec.rows)
            if spec.action == "test":
                assert spec.at is not None
                result = await rehearse(self.store, spec.at, plan)
                result["final"] = "Unchanged live screen\n" + self.session.screen.describe()
                return result
            return await self.session.batch(plan, self.stop.is_set, spec.name)
        return outcome

    async def act(self, response: Data) -> str:
        calls = response["calls"]
        assistant = self.store.latest("assistant")
        owner = assistant["id"] if assistant else None
        contents = []
        safe_calls = []
        handoff = ""
        interrupted = ""
        actions = []
        acted = False
        start_grid = self.session.novelty
        if response["finish"] not in {"stop", "tool_calls", "function_call"}:
            interrupted = (
                f"Generation finished with {response['finish']}. No partial commands run. Send a shorter action."
            )
        for call in calls:
            name = call["name"]
            raw = call["arguments"]
            event = self.store.record("tool", {**call, "assistant": owner})
            args: Any = {}
            try:
                args = json.loads(raw or "{}")
                if not isinstance(args, dict):
                    raise ValueError("Tool arguments must be a JSON object")
                if self.stop.is_set() or interrupted or handoff:
                    output = {"skipped": interrupted or "Interrupted or resetting"}
                else:
                    self.phase = "acting"
                    output = await self.dispatch(name, args)
                    if output.get("sent") or name in {"memory", "procedure", "compact", "script"}:
                        acted = True
                    if name == "compact":
                        handoff = output["handoff"]
                    if "interrupted" in output:
                        interrupted = output["interrupted"]
            except (ValueError, TypeError, RecursionError) as exc:
                interrupted = clip(str(exc), 800)
                output = {"error": interrupted}
                args = {}
            except GameExited:
                self.store.record("result", {"tool": event, "name": name, "args": raw, "output": {"exit": True}})
                raise
            safe_calls.append(
                {
                    "name": name or "invalid",
                    "id": call["id"],
                    "arguments": encode(args) if isinstance(args, dict) else "{}",
                }
            )
            key_args = args.get("keys") if name == "play" and isinstance(args, dict) else None
            actions.append(name + encode(key_args if key_args else args))
            result_id = self.store.record(
                "result",
                {
                    "tool": event,
                    "name": name,
                    "args": raw,
                    "output": output,
                    "call": safe_calls[-1],
                    "assistant": owner,
                },
            )
            contents.append(receipt(self.store.event(result_id)))
        self.window.reply(response["content"], safe_calls, contents, response.get("reasoning", ""))
        if interrupted:
            self.window.messages.append(user("Batch stopped. Reassess from the current state. " + interrupted))
        if handoff:
            self.window.rebuild(self.config, self.session.screen, "voluntary", handoff)
        signal = self.guard.track(
            "|".join(actions), self.session.screen, acted, new_grid=start_grid != self.session.novelty
        )
        if signal:
            self.store.record(
                "loop",
                {
                    "response": signal,
                    "action": clip("|".join(actions), 500),
                    "turns_without_new_grid": self.guard.stale,
                },
            )
            if signal == "reset" and not handoff:
                self.window.rebuild(self.config, self.session.screen, "repetition")
            if signal == "pause":
                return "Repetition persisted after recovery. Inspect history or send guidance."
            self.window.messages.append(
                user(
                    f"Repetition detected. {self.guard.stale} turns without a new screen. Recheck your assumptions. "
                    "Look for a different control, leave this menu or choose a new approach to the objective."
                )
            )
        return ""

    async def fire(self) -> None:
        spec = trigger(self.store, self.session.screen)
        if not spec or self.stop.is_set():
            return
        self.phase = "acting"
        raw = spec.model_dump_json(exclude_defaults=True)
        tool = self.store.record("tool", {"name": "script", "arguments": raw, "trigger": True})
        try:
            output = await spec.invoke(self.session, self.stop.is_set)
        except GameExited:
            self.store.record(
                "result", {"tool": tool, "trigger": True, "name": "script", "args": raw, "output": {"exit": True}}
            )
            raise
        if output.get("interrupted"):
            await Script(action="disarm", name=spec.name).invoke(self.session, self.stop.is_set)
        event = self.store.record(
            "result", {"tool": tool, "trigger": True, "name": "script", "args": raw, "output": output}
        )
        self.window.messages.append(user("Triggered program " + spec.name + "\n" + receipt(self.store.event(event))))

    async def run(self) -> str:
        details = manifest(self.config, self.profile)
        prior = self.store.latest("manifest")
        if not prior or prior["body"] != details:
            self.store.record("manifest", details)
        self.session.key_cap = self.key_cap
        client = self.factory(self.profile)
        turns = 0
        try:
            while not self.stop.is_set():
                if reason := self.boundary():
                    return reason
                if await self.session.refresh() and self.window.messages:
                    self.window.messages.append(user("Display changed\n" + self.session.screen.describe()))
                if turns and not self.window.restart and not self.window.delivery.pages:
                    last = self.store.latest("result")
                    if last and not any(
                        key in last["body"]["output"] for key in ("interrupted", "error", "skipped", "handoff")
                    ):
                        await self.fire()
                if reason := self.boundary():
                    return reason
                self.window.prepare(self.config, self.session.screen)
                original = self.session.screen
                response = await self.request(client)
                if not response:
                    break
                complete = response["finish"] in {"stop", "tool_calls", "function_call"} and not self.stop.is_set()
                self.store.record(
                    "assistant", response, state={"delivery": self.window.delivery.state()} if complete else None
                )
                if not complete:
                    self.window.restart = True
                self.streaming = delta_state()
                self.window.account(response["usage"])
                if self.stop.is_set():
                    break
                await self.session.refresh()
                if original != self.session.screen:
                    self.store.record(
                        "interruption", {"reason": "Display changed during generation. Discarded stale actions."}
                    )
                    self.window.messages.append(user("Display changed. Reconsider\n" + self.session.screen.describe()))
                elif reason := await self.act(response):
                    return reason
                turns += 1
                if self.config.turn_limit and turns >= self.config.turn_limit:
                    return f"Reached {turns} turns in this run."
                self.phase = "waiting"
                await self.wait(self.config.delay)
            return "Paused by operator."
        finally:
            self.phase = "idle"
            self.session.key_cap = None
            await client.close()
