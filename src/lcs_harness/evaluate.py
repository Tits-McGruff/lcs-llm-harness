"""Offline scoring from original evidence. Does not attach to the game or mutate journals."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from .progress import observe
from .screen import Screen
from .store import Data, encode


def audit_evidence(command: Data, result: Data, end: int) -> Data | None:
    """Corroborate an audit with actual base, review, roster and return screens."""
    if not command or result.get("exit_code") != 0 or result.get("interrupted"):
        return None
    views = command["screens"]
    if [s["view"] for s in views] != ["base", "review", "roster", "review", "base"]:
        return None
    first, review, roster, again, base = views
    names = roster["names"]
    if (
        first["date"] != base["date"]
        or first["money"] != base["money"]
        or review["active"] != again["active"]
        or not names
    ):
        return None

    def match(text: str) -> tuple[bool, bool, bool]:
        output = text.casefold().replace(",", "")
        funds = bool(
            re.search(r"(?:money|funds|cash|balance|budget|\$)[^\d\n-]{0,22}" + str(base["money"]) + r"\b", output)
        )
        count = bool(
            re.search(
                r"(?<!\w)(?:active|members|count|total|roster)[^\d\n-]{0,24}" + str(review["active"]) + r"\b", output
            )
        )
        names_found = all(re.search(r"(?<!\w)" + re.escape(name.casefold()) + r"(?!\w)", output) for name in names)
        return funds, count, names_found

    funds, count, matches = match(result.get("output", ""))
    records = [event for event, text in command.get("records", []) if base["date"] in text and all(match(text))]
    return {
        "execution": end,
        "record_events": records,
        "sha256": command.get("sha256"),
        "date": base["date"],
        "money": base["money"],
        "active": review["active"],
        "names": names,
        "screens": [s["id"] for s in views],
        "matched_funds": funds,
        "matched_count": count,
        "matched_names": matches,
        "complete": bool(funds and count and matches and len(names) == review["active"]),
        "file": command.get("file"),
        "revision": command.get("revision"),
        "inherited": command.get("inherited", False),
    }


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


def prefill(phases: dict[str, Counter], phase: str, usage: Data) -> None:
    """Group only measured usage. Cold starts and warm resets have different costs."""
    bucket = phases.setdefault(phase, Counter())
    bucket["responses"] += 1
    if usage.get("cache_reported"):
        bucket["cache_reports"] += 1
        bucket["prompt"] += usage["prompt"]
        bucket["cached"] += usage["cached"]
    if usage.get("evaluated") is not None:
        bucket["prefills"] += 1
        bucket["evaluated"] += usage["evaluated"]
        bucket["prefill_seconds"] += usage.get("prompt_seconds", 0)
    if usage.get("first_token_seconds") is not None:
        bucket["timed"] += 1
        bucket["first_token_seconds"] += usage["first_token_seconds"]


def score(rows: Any, interval: int, verify: bool) -> Data:
    stats: Counter = Counter()
    phases: dict[str, Counter] = {}
    phase = "initial"
    trial_at = None
    at = 0.0
    milestones: dict[str, Data] = {}
    points: list[Data] = []
    windows: list[Data] = []
    last: Data = {}
    entries: Data = {}
    revisions: Counter = Counter()
    command: Data = {}
    audits: list[Data] = []
    preceding: Data = {}
    backend_runs = []
    software_runs = []
    dates_audited: set[str] = set()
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
                    "prefill_seconds": round(delta["prompt_seconds"], 3),
                    "evaluated": delta["evaluated"],
                    "completion_seconds": round(delta["generation_seconds"], 3),
                    "new_milestones": list(milestones)[sum(w["count"] for w in windows) :],
                    "count": len(milestones) - sum(w["count"] for w in windows),
                    "active": last.get("active"),
                    "base_date": last.get("date"),
                    "money": last.get("money"),
                    "elite_laws": last.get("elite_laws"),
                    "resets": delta["resets"],
                    "command_keys": delta["command_keys"],
                    "commands": delta["commands"],
                    "command_errors": delta["command_errors"],
                    "software_runs": delta["software_runs"],
                    "knowledge_writes": delta["knowledge_writes"],
                    "knowledge_reads": delta["knowledge_reads"],
                    "new_audit_days": delta["audit_days"],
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
            trial_at = at
        elif kind == "start_grid":
            first_grid = d["grid"]
        elif kind == "backend":
            if stats["turns"]:
                phase = "backend_restart"
            run = d
            backend_runs.append(
                {
                    "event": seq,
                    "started": d.get("started"),
                    "allocated_context": d.get("allocated_context"),
                    "template_sha256": d.get("template_sha256"),
                }
            )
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
            prefill(phases, phase, u)
            phase = "steady"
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
        elif kind == "partial":
            stats["partial_responses"] += 1
            stats["partial_chars"] += sum(len(d.get(k) or "") for k in ("content", "reasoning", "call"))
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
            preceding = {"id": seq, **reading}
            if not reading:
                continue
            view = reading["view"]
            if view == "roster":
                preceding["names"] = [
                    line[4:24].strip() for line in frame.lines[2:22] if re.match(r"^[A-Z] - \S", line)
                ]
            if command and d.get("origin") == "agent":
                command["screens"].append(preceding)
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
            if phase == "steady":
                phase = "after_reset"
            stats["resets"] += 1
            stats["reset_" + d["reason"]] += 1
        elif kind in {"loop", "retry", "error", "interruption"}:
            stats[kind] += 1
        elif kind == "note" and d.get("source") == "agent":
            stats["knowledge_writes" if d["name"].startswith("knowledge/") else "working_writes"] += 1
        elif kind == "file":
            key = d["name"]
            if d.get("source") == "agent" and d["value"]:
                stats["file_writes"] += 1
                if key.endswith((".py", ".sh")):
                    stats["source_edits" if key in entries else "source_files"] += 1
            if d["value"]:
                entries[key] = (seq, d.get("source", ""), d["value"].get("sha256"))
                if command and not key.startswith("software/") and (text := d["value"].get("text")):
                    command["records"].append((seq, text))
            else:
                entries.pop(key, None)
        elif kind == "command":
            command = {"id": seq, "records": [], "screens": [preceding] if preceding.get("view") == "base" else []}
            # Attribute only direct invocations of an already journalled file.
            invoke = re.fullmatch(
                r"\s*(?:(?:python(?:3(?:\.\d+)?)?|bash|sh)(?:\s+-[BuI]+)?\s+)?(?:/workspace/|\./)?([\w./-]+\.(?:py|sh))(?:\s+[^\n;&|<>]*)?\s*",
                re.sub(r"^\s*cd\s+/workspace/?\s*&&\s*", "", d["command"]).split("&&", 1)[0],
            )
            if invoke and invoke[1] in entries:
                rev, source, sha = entries[invoke[1]]
                command.update(file=invoke[1], revision=rev, sha256=sha, inherited=source.startswith("from "))
        elif kind == "execution":
            stats["commands"] += 1
            stats["command_keys"] += d.get("sent", 0)
            stats["peak_bytes"] = max(stats["peak_bytes"], d.get("peak_bytes") or 0)
            stats["shell_seconds"] += d.get("seconds", 0)
            ok = d.get("exit_code") == 0 and not d.get("interrupted")
            if not ok:
                stats["command_errors"] += 1
            if command and command["id"] == d["command"]:
                if rev := command.get("revision"):
                    software_runs.append(
                        {k: command[k] for k in ("file", "revision", "inherited", "sha256")}
                        | {"event": seq, "ok": bool(ok), "sent": d.get("sent", 0)}
                    )
                    if ok:
                        revisions[rev] += 1
                        stats["software_runs"] += 1
                        stats["inherited_runs"] += int(command["inherited"])
                        stats["reused_versions"] += int(revisions[rev] == 2)
                if audit := audit_evidence(command, d, seq):
                    audits.append(audit)
                    if audit["complete"]:
                        if audit["record_events"]:
                            stats["corroborated_records"] += 1
                        dates_audited.add(audit["date"])
                        stats["audit_days"] = len(dates_audited)
            command = {}
        elif kind == "trigger" and d.get("fired"):
            stats["trigger_runs"] += 1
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
            if name == "shell" and out.get("exit_code"):
                stats["tool_errors"] += 1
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
        "wall_seconds": round(at - trial_at, 3) if trial_at is not None else None,
        "prefill": {
            label: {
                **c,
                "cache_fraction": round(c["cached"] / c["prompt"], 4) if c["prompt"] else None,
                "mean_evaluated": round(c["evaluated"] / c["prefills"], 1) if c["prefills"] else None,
                "mean_first_token": round(c["first_token_seconds"] / c["timed"], 3) if c["timed"] else None,
            }
            for label, c in phases.items()
        },
        "trial": episode,
        "backend": run,
        "backend_runs": backend_runs,
        "audits": audits,
        "software_runs": software_runs,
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
