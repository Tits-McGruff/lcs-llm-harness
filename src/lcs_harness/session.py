"""Keep the live process, native saves, and journal in step at the terminal boundary."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable

from . import checkpoints, lcs, progress
from .batch import PlayRequest
from .config import Workspace
from .screen import GameExited, Screen, Terminal
from .store import Data, Store
from .windows import WindowsTerminal


class Session:
    def __init__(self, store: Store, workspace: Workspace | None = None):
        self.workspace = workspace or Workspace()
        self.store = store
        self.directory = store.directory / "game"
        self.terminal: Terminal | None = None
        self.lock = asyncio.Lock()
        self.frame: Screen | None = None
        self.frame_id = 0
        checkpoint = store.latest("checkpoint")
        self.saves: dict[str, tuple[int, int]] = {
            name: (values[0], values[1]) for name, values in (checkpoint["body"]["files"] if checkpoint else {}).items()
        }
        self.recent_grids: deque[int] = deque(maxlen=256)
        self.novelty = 0
        self.current_batch: int | None = None
        self.key_cap: int | None = None
        self.last_check = 0.0
        self.startup_restarts = 0

    @property
    def screen(self) -> Screen:
        if self.frame is None:
            raise ValueError("No live terminal")
        return self.frame

    def record(self, frame: Screen, origin: str, key: str | None = None) -> None:
        # Count a changed intermediate screen even when a batch lands back at the same menu.
        grid = hash((frame.lines, frame.runs))
        if grid not in self.recent_grids:
            self.novelty += 1
        self.recent_grids.append(grid)
        self.frame = frame
        self.last_check = time.monotonic()
        self.frame_id = self.store.record(
            "screen", {"screen": frame.as_dict(), "origin": origin, "key": key, "batch": self.current_batch}
        )
        progress.project(self.store, frame, self.frame_id, origin)
        self.check_saves()

    def check_saves(self) -> None:
        try:
            files = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in lcs.saves(self.directory)}
            if self.saves == files:
                return
            versions = checkpoints.archive(self.store, self.directory, files)
        except BlockingIOError, PermissionError, FileNotFoundError:
            # The game can briefly lock a file while autosaving. Retry on the next sample.
            return
        self.store.record("checkpoint", {"files": files, "archived": versions, "screen": self.frame_id})
        self.saves = files

    async def connect(self) -> None:
        if self.terminal and self.terminal.alive():
            await self.refresh()
            return
        await self.detach()
        native = await WindowsTerminal.open(self.directory / lcs.EXECUTABLE, *lcs.SIZE)
        self.terminal = native
        self.store.record("process", {"pid": native.game.pid, "reattached": native.reattached})
        try:
            initial = await lcs.ready(native, native.reattached)
            self.record(initial, "reattach" if native.reattached else "launch")
            if native.reattached or len(self.saves) != 1:
                return
            # Only choose a save when the game confirms its name and position.
            checkpoint = self.store.latest("checkpoint")
            only_name = next(iter(self.saves))[:-4]
            loader = await self.press("Space", "restore")
            if (
                loader.lines[0].startswith(lcs.LOAD)
                and loader.lines[2].casefold() == f"A - {only_name}".casefold()
                and loader.lines[3].startswith("B - NEW GAME")
            ):
                loaded = await self.press("a", "restore")
                if not loaded.lines[0].startswith(lcs.LOAD) and not lcs.at_title(loaded):
                    rolled = checkpoints.restore_operational(self.store, checkpoint)
                    self.store.record(
                        "restore",
                        {
                            "name": only_name,
                            "checkpoint": checkpoint["id"] if checkpoint else None,
                            "rolled_back": rolled,
                        },
                        state={"triggers": {}},
                    )
        except BaseException:
            await self.detach()
            raise

    def check_resume(self) -> None:
        """Recheck even on a second Resume or a reattached process at an unresolved save menu."""
        if not (lcs.at_title(self.screen) or self.screen.lines[0].startswith(lcs.LOAD)):
            return
        if len(self.saves) > 1:
            raise ValueError("Multiple saves found. Take control and choose the correct save.")
        if self.saves:
            raise ValueError("Could not confirm the native save. Take control and load the correct game.")
        if self.store.latest("checkpoint"):
            raise ValueError("The previous save is no longer present. Take control to review the game.")

    async def refresh(self) -> bool:
        async with self.lock:
            if self.terminal:
                now = await self.terminal.read()
                self.last_check = time.monotonic()
                if now != self.frame:
                    self.record(now, "display")
                    return True
            return False

    async def press(self, key: str, origin: str) -> Screen:
        async with self.lock:
            if not self.terminal:
                raise GameExited
            if origin == "agent" and self.key_cap and self.store.stats["keys"] >= self.key_cap:
                raise ValueError("Campaign input budget reached")
            lcs.check_key(self.screen, key)
            self.store.record("input", {"key": key, "origin": origin, "batch": self.current_batch})
            try:
                frame = await self.terminal.press(key)
            finally:
                for transition, elapsed in getattr(self.terminal, "transitions", ()):
                    self.store.record(
                        "screen",
                        {
                            "screen": transition.as_dict(),
                            "origin": origin,
                            "key": key,
                            "batch": self.current_batch,
                            "transient": True,
                            "elapsed": elapsed,
                        },
                    )
            self.record(frame, origin, key)
            return frame

    async def batch(self, request: PlayRequest, stopped: Callable[[], bool], *, command: int | None = None) -> Data:
        keys = request.expand()
        start = self.frame_id
        before = self.store.stats["keys"]
        self.current_batch = self.store.record(
            "batch", {"command": command, **request.model_dump(exclude_defaults=True)}
        )
        try:
            result = await request.execute(
                keys,
                self.screen,
                lambda key: self.press(key, "agent"),
                stopped,
                lambda: bool(getattr(self.terminal, "unsettled", False)),
            )
            if "interrupted" in result:
                self.store.record("interruption", {"batch": self.current_batch, "reason": result["interrupted"]})
            return {**result, "start_screen": start, "end_screen": self.frame_id}
        except GameExited:
            startup = lcs.startup_screen(self.screen)
            self.check_saves()
            if stopped() or self.startup_restarts >= 2 or self.saves or not startup or self.store.latest("checkpoint"):
                raise
            self.startup_restarts += 1
            code = await self.exited()
            status = f" with code 0x{code & 0xFFFFFFFF:08X}" if code else ""
            reason = f"LCS exited{status} during {startup} without a save. Remaining keys dropped."
            self.store.record("interruption", {"batch": self.current_batch, "reason": reason})
            if stopped() or self.saves:
                raise
            await self.connect()
            return {
                "interrupted": reason + " Relaunched. Reassess the title screen.",
                "final": self.screen.describe(),
                "sent": self.store.stats["keys"] - before,
                "start_screen": start,
                "end_screen": self.frame_id,
            }
        finally:
            self.current_batch = None

    async def detach(self) -> None:
        if self.terminal:
            terminal, self.terminal = self.terminal, None
            await terminal.close()
        self.frame = None

    async def exited(self) -> int | None:
        if self.terminal is None:
            # An operator pause can arrive while the startup recovery path is detaching.
            previous = self.store.latest("exit")
            return previous["body"].get("code") if previous else None
        code = await self.terminal.exit_code() if isinstance(self.terminal, WindowsTerminal) else None
        await self.detach()
        self.check_saves()
        self.store.record("exit", {"saves": list(self.saves), "code": code})
        return code

    async def stop(self, force: bool = False) -> None:
        """Leave an unsaveable live menu alone unless the operator explicitly discards it."""
        if not self.terminal:
            if not WindowsTerminal.existing((self.directory / lcs.EXECUTABLE).resolve()):
                return
            await self.connect()
        saving = False
        before = {}
        try:
            await self.refresh()
            saving = lcs.at_base(self.screen)
            before = self.saves.copy()
            key = lcs.exit_key(self.screen)
            if key:
                await self.press(key, "shutdown")
                for _ in range(20):
                    if not self.terminal or not self.terminal.alive():
                        raise GameExited
                    await asyncio.sleep(0.1)
            if force and isinstance(self.terminal, WindowsTerminal):
                await self.terminal.terminate()
                await self.exited()
                return
            raise ValueError(
                "Game paused. Return to base in Take control and Stop to save, or explicitly discard unsaved progress."
            )
        except GameExited:
            code = await self.exited()
            if code:
                raise ValueError(
                    f"LCS exited with code 0x{code & 0xFFFFFFFF:08X}. Check the last native save."
                ) from None
            if saving and (not self.saves or before == self.saves):
                raise ValueError(
                    "Game closed. Could not confirm an updated native save. Check the last checkpoint."
                ) from None
