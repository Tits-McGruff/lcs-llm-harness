"""One short-lived, offline Docker command at a time. Only terminal and memory RPCs cross the boundary."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from contextlib import suppress
from pathlib import PurePosixPath
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from . import docker
from .batch import PlayRequest
from .config import Strict
from .memory import Memory, valid_name
from .screen import GameExited, Screen
from .session import Session
from .store import Data, encode


def observation(session: Session, at: int | None) -> Screen:
    if at is None:
        return session.screen
    event = session.store.event(at)
    if event["kind"] != "screen":
        raise ValueError("Use a screen event ID")
    return Screen.restore(event["body"]["screen"])


class History(Strict):
    query: str = Field("", max_length=200)
    before: int | None = Field(None, ge=1, le=2**63 - 1)
    after: int = Field(0, ge=0, le=2**63 - 1)
    limit: int | None = Field(10, ge=1)


class PythonPlay(PlayRequest):
    # Retain the optional precondition for existing Python programs only.
    guard: str | None = None


class File(Strict):
    size: int = Field(ge=0, le=2**63 - 1)
    executable: bool
    modified_ns: int | None = None
    text: str | None = None
    base64: str | None = None

    def checked(self) -> Data:
        if self.text is not None and self.base64 is not None:
            raise ValueError("Expected a single workspace file encoding")
        value = self.model_dump(exclude_none=True)
        if self.text is not None or self.base64 is not None:
            data = self.text.encode() if self.text is not None else base64.b64decode(self.base64 or "", validate=True)
            if len(data) != self.size:
                raise ValueError("Invalid workspace file size")
            value["sha256"] = hashlib.sha256(data).hexdigest()
        return value


def portable(name: str, value: Data) -> bool:
    return name.startswith("software/") and ("text" in value or "base64" in value)


class Command:
    """Host side of the container's line-delimited request/response channel."""

    def __init__(self, game: Session, stop: asyncio.Event, command: str):
        self.game = game
        self.db = db = game.store
        self.stop = stop
        self.command = command
        self.volume = db.get("volume") or "lcs-work-" + uuid4().hex
        self.name = "lcs-cmd-" + uuid4().hex
        self.start = game.frame_id
        self.sent = 0
        self.calls = 0
        self.output = bytearray()
        self.files: set[str] = set()
        self.changes: list[int] = []
        self.previous = {
            f["name"]: f["value"] for f in db.items(file_contents=not db.get("volume")) if f["kind"] == "file"
        }
        self.seed = {} if db.get("volume") else {k: v for k, v in self.previous.items() if portable(k, v)}
        self.seq = db.record(
            "command",
            {
                "command": command,
                "container": self.name,
                "image": docker.image(),
                "memory_mib": game.workspace.memory_mib,
                "cpus": game.workspace.cpus,
                "pids_limit": game.workspace.pids_limit,
                "timeout": game.workspace.timeout,
                "start_screen": self.start,
            },
        )

    async def call(self, op: str, args: Data) -> Any:
        if self.stop.is_set():
            raise ValueError("Operator stopped the command")
        self.calls += 1
        if op == "grid":
            at = args.get("at")
            if at is not None and (type(at) is not int or not 1 <= at < 2**63):
                raise ValueError("Expected a screen ID")
            if at is None:
                await self.game.refresh()
            grid = observation(self.game, at).as_dict()
            grid.pop("title", None)
            return {"id": at or self.game.frame_id, **grid}
        if op == "history":
            request = History.model_validate(args)
            return [
                {
                    "id": row["id"],
                    "text": "\n".join(row["body"]["screen"]["lines"]),
                    "transient": row["body"].get("transient", False),
                }
                for row in self.db.events(
                    kind="screen",
                    query=request.query,
                    before=request.before,
                    after=request.after,
                    limit=min(request.limit or self.db.last_id, self.db.last_id),
                )
            ]
        if op == "memory":
            return Memory.model_validate(args).run(self.db)
        if op != "play":
            raise ValueError("Unknown game call")
        request = PythonPlay.model_validate(args)
        await self.game.refresh()
        if request.guard and request.guard.casefold() not in self.game.screen.text.casefold():
            return {
                "sent": 0,
                "start_screen": self.game.frame_id,
                "end_screen": self.game.frame_id,
                "text": self.game.screen.text,
                "final": self.game.screen.describe(),
                "interrupted": f"Guard needs {request.guard!r} before sending keys.",
            }
        result = await self.game.batch(request, self.stop.is_set, command=self.seq)
        self.sent += result["sent"]
        return {**result, "text": self.game.screen.text}

    def file(self, packet: Data) -> None:
        name = packet.get("name")
        if not isinstance(name, str) or not name or "\0" in name:
            raise ValueError("Invalid workspace name")
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or str(path) != name or not path.parts:
            raise ValueError("Invalid workspace file")
        self.files.add(name)
        if not (packet.get("unchanged") and name in self.previous):
            value = File.model_validate(packet["value"]).checked()
            if value != self.previous.get(name):
                self.changes.append(self.db.put("file", name, value))

    def finish(self, packet: Data) -> Data:
        warning = str(packet.get("warning", ""))[:300]
        if not warning:
            for name in sorted(self.previous.keys() - self.files):
                self.changes.append(self.db.put("file", name, None))
        peak = packet.get("peak_bytes")
        result: Data = {
            "exit_code": int(packet["exit_code"]),
            "file_events": self.changes,
            "peak_bytes": peak if type(peak) is int and peak >= 0 else None,
        }
        if warning:
            result["snapshot_warning"] = warning
        if packet.get("output_file"):
            result["output_file"] = packet["output_file"]
        return result

    async def exchange(self, process: asyncio.subprocess.Process) -> Data:
        reader, writer = process.stdout, process.stdin
        assert reader and writer
        known = {k: [v["sha256"], v["executable"]] for k, v in self.previous.items() if "sha256" in v}
        writer.write(encode({"command": self.command, "seed": self.seed, "known": known}).encode() + b"\n")
        await writer.drain()
        ready = False
        while raw := await reader.readline():
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise ValueError("Malformed message")
            op = row.get("op")
            if not ready:
                if op != "ready":
                    raise ValueError("Missing workspace acknowledgement")
                ready = True
                if self.seed or not self.db.get("volume"):
                    self.db.record(
                        "workspace",
                        {"inherited": sorted(self.seed), "volume": self.volume},
                        state={"volume": self.volume},
                    )
                continue
            if op == "file":
                self.file(row)
                continue
            if op == "exit":
                return self.finish(row)
            if self.stop.is_set():
                return {"interrupted": "Operator stopped the command"}
            args = row.get("args")
            if not isinstance(args, dict) or not isinstance(op, str):
                raise ValueError("Invalid game request")
            try:
                response = {"value": await self.call(op, args)}
            except (ValueError, TypeError, RecursionError) as exc:
                response = {"error": str(exc)[:900]}
            writer.write(encode(response).encode() + b"\n")
            await writer.drain()
        return {
            "interrupted": "Container exited before the command finished. Check output and files before continuing."
        }

    async def capture(self, stream: asyncio.StreamReader):
        while chunk := await stream.read(16384):
            self.output.extend(chunk[: max(0, 65537 - len(self.output))])

    async def run(self) -> Data:
        config = self.game.workspace
        # Docker would silently create an empty replacement on a different engine.
        if self.db.get("volume"):
            try:
                await docker.inspect(config, volume=self.volume)
            except ValueError as exc:
                return {"interrupted": str(exc)}
            if self.stop.is_set():
                return {"interrupted": "Stopped before launch"}
        process = await asyncio.create_subprocess_exec(
            *docker.command(config, self.name, self.volume),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=1024 * 1024,
        )
        assert process.stderr
        capture = asyncio.create_task(self.capture(process.stderr))
        interrupted = asyncio.create_task(self.stop.wait())
        dialog = asyncio.create_task(self.exchange(process))
        try:
            await asyncio.wait(
                [dialog, interrupted],
                timeout=config.timeout + 10 if config.timeout else None,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if interrupted.done() or not dialog.done():
                return {
                    "interrupted": "Operator stopped the command" if self.stop.is_set() else "Shell time limit reached"
                }
            result = dialog.result()
            code = await asyncio.wait_for(process.wait(), 5)
            if code:
                result["exit_code"] = code
                if code == 124 and config.timeout:
                    result["interrupted"] = f"Shell time limit reached ({config.timeout} seconds)"
                elif code == 137:
                    result["interrupted"] = (
                        f"Container killed (SIGKILL). Check Docker events and the {config.memory_mib} MiB memory limit."
                    )
                elif code == 125 and not self.db.get("volume"):
                    result["error"] = "Docker launch failed. Ask the operator to run workspace setup."
            return result
        finally:
            interrupted.cancel()
            if process.returncode is None:
                with suppress(OSError):
                    await docker.remove(config, self.name)
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
            if not dialog.done():
                # Let any key already handed to Windows finish recording its observation.
                with suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(dialog), 4)
                dialog.cancel()
            await asyncio.gather(dialog, interrupted, return_exceptions=True)
            with suppress(TimeoutError):
                await asyncio.wait_for(capture, 4)
                await asyncio.wait_for(process.wait(), 3)


