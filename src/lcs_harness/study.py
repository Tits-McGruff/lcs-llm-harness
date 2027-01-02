"""Resumable, single-writer studies using the same campaigns as the dashboard."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import date
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator

from . import docker, lcs
from .campaign import Campaign, Registry
from .config import Experiment, NewCampaign, Profile, Strict
from .evaluate import report, trial_outcome
from .progress import observe
from .provenance import build
from .qualification import digest
from .store import Data, encode

DONE_OUTCOMES = {"victory", "budget_exhausted", "stopped"}


class Budget(Strict):
    seconds: int = Field(ge=1, le=86400)
    turns: int = Field(ge=1, le=1_000_000)
    output: int = Field(ge=64, le=100_000_000)
    days: int | None = Field(None, ge=1, le=10000)
    keys: int | None = Field(None, ge=1, le=1_000_000)
    recoveries: int = Field(1, ge=0, le=5)


class Arm(Strict):
    label: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    campaign: NewCampaign
    native: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    inherit_trial: str | None = None
    budget: Budget | None = None


class Study(Strict):
    name: str = Field(min_length=1, max_length=32)
    budget: Budget
    arms: list[Arm] = Field(min_length=1, max_length=200)
    seeds: list[int] = Field(min_length=1, max_length=100)
    slice_seconds: int = Field(300, ge=0)

    @model_validator(mode="after")
    def order(self) -> Self:
        existing = set()
        for a in self.arms:
            if a.label in existing or (a.inherit_trial and a.inherit_trial not in existing):
                raise ValueError("Use unique arm labels and put parent arms first")
            if a.inherit_trial and a.campaign.inherit_from:
                raise ValueError("Choose a parent arm or a fixed library, not both")
            if a.campaign.config.turn_limit:
                raise ValueError("Set turns in budget")
            existing.add(a.label)
        if any(not 0 <= s <= 2**31 - 1 for s in self.seeds) or len(set(self.seeds)) != len(self.seeds):
            raise ValueError("Use unique nonnegative 31-bit seeds")
        return self

    def schedule(self):
        for index, seed in enumerate(self.seeds):
            # Alternate order when there is no parent dependency.
            reverse = index % 2 and not any(arm.inherit_trial for arm in self.arms)
            for arm in reversed(self.arms) if reverse else self.arms:
                yield f"{index + 1:03}-{arm.label}", seed, arm


def durable(path: Path, data: Data) -> None:
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(encode(data), encoding="utf-8")
    temp.replace(path)


def load(path: Path) -> Data:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


def compact(result: Data) -> Data:
    return {
        k: result[k]
        for k in (
            "reason",
            "outcome",
            "length_token_fraction",
            "active_seconds",
            "wall_seconds",
            "prefill",
            "stats",
            "first_base",
            "last_base",
            "trial",
            "last_observed",
            "milestones",
            "manual",
            "segment_start",
            "change",
            "days",
            "generation_tps",
            "audits",
            "audit_records",
            "software_attribution",
            "cache_fraction",
            "unpaired_tools",
            "unconfirmed_inputs",
            "initial_grid",
        )
    }


def stop_reason(campaign: Campaign, limits: Budget, start_date: str | None) -> str:
    stats = campaign.store.stats
    current = campaign.store.get("progress", {})
    if current.get("ending"):
        return current["ending"]["outcome"]
    if stats["turns"] >= limits.turns:
        return "turn budget"
    if limits.output - stats["completion"] < 64:
        return "output budget"
    if limits.keys and stats["keys"] >= limits.keys:
        return "input budget"
    if limits.days and start_date and current.get("base"):
        days = (date.fromisoformat(current["base"]["date"]) - date.fromisoformat(start_date)).days
        if days >= limits.days:
            return "game day budget"
    return ""


class Trial:
    def __init__(
        self, registry: Registry, root: Path, study: Study, name: str, seed: int, arm: Arm, model: str | None = None
    ):
        self.registry = registry
        self.directory = root / name
        self.status = self.directory / "status.json"
        self.name = name
        self.arm = arm
        self.native = arm.native
        self.limits = arm.budget or study.budget
        self.study = study
        self.seed = seed
        self.info: Data = load(self.status)
        if self.info.get("id"):
            self.c = registry.get(self.info["id"])
            event = self.c.store.latest("trial")
            if event and (
                event["body"]["trial"] != name or event["body"]["study_sha256"] != digest(study.model_dump())
            ):
                raise ValueError("The campaign journal belongs to a different trial")
        else:
            values = arm.campaign.model_dump()
            experiment = values.pop("config")
            if arm.inherit_trial:
                parent = root / (name.split("-")[0] + "-" + arm.inherit_trial)
                state = load(parent / "status.json")
                if state.get("state") != "done":
                    raise ValueError("Missing completed parent trial")
                values["inherit_from"] = state["id"]
            experiment.update(name=f"{study.name} {name}", seed=seed)
            if model:
                experiment["model"] = model
            spec = NewCampaign(config=Experiment.model_validate(experiment), **values)
            self.c = registry.create(spec)
            self.save(id=self.c.id, state="ready", attempts=0, active=0.0, recoveries=0)
        mode = self.c.store.get("mode", {})
        if source := mode.get("checkpoint_from"):
            # A later save of the parent must not silently change a matched experiment.
            pin = root / ("source-" + digest([source, mode.get("checkpoint_at")]) + ".json")
            start = {"checkpoint": mode["checkpoint_sha256"]}
            if pin.exists() and load(pin) != start:
                raise ValueError("Source save changed during the study. Use the archived checkpoint in a new plan.")
            durable(pin, start)
        self.permit = asyncio.Event()
        self.c.study_gate = self.permit
        if not self.c.store.get("study_hold", self.info["state"] == "operator"):
            self.permit.set()
        if not self.c.store.latest("trial"):
            self.c.store.record(
                "trial",
                {
                    "trial": name,
                    "study": study.name,
                    "seed": seed,
                    "arm": arm.label,
                    "native": arm.native,
                    "budget": self.limits.model_dump(),
                    "study_sha256": digest(study.model_dump()),
                    "workspace": {
                        "image": docker.image(),
                        "memory_mib": registry.settings.workspace.memory_mib,
                        "cpus": registry.settings.workspace.cpus,
                        "pids_limit": registry.settings.workspace.pids_limit,
                        "timeout": registry.settings.workspace.timeout,
                    },
                },
            )

    def save(self, **updates) -> None:
        self.info.update(updates)
        durable(self.status, self.info)

    def budget(self) -> str:
        return stop_reason(self.c, self.limits, self.info.get("date"))

    def consumed(self) -> float:
        db = self.c.store
        # A crash can miss the last runtime event. Charge up to the last durable event.
        last = db.latest("status")
        spent = db.stats["runtime"]
        if last and last["body"]["status"] == "running":
            spent += max(0, db.get("updated") - last["at"])
        return max(spent, self.info.get("active", 0.0))

    async def play(self, profile: Profile | None = None, backend: Data | None = None) -> Data:
        c = self.c
        if c.store.latest("trial_end"):
            return await self.finish("already recorded")
        if not self.permit.is_set() or c.study_stopped:
            return {"state": "operator"}
        spent = self.consumed()
        if spent >= self.limits.seconds or self.budget():
            return await self.finish(self.budget() or "wall budget")
        if backend:
            previous = c.store.latest("backend")
            if previous and any(
                previous["body"][k] != backend[k] for k in ("weights", "template_sha256", "settings", "binary_sha256")
            ):
                raise ValueError("Native model, allocation or template changed within a trial")
            if backend["allocated_context"] < c.store.config.context:
                raise ValueError("Requested context exceeds measured native allocation")
            c.store.record("backend", backend)
        self.save(state="playing", attempts=self.info["attempts"] + 1)
        async with c.controls:
            if not self.permit.is_set() or c.study_stopped:
                return {"state": "operator"}
            await c.game.connect()
        if not c.store.latest("start_grid"):
            frame = c.game.screen
            grid = hashlib.sha256(encode([frame.lines, frame.runs]).encode()).hexdigest()
            save = c.store.get("mode", {}).get("checkpoint_sha256")
            if save:
                if not lcs.at_base(frame):
                    raise ValueError("Expected a restored starting base")
                fingerprint = self.directory.parent / ("start-" + save + ".json")
                if fingerprint.exists() and load(fingerprint)["grid"] != grid:
                    raise ValueError("The same checkpoint produced different starting screens")
                durable(fingerprint, {"grid": grid})
            c.store.record(
                "start_grid",
                {
                    "screen": c.game.frame_id,
                    "grid": grid,
                    "checkpoint": save,
                    "date": c.store.get("progress", {}).get("base", {}).get("date"),
                },
            )
        start = c.store.latest("start_grid")
        assert start
        self.save(date=start["body"].get("date"))
        c.override = profile
        deadline = self.limits.seconds - spent
        began = time.monotonic()
        await c.control("start", study=True)
        if not self.permit.is_set() or c.study_stopped:
            c.override = None
            self.save(state="operator")
            return {"state": "operator"}
        agent = c.agent
        task = c.task
        assert agent and task

        def boundary() -> str:
            if self.native and self.study.slice_seconds and time.monotonic() - began >= self.study.slice_seconds:
                return "lease slice"
            return self.budget()

        agent.boundary = boundary
        agent.output_cap = self.limits.output
        agent.key_cap = self.limits.keys
        # Relinquish a lease between turns, never in the middle of a tool call.
        finished, _ = await asyncio.wait([task], timeout=deadline)
        if not finished:
            agent.interrupt()
        await asyncio.shield(task)
        used = spent + time.monotonic() - began
        self.save(active=used)
        c.override = None
        async with c.controls:
            if c.agent is not agent or c.status == "manual" or not self.permit.is_set() or c.study_stopped:
                self.save(state="operator")
                return {"state": "operator"}
        if reason := self.budget():
            return await self.finish(reason)
        if used >= self.limits.seconds:
            return await self.finish("wall budget")
        if c.reason == "lease slice":
            self.save(state="yielded")
            return {"state": "yielded"}
        exit_event = c.store.latest("exit")
        recoverable = bool(c.status == "stopped" and c.game.saves and exit_event and exit_event["body"].get("code"))
        connection = bool(
            self.native
            and c.reason.startswith(("APIConnectionError", "APITimeoutError", "ConnectionError", "TimeoutError"))
        )
        if (c.reason.startswith("Repetition") or recoverable or connection) and self.info[
            "recoveries"
        ] < self.limits.recoveries:
            self.save(state="recover", recoveries=self.info["recoveries"] + 1)
            c.store.record("recovery", {"reason": c.reason, "attempt": self.info["recoveries"]})
            return {"state": "recover"}
        if self.native:
            # The monitor can supply the actual failure after the worker exits.
            return {"state": "finished", "reason": c.reason or c.status}
        return await self.finish(c.reason or c.status)

    async def finish(self, reason: str, *, failed: bool = False) -> Data:
        c = self.c
        if not self.permit.is_set() or c.study_stopped:
            self.save(state="operator")
            return {"state": "operator"}
        if previous := c.store.latest("trial_end"):
            reason = previous["body"]["reason"]
        else:
            exit_event = c.store.latest("exit") if c.status == "stopped" else None
            last_input = c.store.latest("input")
            last_result = c.store.latest("result")
            agent_exit = bool(
                last_input
                and last_result
                and last_input["body"]["origin"] == "agent"
                and last_result["body"]["output"].get("exit")
                and last_result["body"].get("tool")
                and last_result["body"]["tool"] < last_input["id"] < last_result["id"]
            )
            error = c.store.latest("error")
            outcome = trial_outcome(
                reason,
                failed or bool(error and error["body"].get("message") == reason),
                exit_event["body"] if exit_event else None,
                agent_exit,
            )
            c.store.record(
                "trial_end",
                {
                    "reason": reason,
                    "outcome": outcome,
                    "failed": outcome not in DONE_OUTCOMES,
                    "backend_failure": failed,
                    "active_seconds": self.consumed(),
                    "screen": c.game.frame_id,
                },
            )
        if c.game.terminal:
            try:
                # Only leave recognized read-only views, never confirm a selection.
                async with c.controls:
                    for _ in range(2):
                        await c.game.refresh()
                        frame = c.game.screen
                        if (
                            not self.permit.is_set()
                            or frame.cursor
                            or getattr(c.game.terminal, "unsettled", False)
                            or observe(frame).get("view") not in {"roster", "review", "agenda"}
                        ):
                            break
                        await c.game.press("Enter", "cleanup")
                await c.control("stop", study=True)
            except ValueError as exc:
                self.save(cleanup=str(exc))
        summary = self.analyze()
        outcome = summary["outcome"]
        state = "done" if outcome in DONE_OUTCOMES else "failed"
        if state == "failed":
            self.info["error"] = reason
        self.save(state=state, outcome=outcome, summary=summary, live_menu=c.game.terminal is not None)
        c.study_gate = None
        return {"state": state, "summary": summary}

    def analyze(self) -> Data:
        result = report(self.c.store.directory / "history.sqlite3")
        durable(self.directory / "report.json", result)
        return compact(result)


def initialize(folder: Path, plan: Study) -> None:
    spec = folder / "study.json"
    if spec.exists() and load(spec) != plan.model_dump():
        raise ValueError("Settings changed. Choose a new study folder.")
    durable(spec, plan.model_dump())
    if not (folder / "build.json").exists():
        durable(folder / "build.json", build())
