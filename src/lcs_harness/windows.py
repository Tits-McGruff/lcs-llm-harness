"""Launch an isolated console and connect a disposable reader to it."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

import psutil

from .screen import GameExited, Screen


def image_path(proc: psutil.Process) -> Path:
    path = Path(proc.exe())
    if path.is_absolute():
        return path
    # psutil can lose the drive when Windows restricts device enumeration.
    import ctypes

    import win32api

    handle = win32api.OpenProcess(0x1000, False, proc.pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(buffer))
        if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
            ctypes.c_void_p(int(handle)), 0, buffer, ctypes.byref(size)
        ):
            raise ctypes.WinError()
        return Path(buffer.value)
    finally:
        win32api.CloseHandle(handle)


class WindowsTerminal:
    def __init__(self, game: psutil.Process, bridge: asyncio.subprocess.Process, reattached: bool):
        self.game = game
        self.bridge = bridge
        self.reattached = reattached
        self.unsettled = False
        self.transitions: list[tuple[Screen, float]] = []

    @staticmethod
    def existing(executable: Path) -> psutil.Process | None:
        marker = executable.parent / ".process.json"
        if marker.is_file():
            record = json.loads(marker.read_text())
            try:
                proc = psutil.Process(record["pid"])
                if proc.create_time() == record["created"] and image_path(proc) == executable:
                    return proc
            except psutil.NoSuchProcess:
                pass
        # Also recover a game left between process creation and writing its marker.
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").lower() == executable.name.lower():
                with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                    if image_path(proc) == executable:
                        return proc
        return None

    @classmethod
    async def open(cls, executable: Path, width: int, height: int) -> WindowsTerminal:
        if sys.platform != "win32":
            raise RuntimeError("A Windows host is required for the native console driver")
        executable = executable.resolve(strict=True)
        game = cls.existing(executable)
        reattached = game is not None
        if game is None:
            # The game owns its console, so a dashboard restart cannot take it down.
            game = psutil.Popen(
                [str(executable)],
                cwd=executable.parent,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env={**os.environ, "SDL_AUDIODRIVER": "dummy"},
            )
        marker = executable.parent / ".process.json"
        tmp = marker.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": game.pid, "created": game.create_time()}))
        tmp.replace(marker)
        bridge = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "lcs_harness.win_bridge",
            str(game.pid),
            str(width),
            str(height),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            limit=256 * 1024,
        )
        return cls(game, bridge, reattached)

    def alive(self) -> bool:
        return self.game.is_running()

    async def exit_code(self) -> int | None:
        try:
            return await asyncio.to_thread(self.game.wait, 2)
        except psutil.NoSuchProcess, psutil.TimeoutExpired:
            return None

    async def _request(self, key: str | None) -> Screen:
        self.transitions.clear()
        if not self.alive():
            raise GameExited
        proc = self.bridge
        assert proc.stdin and proc.stdout and proc.stderr
        async with asyncio.timeout(8):
            try:
                proc.stdin.write((json.dumps(key) + "\n").encode())
                await proc.stdin.drain()
                while line := await proc.stdout.readline():
                    data = json.loads(line)
                    if "transition" not in data:
                        break
                    self.transitions.append((Screen.restore(data["transition"]), data["elapsed"]))
            except BrokenPipeError, ConnectionResetError:
                line = b""
            if not line:
                error = (await proc.stderr.read()).decode(errors="replace")
                if not self.alive():
                    raise GameExited
                raise RuntimeError(f"Console bridge closed. {error[-1200:]}")
            data = json.loads(line)
            if data.get("exit"):
                raise GameExited
            self.unsettled = data.get("unsettled", False)
            return Screen.restore(data["screen"])

    async def read(self) -> Screen:
        return await self._request(None)

    async def press(self, key: str) -> Screen:
        return await self._request(key)

    async def close(self) -> None:
        """Detach only. Termination is a distinct, explicit operation."""
        if self.bridge.stdin:
            self.bridge.stdin.close()
        try:
            await asyncio.wait_for(self.bridge.wait(), 3)
        except TimeoutError:
            with suppress(ProcessLookupError):
                self.bridge.kill()
            await self.bridge.wait()

    async def terminate(self) -> None:
        if self.alive():
            self.game.terminate()
            await asyncio.to_thread(self.game.wait, 5)
