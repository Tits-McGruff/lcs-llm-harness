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

from .batch import PlayRequest
from .config import Profile
from .context import LoopGuard, Window, clip, user
from .delivery import receipt, watermark
from .inference import Inference
from .memory import Memory
from .provenance import manifest
from .qualification import adapter
from .screen import GameExited
from .session import Session
from .store import Data, encode
from .tools import Handoff, Observation, validate
from .workspace import Shell, Trigger, observation, trigger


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
        previous = self.store.latest("assistant")
        self.last_length: Data = {}
        if (
            previous
            and previous["body"].get("finish") == "length"
            and not any(
                (self.store.latest(kind) or {}).get("id", 0) > previous["id"]
                for kind in ("manual_boundary", "message", "config", "restore")
            )
        ):
            # A lease change does not erase an unfinished turn.
            self.last_length = previous["body"]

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
            # Keep transport retries identical. Only a completed, truncated
            # generation advances the recovery seed, even across worker leases.
            retry = self.last_length.get("length_streak", 1) if self.last_length else 0
            seed = config.seed if config.seed is not None else self.profile.extra_body.get("seed")
            if retry and type(seed) is int and seed >= 0:
                seed = (seed + retry) % (2**31)
                config = config.model_copy(update={"seed": seed})
            if self.output_cap:
                limit = min(config.max_tokens, self.output_cap - self.store.stats["completion"])
                if limit < 64:
                    return None
                config = config.model_copy(update={"max_tokens": limit})
            prompt_hash = hashlib.sha256(encode(self.window.messages).encode()).hexdigest()
            request = self.store.record(
                "request",
                {
                    "delivery": self.window.delivery.state(),
                    "shared_messages": shared,
                    "max_tokens": config.max_tokens,
                    "seed": seed,
                    "length_retry": retry,
                    "append": self.window.messages[shared:],
                    "sha256": prompt_hash,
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
                if response["finish"] == "length":
                    prior = self.last_length
                    identical = (
                        prior.get("prompt_sha256") == prompt_hash
                        and not response["calls"]
                        and not prior.get("calls")
                        and all(prior.get(k) == response.get(k) for k in ("reasoning", "content"))
                    )
                    response.update(
                        length_streak=retry + 1,
                        prompt_sha256=prompt_hash,
                        identical_truncations=prior.get("identical_truncations", 1) + 1 if identical else 1,
                    )
                    self.last_length = response
                else:
                    self.last_length = {}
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
        if isinstance(spec, Shell):
            return await spec.invoke(self.session, self.stop)
        if isinstance(spec, Trigger):
            return spec.apply(self.session)
        if isinstance(spec, Memory):
            return spec.run(self.store)
        if isinstance(spec, Handoff):
            return {"handoff": spec.summary}
        if isinstance(spec, Observation):
            frame = observation(self.session, spec.at)
            if spec.first != 1 or spec.last is not None:
                frame = frame.rows(spec.first, spec.last or len(frame.lines))
            return {"final": frame.describe(max_runs=2000)}
        assert isinstance(spec, PlayRequest)
        return await self.session.batch(spec, self.stop.is_set)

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
                    if output.get("sent") or name in {"memory", "trigger", "compact", "shell"}:
                        acted = True
                    if name == "compact":
                        handoff = output["handoff"]
                    if "interrupted" in output:
                        interrupted = output["interrupted"]
                    elif name == "shell" and output.get("exit_code"):
                        interrupted = (
                            f"Shell exited with status {output['exit_code']}. Inspect output before continuing."
                        )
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
                    "response": signal if self.config.prompt_mode == "guided" else "observed",
                    "action": clip("|".join(actions), 500),
                    "turns_without_new_grid": self.guard.stale,
                },
            )
            if self.config.prompt_mode != "guided":
                return ""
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
        if self.stop.is_set() or not (firing := trigger(self.session)):
            return
        name, spec = firing
        self.phase = "acting"
        raw = spec.model_dump_json()
        tool = self.store.record("tool", {"name": "shell", "arguments": raw, "trigger": name})
        try:
            output = await spec.invoke(self.session, self.stop)
        except GameExited:
            self.store.record(
                "result", {"tool": tool, "trigger": name, "name": "shell", "args": raw, "output": {"exit": True}}
            )
            raise
        if output.get("interrupted") or output.get("error") or output.get("exit_code"):
            Trigger(action="remove", name=name).apply(self.session)
        event = self.store.record(
            "result", {"tool": tool, "trigger": name, "name": "shell", "args": raw, "output": output}
        )
        self.window.messages.append(user("Triggered command " + name + "\n" + receipt(self.store.event(event))))

    async def native_run(self) -> str:
        """Use the same leased worker as a study, scoped to this Start/Resume."""
        profile = self.profile
        assert profile.native_config and profile.native
        native, setup = adapter(profile.native_config)
        spec = setup["models"][profile.native]
        if self.config.model != spec["id"]:
            raise ValueError(f"This worker serves {spec['id']}. Select that model in campaign settings.")
        loop = asyncio.get_running_loop()
        folder = self.store.directory.parent.parent / "native" / f"{self.store.directory.name}-{self.store.last_id}"

        async def play(port: int, backend: Data) -> str:
            if self.stop.is_set():
                return "Paused by operator."
            if backend["allocated_context"] < self.config.context:
                raise ValueError("Requested context exceeds measured native allocation")
            self.store.record("backend", backend)
            # A lost owned worker cannot recover at its ephemeral endpoint.
            self.profile = profile.model_copy(
                update={
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "native": None,
                    "native_config": None,
                    "recover_outages": False,
                }
            )
            return await self.play()

        def workload(port: int, backend: Data) -> dict[str, str]:
            return {"reason": asyncio.run_coroutine_threadsafe(play(port, backend), loop).result()}

        waiting = ""
        while not self.stop.is_set():
            self.phase = "loading"
            try:
                result = await asyncio.to_thread(native.run_case, setup["config"], spec, folder, workload)
            except RuntimeError as exc:
                if type(exc).__name__ != "Busy" or self.profile is not profile:
                    raise
                reason = str(exc)
            else:
                if not result.get("error"):
                    return result["workload"]["reason"]
                reason = result["error"]
                if not result.get("admission_deferred") or self.profile is not profile:
                    raise RuntimeError(reason)
            # Only retry when no workload has started. No input can be replayed.
            self.phase = "waiting for GPU"
            if not waiting:
                self.store.record("admission", {"reason": reason})
                waiting = reason
            await self.wait(45)
        return "Paused by operator."

    async def run(self) -> str:
        if self.profile.native_config:
            return await self.native_run()
        return await self.play()

    async def play(self) -> str:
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
                    if (
                        last
                        and not last["body"]["output"].get("exit_code")
                        and not any(
                            key in last["body"]["output"] for key in ("interrupted", "error", "skipped", "handoff")
                        )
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
                elif response.get("identical_truncations", 0) >= 3:
                    return "Repeated identical output truncation. No partial calls ran. Review the output budget."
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
