"""Repeat founder acceptance in fresh copies. No save, model, or game modification."""

import argparse
import asyncio
import itertools
import random
import shutil
import tempfile
import time
from pathlib import Path

from lcs_harness import lcs
from lcs_harness.config import Settings
from lcs_harness.screen import GameExited
from lcs_harness.store import Data, encode
from lcs_harness.windows import WindowsTerminal


async def trial(source: Path, root: Path, soundtrack: bool, delay: float) -> Data:
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="founder-", dir=root) as location:
        directory = Path(location) / "game"
        result: Data = {"sha256": lcs.stage(source, directory), "soundtrack": soundtrack, "delay": delay}
        if soundtrack:
            for folder in ("ogg", "midi"):
                if (source / "art" / folder).is_dir():
                    shutil.copytree(source / "art" / folder, directory / "art" / folder)
        terminal = await WindowsTerminal.open(directory / lcs.EXECUTABLE, *lcs.SIZE)
        try:
            await lcs.ready(terminal, False)
            for key in ("Space", "T", "Enter", "Space", "Space", "Space"):
                frame = await terminal.press(key)
                if lcs.startup_screen(frame) == "founder setup":
                    break
            if lcs.startup_screen(frame) != "founder setup":
                raise ValueError("Unexpected launch sequence")
            names = [frame.lines[n][2:30].strip() for n in (7, 9, 11, 15)]
            result.update(fields=names, non_ascii=not "".join(names).isascii())
            await asyncio.sleep(delay)
            screen = await terminal.press("Space")
            if "My Traumatic Childhood" not in screen.text:
                await asyncio.sleep(0.6)
                screen = await terminal.read()
            result.update(success="My Traumatic Childhood" in screen.text, transitions=len(terminal.transitions))
        except GameExited:
            result.update(success=False, code=await terminal.exit_code())
        finally:
            if terminal.alive():
                await terminal.terminate()
            await terminal.close()
    return {**result, "seconds": round(time.monotonic() - start, 3)}


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path("harness.local.toml"))
    p.add_argument("--blocks", type=int, default=3)
    p.add_argument("--output", type=Path, default=Path("var/experiments/founder.ndjson"))
    p.add_argument("--both-audio-layouts", action="store_true")
    args = p.parse_args()
    cfg = Settings.load(args.config.resolve())
    root = Path(".tooling").resolve()
    root.mkdir(exist_ok=True)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    rng = random.Random(100)
    treatments = list(itertools.product([True, False] if args.both_audio_layouts else [False], [0.0, 0.65]))
    with args.output.open("x", encoding="utf-8") as f:
        for block in range(args.blocks):
            rng.shuffle(treatments)
            for audio, delay in treatments:
                row = await trial(cfg.installation, root, audio, delay)
                print(encode({"block": block, **row}), file=f, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
