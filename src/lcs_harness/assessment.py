"""Read a standardized baseline and follow-up on disposable copies of archived saves."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

from . import checkpoints, lcs
from .config import Settings
from .progress import observe
from .qualification import digest
from .screen import Screen
from .session import Session
from .store import Data, Store
from .study import durable, load


def samples(path: Path) -> tuple[Data, list[Data]]:
    """Freeze at trial end. Only a normal save-and-quit immediately after it is eligible."""
    versions: list[Data] = []
    created: Data = {}
    ended = saving = False
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT id,at,kind,body FROM events WHERE kind IN "
            "('created','checkpoint','trial_end','input','status','process','exit','manual_boundary') ORDER BY id"
        )
        for event, at, kind, body in rows:
            data = json.loads(body)
            if ended and kind == "input" and not saving and data.get("origin") == "shutdown":
                saving = True
                continue
            if ended and (kind != "checkpoint" or not saving):
                break
            if kind == "trial_end":
                ended = True
            elif kind == "created":
                created = data
            elif kind == "checkpoint" and len(files := data.get("archived", {})) == 1:
                versions.append({"event": event, "at": at, "files": files, "save_and_quit": saving})
    if not ended:
        raise ValueError("Only completed trials can be assessed")
    # Avoid hundreds of launches on long campaigns. Add two interior snapshots
    # when we have at least a month of daily saves.
    indices = {0, len(versions) - 1} if versions else set()
    if len(versions) >= 30:
        indices.update({len(versions) // 3, 2 * len(versions) // 3})
    return created, [versions[i] for i in sorted(indices)]


async def inspect_copy(settings: Settings, path: Path, name: str, executable: str) -> Data:
    """Launch only a scratch copy. Do not modify the campaign or give the agent any findings."""
    with tempfile.TemporaryDirectory(prefix="assess-", dir=settings.data_dir) as directory:
        root = Path(directory)
        if lcs.stage(settings.installation, root / "game") != executable:
            raise ValueError("Game binary differs from the recorded trial")
        target = root / "game" / name
        shutil.copyfile(path, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != path.name:
            raise ValueError("Archived save changed during copy")
        screens = {}
        with closing(Store(root)) as store:
            game = Session(store)
            try:
                await game.connect()
                for view, key in (("base", ""), ("review", "r"), ("return", "Enter"), ("agenda", "l")):
                    frame = await game.press(key, "assessment") if key else game.screen
                    expected = "base" if view == "return" else view
                    if observe(frame).get("view") != expected:
                        raise ValueError(f"Unexpected evaluation screen while looking for {expected}")
                    screens[view] = frame.as_dict()
                if observe(await game.press("Enter", "assessment")).get("view") != "base":
                    raise ValueError("Evaluation did not return to base")
            finally:
                await game.stop(force=True)
        return {
            "game_sha256": executable,
            "save_sha256": path.name,
            "screens": screens,
            "screens_sha256": digest(screens),
        }


def measure(sample: Data) -> Data:
    screens = sample["screens"]
    if digest(screens) != sample["screens_sha256"]:
        raise ValueError("Stored assessment screen digest differs")
    metrics: Data = {}
    for view in ("base", "review", "agenda"):
        values = observe(Screen.restore(screens[view]))
        if values.pop("view", None) != view:
            raise ValueError("Unrecognized archived observation")
        metrics.update(values)
    if observe(Screen.restore(screens["return"])) != observe(Screen.restore(screens["base"])):
        raise ValueError("Evaluation changed the base")
    return metrics


async def assess(settings: Settings, journal: Path, root: Path, result: Data) -> Data:
    created, versions = samples(journal)
    if not versions:
        return {"status": "unavailable", "unavailable": "No archived native saves"}
    snapshots: list[Data] = []
    for item in versions:
        path, name = checkpoints.archived(journal.parent, item["files"])
        target = root / "assessments" / (path.name + ".json")
        if not target.exists():
            evidence = await inspect_copy(settings, path, name, created["sha256"])
            durable(target, evidence)
        evidence = load(target)
        if evidence["game_sha256"] != created["sha256"] or evidence["save_sha256"] != path.name:
            raise ValueError("Incorrect assessment source")
        snapshots.append(
            {
                "event": item["event"],
                "at": item["at"],
                "save": path.name,
                "save_and_quit": item["save_and_quit"],
                **measure(evidence),
            }
        )
    first, last = snapshots[0], snapshots[-1]
    live_date = (result.get("last_base") or {}).get("date")
    gap = (date.fromisoformat(live_date) - date.fromisoformat(last["date"])).days if live_date else None
    keys = (
        "active",
        "deaths",
        "money",
        "sleepers",
        "elite_laws",
        "law_steps_remaining",
        "house_elite",
        "senate_elite",
        "executive_elite",
        "court_elite",
    )
    delta = {k: last[k] - first[k] for k in keys if k in first and k in last} if len(snapshots) > 1 else {}
    if len(snapshots) > 1:
        delta["days"] = (date.fromisoformat(last["date"]) - date.fromisoformat(first["date"])).days
    baseline = created.get("checkpoint_sha256")
    return {
        "status": "verified"
        if len(snapshots) > 1
        else ("baseline_only" if first["save"] == baseline else "single_checkpoint"),
        "observations": snapshots,
        "matches_start": first["save"] == baseline if baseline else None,
        "days_behind_last_base": gap if gap is not None and gap >= 0 else None,
        "days_ahead_of_last_base": -gap if gap is not None and gap < 0 else None,
        "change_between_saves": delta,
    }
