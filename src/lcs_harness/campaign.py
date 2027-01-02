"""Operator controls serialize with one writer and one agent per campaign."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import time
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

from . import checkpoints, docker, lcs
from .agent import Agent, delta_state
from .config import Experiment, NewCampaign, Profile, Settings
from .memory import add_document
from .provenance import manifest
from .screen import GameExited, expand_keys
from .session import Session
from .store import Data, Store, catalog, empty_stats
from .workspace import portable


class Campaign:
    def __init__(self, settings: Settings, directory: Path):
        self.settings = settings
        self.id = directory.name
        self.owner = FileLock(directory / ".owner.lock", timeout=0)
        try:
            self.owner.acquire()
        except Timeout as exc:
            raise ValueError("Another harness process controls this campaign") from exc
        self.store = Store(directory)
        self.game = Session(self.store, settings.workspace)
        self.controls = asyncio.Lock()
        self.agent: Agent | None = None
        self.override: Profile | None = None
        self.study_gate: asyncio.Event | None = None
        self.study_stopped = False
        self.task: asyncio.Task | None = None
        self.started: float | None = None
        self.status = self.store.get("status", "ready")
        self.reason = self.store.get("reason", "")
        if self.status in {"running", "starting", "manual"}:
            last = self.store.latest("status")
            runtime = self.store.latest("runtime")
            if self.status == "running" and last and (not runtime or runtime["id"] < last["id"]):
                self.store.record(
                    "runtime", {"seconds": max(0, self.store.get("updated") - last["at"]), "estimated": True}
                )
            self.transition("paused", "Dashboard restarted. Resume or take control to reconnect.")

    def transition(self, status: str, reason: str = "") -> None:
        self.status = status
        self.reason = reason
        self.store.record("status", {"status": status, "reason": reason}, state={"status": status, "reason": reason})

    async def _exit_reason(self) -> str:
        code = await self.game.exited()
        reason = f"LCS exited with code 0x{code & 0xFFFFFFFF:08X}. " if code else "The game closed. "
        return reason + ("Resume from the last native save." if self.game.saves else "No native save is available.")

    async def _drive(self, agent: Agent) -> None:
        status = "paused"
        try:
            reason = await agent.run()
        except GameExited:
            status = "stopped"
            reason = await self._exit_reason()
        except Exception as exc:
            reason = f"{type(exc).__name__} {str(exc)[:800]}"
            self.store.record("error", {"message": reason})
        finally:
            if self.started is not None:
                self.store.record("runtime", {"seconds": time.monotonic() - self.started})
                self.started = None
        self.transition(status, reason)

    async def _pause(self) -> None:
        if self.agent:
            self.agent.interrupt()
        if self.task:
            await self.task
        self.task = None
        self.agent = None

    async def _launch(self, manual: bool = False) -> None:
        self.transition("starting")
        try:
            await self.game.connect()
            if manual:
                self.store.record("manual_boundary", {"screen": self.game.frame_id})
                self.transition("manual")
            else:
                self.game.check_resume()
                self.agent = Agent(self.game, self.override or self.settings.profile(self.store.config.profile))
                self.started = time.monotonic()
                self.transition("running")
                self.task = asyncio.create_task(self._drive(self.agent))
        except GameExited as exc:
            await self.game.exited()
            self.transition("stopped", "LCS exited during launch. Run doctor and check the game directory.")
            raise ValueError(self.reason) from exc
        except Exception as exc:
            self.transition("paused", str(exc)[:800])
            raise

    async def control(self, action: str, *, study: bool = False) -> None:
        async with self.controls:
            if gate := self.study_gate:
                if study:
                    if not gate.is_set() or self.study_stopped:
                        return
                elif action in {"start", "resume"}:
                    if self.status != "running":
                        self.store.record("study_control", {"action": "resume"}, state={"study_hold": False})
                        if self.status != "stopped":
                            self.transition("paused", "Queued for study worker.")
                        gate.set()
                    return
                elif action in {"stop", "discard", "manual", "pause"}:
                    self.store.record("study_control", {"action": action}, state={"study_hold": True})
                    gate.clear()
            if action in ("start", "resume", "manual"):
                if action != "manual" and self.status == "running":
                    return
                await self._pause()
                await self._launch(action == "manual")
            elif action == "pause":
                await self._pause()
                if self.status not in {"paused", "stopped"}:
                    self.transition("paused", "Paused by operator.")
            elif action in {"stop", "discard"}:
                await self._pause()
                try:
                    await self.game.stop(force=action == "discard")
                except ValueError as exc:
                    self.transition("paused" if self.game.terminal else "stopped", str(exc))
                    raise
                self.transition("stopped", "Game closed." if action == "stop" else "Forced stop requested.")
                if not study and self.study_gate:
                    self.study_stopped = True
                    self.study_gate.set()
            else:
                raise ValueError("Unknown control")

    async def manual_keys(self, keys: list[str]) -> None:
        async with self.controls:
            if self.status != "manual":
                raise ValueError("Use Take control before sending keys")
            try:
                await self.game.refresh()
                for key in expand_keys(keys):
                    await self.game.press(key, "operator")
                    if getattr(self.game.terminal, "unsettled", False):
                        break
            except GameExited:
                self.transition("stopped", await self._exit_reason())

    async def sample(self) -> None:
        """Observe delayed redraws during takeover or pause. Never race a control request."""
        if self.controls.locked() or time.monotonic() - self.game.last_check < 0.45:
            return
        async with self.controls:
            if self.status not in {"manual", "paused"} or not self.game.terminal:
                return
            try:
                await self.game.refresh()
            except GameExited:
                self.transition("stopped", await self._exit_reason())
            except (RuntimeError, OSError) as exc:
                await self.game.detach()
                self.transition("paused", f"Console disconnected. {exc}")

    async def amend(self, *, message: str = "", config: Experiment | None = None) -> None:
        async with self.controls:
            if config:
                self.settings.profile(config.profile)
                if self.study_gate and (
                    self.store.config.model != config.model or self.store.config.profile != config.profile
                ):
                    raise ValueError("The study owns its inference worker. Change the model in a new trial.")
            was_running = self.status == "running"
            if was_running:
                await self._pause()
            if config:
                data = config.model_dump()
                self.store.record("config", data, state={"config": data})
            if message.strip():
                self.store.record("message", {"text": message})
            if was_running and self.status != "stopped":
                if self.study_gate:
                    self.transition("paused", "Updated. Queued for study worker.")
                    self.study_gate.set()
                else:
                    await self._launch()

    def info(self) -> Data:
        stats = self.store.stats.copy()
        if self.started is not None:
            stats["runtime"] += time.monotonic() - self.started
        current = self.agent if self.status == "running" else None
        return {
            "id": self.id,
            "config": self.store.get("config"),
            "status": self.status,
            "reason": self.reason,
            "seq": self.store.last_id,
            "stats": stats,
            "progress": self.store.get("progress", {}),
            "triggers": self.store.get("triggers", {}),
            "phase": current.phase if current else self.status,
            "stream": current.streaming if current else delta_state(),
            "context_used": current.window.size() if current and current.window.messages else 0,
            "connected": self.game.terminal is not None,
            "saves": list(self.game.saves)
            if self.game.terminal
            else list((self.store.latest("checkpoint") or {"body": {"files": {}}})["body"]["files"]),
        }

    async def close(self) -> None:
        async with self.controls:
            await self._pause()
            if self.status == "manual":
                self.transition("paused", "Dashboard closed. Reconnect to continue.")
            await self.game.detach()
            self.store.close()
            self.owner.release()


class Registry:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.data_dir.resolve() / "campaigns"
        self.root.mkdir(parents=True, exist_ok=True)
        self.active: dict[str, Campaign] = {}

    def entries(self) -> list[Data]:
        results = []
        for path in self.root.glob("*/history.sqlite3"):
            ident = path.parent.name
            state = catalog(path)
            if "config" not in state:
                continue
            stats = state.setdefault("stats", empty_stats())
            if (campaign := self.active.get(ident)) and campaign.started is not None:
                stats["runtime"] += time.monotonic() - campaign.started
            state["can_copy_save"] = state.get("status") == "stopped" and len(lcs.saves(path.parent / "game")) == 1
            results.append({"id": ident, **state})
        return sorted(results, key=lambda v: v["updated"], reverse=True)

    def get(self, ident: str) -> Campaign:
        if ident in self.active:
            return self.active[ident]
        if (
            len(ident) != 16
            or any(c not in "0123456789abcdef" for c in ident)
            or not (self.root / ident / "history.sqlite3").is_file()
        ):
            raise KeyError("Unknown campaign")
        self.active[ident] = Campaign(self.settings, self.root / ident)
        return self.active[ident]

    def create(self, spec: NewCampaign) -> Campaign:
        profile = self.settings.profile(spec.config.profile)
        source = self.settings.installation
        save = None
        save_name = ""
        if spec.checkpoint_at and not spec.checkpoint_from:
            raise ValueError("An archived save requires checkpoint_from")
        if spec.checkpoint_at and spec.checkpoint_from:
            original = self.get(spec.checkpoint_from)
            save, save_name = checkpoints.selected(original.store, spec.checkpoint_at)
        elif spec.checkpoint_from:
            original = self.get(spec.checkpoint_from)
            if original.status != "stopped" or original.game.terminal or original.controls.locked():
                raise ValueError("Stop the source campaign at base before copying its checkpoint.")
            candidates = lcs.saves(original.game.directory)
            if len(candidates) != 1 or not candidates[0].is_file() or candidates[0].is_symlink():
                raise ValueError("Choose a stopped campaign with exactly one native save.")
            save = candidates[0]
            save_name = save.name
        inherit = []
        parent = None
        source_volume = None
        if spec.inherit_notes or spec.inherit_software or spec.inherit_knowledge:
            if not spec.inherit_from:
                raise ValueError("Choose an experiment to inherit from")
            parent = self.get(spec.inherit_from).store
            inherit = parent.items(values=False)
            if spec.inherit_software:
                source_volume = parent.get("volume")
        manual = ""
        if spec.manual:
            path = source / "docs" / "CrimeSquadManual.txt"
            if not path.is_file():
                raise ValueError("CrimeSquadManual.txt is missing from the game's docs directory")
            manual = path.read_bytes().decode("cp1252", errors="replace")
        directory = self.root / uuid4().hex[:16]
        staging = self.root / (".creating-" + directory.name)
        staging.mkdir()
        try:
            digest = lcs.stage(source, staging / "game")
            save_hash = None
            if save:
                copied = staging / "game" / save_name
                shutil.copyfile(save, copied)
                with copied.open("rb") as stream:
                    save_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            volume = docker.copy_software(self.settings.workspace, source_volume) if source_volume else None
            staging.rename(directory)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        campaign = Campaign(self.settings, directory)
        self.active[campaign.id] = campaign
        data = spec.config.model_dump()
        mode = {
            "checkpoint_from": spec.checkpoint_from,
            "checkpoint_at": spec.checkpoint_at,
            "checkpoint_sha256": save_hash,
            "manual": spec.manual,
            "documents": bool(spec.documents),
            "inherit_from": spec.inherit_from
            if spec.inherit_notes or spec.inherit_software or spec.inherit_knowledge
            else None,
            "inherit_notes": spec.inherit_notes,
            "inherit_knowledge": spec.inherit_knowledge,
            "inherit_software": spec.inherit_software,
        }
        campaign.store.record(
            "created",
            {"config": data, "sha256": digest, "endpoint": profile.label, "version": lcs.VERSION, **mode},
            state={"config": data, "mode": mode, "status": "ready"},
        )
        campaign.store.record("manifest", manifest(spec.config, profile))
        campaign.game.check_saves()
        if volume:
            campaign.store.record(
                "workspace", {"volume": volume, "inherited_from": spec.inherit_from}, state={"volume": volume}
            )
        for entry in inherit:
            assert parent
            if (
                entry["kind"] == "note"
                and (spec.inherit_notes or (spec.inherit_knowledge and entry["name"].startswith("knowledge/")))
            ) or (entry["kind"] == "file" and spec.inherit_software and entry["name"].startswith("software/")):
                value = parent.event(entry["revision"])["body"]["value"]
                if entry["kind"] == "file" and not volume and not portable(entry["name"], value):
                    continue
                campaign.store.put(
                    entry["kind"],
                    entry["name"],
                    value,
                    f"from {spec.inherit_from} revision {entry['revision']}",
                )
        add_document(campaign.store, "manual", manual)
        add_document(campaign.store, "operator", spec.documents)
        return campaign

    async def close(self) -> None:
        for campaign in self.active.values():
            await campaign.close()
        self.active.clear()