class Shell(Strict):
    command: str = Field(min_length=1)

    async def invoke(self, session: Session, stop: asyncio.Event) -> Data:
        if stop.is_set():
            return {"interrupted": "Stopped before launch"}
        if not self.command.strip() or "\0" in self.command:
            raise ValueError("Supply a nonempty shell command without NUL")
        job = Command(session, stop, self.command)
        begin = time.monotonic()
        try:
            result = await job.run()
        except GameExited:
            session.store.record("execution", {"command": job.seq, "exit": True, "sent": job.sent})
            raise
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
            result = {"interrupted": f"Shell failed ({type(exc).__name__}). Check the current game before retrying."}
        output = job.output[:65536].decode(errors="replace")
        if path := result.get("output_file"):
            output += f"\n[Full output in {path}]"
        elif len(job.output) > 65536:
            output += "\n[Output limited to 64 KiB]"
        result.update(
            sent=job.sent,
            game_calls=job.calls,
            memory_mib=session.workspace.memory_mib,
            start_screen=job.start,
            end_screen=session.frame_id,
            seconds=round(time.monotonic() - begin, 3),
        )
        event = session.store.record(
            "execution", {"command": job.seq, "line": self.command, **result, "output": output}
        )
        if len(output) > 8000:
            output = output[:5500] + f"\n[More in execution #{event}]\n" + output[-2000:]
        if len(result.get("file_events", [])) > 100:
            result["changed_files"] = len(result.pop("file_events"))
        if job.sent or result.get("interrupted"):
            result["final"] = session.screen.describe()
        return {**result, "execution": event, "output": output}


