"""Everything the harness has to know about this particular game."""

import asyncio
import hashlib
import os
import re
import shutil
import time
from pathlib import Path

from .screen import Screen, Terminal

EXECUTABLE = "crimesquad.exe"
VERSION = "4.12.68"
TITLE = "Press ESC now to quit."
FOUNDER = "The Founder of the Liberal Crime Squad"
LOAD = "Choose a Save File"
BASE = "X - Live to fight EVIL another day"
SIZE = 80, 25


def discover() -> Path | None:
    if directory := os.getenv("LCS_GAME_DIR"):
        return Path(directory).expanduser()
    return None


def check(source: Path) -> str:
    for name in [
        EXECUTABLE,
        "pdcurses.dll",
        "SDL2.dll",
        "SDL2_mixer.dll",
        "art/newspic.cpc",
        "art/newgame/founderQuestions.txt",
    ]:
        if not (source / name).is_file():
            raise ValueError(f"Missing {source / name}. Set game_dir in harness.local.toml.")
    with (source / EXECUTABLE).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(source: Path, dest: Path) -> str:
    digest = check(source)
    dest.mkdir(parents=True, exist_ok=False)
    # No scores, logs, saves, source, or soundtrack. Keep game data private to this campaign.
    for path in [source / EXECUTABLE, *source.glob("*.dll")]:
        shutil.copyfile(path, dest / path.name)
    shutil.copytree(source / "art", dest / "art", ignore=shutil.ignore_patterns("ogg", "midi"))
    # Leave autosave on and never opt in to a system-wide ClearType change.
    (dest / "init.txt").write_text("pagekeys=brackets\n", encoding="ascii")
    return digest


def saves(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("*.dat") if "score" not in p.name.lower() and p.stat().st_size)


def at_base(frame: Screen) -> bool:
    return len(frame.lines) == 25 and BASE in frame.lines[23] and "FREE SPEECH" in frame.lines[22]


def startup_screen(frame: Screen) -> str | None:
    if TITLE in frame.text:
        return "title"
    if FOUNDER in frame.text and "HISTORY:" in frame.text and "when ready to begin" in frame.text:
        return "founder setup"
    return None


def exit_key(frame: Screen) -> str | None:
    if at_base(frame):
        return "x"
    if TITLE in frame.text or frame.lines[0].startswith(LOAD):
        return "Esc"
    return None


def check_key(frame: Screen, key: str) -> None:
    # The game uses the world name as a Windows filename. Never send path syntax here.
    if "name for the save file" in frame.text.lower() or frame.lines[0].startswith("In what world"):
        if key not in {"Enter", "Backspace", "Space"} and not re.fullmatch(r"[a-zA-Z0-9 _-]", key):
            raise ValueError("Use a simple save name with letters, digits, spaces, - or _")
        if key == "Enter":
            name = frame.lines[2].strip().lower()
            if not name or "score" in name or re.fullmatch(r"con|aux|prn|nul|com\d|lpt\d", name):
                raise ValueError("Choose a nonempty, non-reserved save name without 'score'")


async def ready(terminal: Terminal, reattached: bool, timeout: float = 20) -> Screen:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        screen = await terminal.read()
        if (reattached and screen.text.strip() and VERSION in screen.title) or TITLE in screen.text:
            if VERSION not in screen.title:
                raise ValueError(f"Expected LCS {VERSION}, found {screen.title!r}")
            return screen
        await asyncio.sleep(0.08)
    raise TimeoutError("LCS did not reach its title screen. Check the game files and runtime dependencies.")
