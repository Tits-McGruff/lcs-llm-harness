"""Offline scoring from original evidence. Does not attach to the game or mutate journals."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from .progress import observe
from .screen import Screen
from .store import Data, encode


def change(values: list[float]) -> float | None:
    return values[-1] - values[0] if len(values) >= 2 else None


def report(path: Path, *, interval: int = 50, verify: bool = True) -> Data:
    """The last trial boundary excludes cleanup and later operator-directed play."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if verify and db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Journal integrity check failed")
        rows = db.execute("SELECT id,at,kind,body FROM events ORDER BY id")
        return score(rows, interval, verify)


def score(rows: Any, interval: int, verify: bool) -> Data:
    stats: Counter = Counter()
    milestones: dict[str, Data] = {}
    points: list[Data] = []
    windows: list[Data] = []
    last: Data = {}
    entries: Data = {}
    revisions: Counter = Counter()
    prompts: list[Data] = []
    manifests = []
    before: Counter = Counter()
    shown = set()
    end_reason = None
    pending: dict[int, Data] = {}
    pending_actions = set()
    started = None
    elapsed = 0.0
    gap = None
    first_grid = None
    episode: Data = {}
    metadata: Data = {}
    run: Data = {}
    tokenized = 0
    stage_start = 0.0
    seq = 0
    t = 0.0

    def milestone(label: str, event: int):
        if label not in milestones:
            milestones[label] = {
                "event": event,
                "turn": stats["turns"],
                "seconds": round(t, 3),
                "output_tokens": stats["completion"],
                "prompt_tokens": stats["prompt"],
            }

    def close_window():
        nonlocal before, stage_start
        delta = stats - before
        if delta["turns"]:
            windows.append(
                {
                    "from_turn": before["turns"] + 1,
                    "to_turn": stats["turns"],
                    "seconds": round(t - stage_start, 3),
                    "output_tokens": delta["completion"],
                    "prompt_tokens": delta["prompt"],
                    "cached": delta["cached"],
                    "new_milestones": list(milestones)[sum(w["count"] for w in windows) :],
                    "count": len(milestones) - sum(w["count"] for w in windows),
                    "active": last.get("active"),
                    "base_date": last.get("date"),
                    "money": last.get("money"),
                    "elite_laws": last.get("elite_laws"),
                    "resets": delta["resets"],
                    "script_keys": delta["script_keys"],
                    "script_runs": delta["script_runs"],
                    "tool_errors": delta["tool_errors"],
                }
            )
            before = stats.copy()
            stage_start = t

    for seq, at, kind, body in rows:
        d = json.loads(body)
        t = elapsed + (at - started if started else 0)
        if kind == "created":
            metadata = d
        elif kind == "manifest":
            manifests.append(
                {
                    "event": seq,
                    "harness": d["harness"],
                    "system": d["system_sha256"],
                    "tools": d["tools_sha256"],
                    "request_parameters": d["request_parameters"],
                    "reasoning_field": d["reasoning_field"],
                }
            )
        elif kind == "trial":
            episode = d
        elif kind == "backend":
            run = d
        elif kind == "status":
            if d["status"] == "running":
                started = at
            elif started:
                elapsed = t
                started = None
        elif kind == "trial_end":
            end_reason = d["reason"]
            t = d.get("active_seconds", t)
            break
        elif kind == "request" and "append" in d:
            prompts = prompts[: d["shared_messages"]] + d["append"]
            if verify and hashlib.sha256(encode(prompts).encode()).hexdigest() != d["sha256"]:
                raise ValueError(f"Request digest differs at event #{seq}")
            stats["requests"] += 1
        elif kind == "assistant":
            if stats["turns"] and stats["turns"] % interval == 0:
                close_window()
            stats["turns"] += 1
            stats["reasoning_turns"] += bool(d.get("reasoning"))
            stats["length"] += d["finish"] == "length"
            u = d["usage"]
            for k in (
                "prompt",
                "completion",
                "cached",
                "generation_seconds",
                "prompt_seconds",
                "first_token_seconds",
                "estimated",
                "seconds",
                "reasoning_chars",
            ):
                stats[k] += u.get(k, 0)
            if u.get("cache_reported"):
                tokenized += u["prompt"]
                stats["fully_reprocessed"] += int(u["cached"] == 0)
            if u.get("evaluated") is not None:
                stats["evaluated"] += u["evaluated"]
                stats["measured_prefills"] += 1
        elif kind == "input":
            if d["origin"] == "operator":
                stats["manual"] += 1
            if d["origin"] == "agent":
                stats["keys"] += 1
                pending_actions.add(seq)
        elif kind == "screen":
            if d.get("transient"):
                stats["transients"] += 1
                continue
            if d["origin"] == "agent" and pending_actions:
                pending_actions.remove(max(pending_actions))
            frame = Screen.restore(d["screen"])
            if (
                first_grid is None
                and d.get("origin") not in {"launch", "shutdown"}
                and not frame.lines[0].startswith("Choose a Save File")
            ):
                first_grid = hashlib.sha256(encode([frame.lines, frame.runs]).encode()).hexdigest()
            reading = observe(frame)
            if not reading:
                continue
            view = reading["view"]
            if all(last.get(k) == v for k, v in reading.items()) and view != "roster":
                continue
            if view == "base":
                milestone("base", seq)
                if "money" in last and reading["money"] > last["money"]:
                    milestone("funds_increased", seq)
                if last.get("date") and reading["date"] < last["date"]:
                    stats["date_rollbacks"] += 1
            elif view == "review":
                if "active" in last and reading["active"] > last["active"]:
                    milestone("active_count_increased", seq)
                if reading["active"] >= 2:
                    milestone("multiple_active_observed", seq)
                if reading.get("sleepers"):
                    milestone("sleeper_observed", seq)
            elif view == "roster" and reading["rows"]:
                shown.add(seq)
                milestone("roster_inspected_in_game", seq)
            elif view == "agenda":
                if (
                    "law_steps_remaining" in reading
                    and last.get("law_steps_remaining", 0) > reading["law_steps_remaining"]
                ):
                    milestone("law_distance_improved", seq)
                if "elite_laws" in last and reading.get("elite_laws", 0) > last["elite_laws"]:
                    milestone("elite_law_count_increased", seq)
            elif view == "ending":
                milestone(reading["outcome"], seq)
            last.update(reading)
            points.append({"screen": seq, "turn": stats["turns"], "seconds": round(t, 3), **reading})
        elif kind == "restore":
            stats["restores"] += 1
            if stats["turns"]:
                gap = seq
                last = {}
        elif kind == "compaction":
            stats["resets"] += 1
            stats["reset_" + d["reason"]] += 1
        elif kind in {"loop", "retry", "error", "interruption"}:
            stats[kind] += 1
        elif kind == "note" and d.get("source") == "agent":
            stats["knowledge_writes" if d["name"].startswith("knowledge/") else "working_writes"] += 1
        elif kind in {"script", "procedure"}:
            key = kind + "/" + d["name"]
            if d.get("source") == "agent" and d["value"]:
                stats[kind + "_edits" if key in entries else kind + "_new"] += 1
            if d["value"]:
                entries[key] = (seq, d.get("source", ""))
            else:
                entries.pop(key, None)
        elif kind == "tool":
            pending[seq] = d
        elif kind == "result":
            tool = pending.pop(d.get("tool"), None)
            out = d["output"]
            if not tool:
                continue
            try:
                args = json.loads(tool.get("arguments") or "{}")
            except RecursionError, ValueError:
                continue
            if not isinstance(args, dict):
                continue
            if any(k in out for k in ("error", "interrupted", "skipped", "exit")):
                stats["tool_errors"] += 1
                continue
            action = args.get("action")
            name = d["name"]
            title = args.get("name")
            if name in ("script", "procedure") and action == "test":
                stats[name + "_tests"] += 1
            if (
                name in ("script", "procedure")
                and action == "run"
                and (out.get("sent") or out.get("changed_records") or out.get("captures"))
            ):
                stats[name + "_runs"] += 1
                stats[name + "_keys"] += out.get("sent", 0)
                stats["trigger_runs"] += bool(d.get("trigger"))
                revision, source = entries.get(f"{name}/{title}", (None, ""))
                if revision:
                    revisions[revision] += 1
                    if revisions[revision] == 2:
                        stats[name + "_reused_versions"] += 1
                    stats["inherited_runs"] += source.startswith("from ")
            if name == "memory" and action == "read" and str(title).startswith("knowledge/"):
                stats["knowledge_reads"] += 1
    close_window()
    # Different games across restore boundaries are not one uninterrupted result.
    segment = [p for p in points if p["screen"] > (gap or 0)]

    def series(key: str) -> list:
        return [p[key] for p in segment if key in p]

    dates = series("date")
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days if dates else None
    gains = {
        k: change(series(k))
        for k in (
            "money",
            "active",
            "deaths",
            "elite_laws",
            "law_steps_remaining",
            "house_elite",
            "senate_elite",
            "executive_elite",
            "court_elite",
        )
    }

    def rates(base: float) -> Data:
        return {k: round(v / base, 4) if v is not None and base else None for k, v in gains.items()}

    return {
        "created": metadata,
        "trial": episode,
        "backend": run,
        "versions": manifests,
        "initial_grid": first_grid,
        "reason": end_reason,
        "end_event": seq,
        "active_seconds": round(t, 3),
        "stats": dict(stats),
        "unpaired_tools": sorted(pending),
        "unconfirmed_inputs": sorted(pending_actions),
        "manual": bool(stats["manual"]),
        "segment_start": gap,
        "last_observed": last,
        "milestones": milestones,
        "roster_screens": len(shown),
        "days": days,
        "change": gains,
        "per_hour": rates(t / 3600),
        "per_million_output": rates(stats["completion"] / 1e6),
        "per_million_tokens": rates((stats["prompt"] + stats["completion"]) / 1e6),
        "cache_fraction": round(stats["cached"] / tokenized, 4) if tokenized else None,
        "generation_tps": round(stats["completion"] / stats["generation_seconds"], 2)
        if stats["generation_seconds"]
        else None,
        "epochs": windows,
        "observations": points,
    }