class Trigger(Strict):
    action: Literal["set", "list", "remove"]
    name: str = ""
    command: str = Field("", max_length=2000)
    when: str = Field("", max_length=200)
    times: int = Field(1, ge=1, le=25)

    def apply(self, session: Session) -> Data:
        rules = session.store.get("triggers", {})
        if self.action == "list":
            return {"triggers": rules}
        name = valid_name(self.name)
        if self.action == "set":
            if not self.command.strip() or not self.when.strip() or "\0" in self.command:
                raise ValueError("Supply command and literal screen text in when")
            if name not in rules and len(rules) >= 8:
                raise ValueError("At most eight triggers")
            rules[name] = {
                "when": self.when,
                "command": self.command,
                "remaining": self.times,
                "after": session.frame_id,
            }
        else:
            rules.pop(name, None)
        session.store.record("trigger", self.model_dump(exclude_defaults=True), state={"triggers": rules})
        return {"name": name, "active": name in rules}


def trigger(session: Session) -> tuple[str, Shell] | None:
    """Consume once before dispatch. Never retry a trigger whose outcome is unknown."""
    rules = session.store.get("triggers", {})
    for name, rule in list(rules.items()):
        if rule["after"] >= session.frame_id or rule["when"].casefold() not in session.screen.text.casefold():
            continue
        if rule["after"] and observation(session, rule["after"]) == session.screen:
            continue
        rule["remaining"] -= 1
        rule["after"] = session.frame_id
        if not rule["remaining"]:
            del rules[name]
        session.store.record(
            "trigger",
            {"fired": name, "screen": session.frame_id, "remaining": rule["remaining"]},
            state={"triggers": rules},
        )
        return name, Shell(command=rule["command"])
    return None
