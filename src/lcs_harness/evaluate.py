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

RESET_COUNTS = (
    "worker_lease_resets",
    "voluntary_compactions",
    "automatic_resets",
    "recovery_resets",
    "resume_resets",
    "evidence_resets",
)


def trial_outcome(reason: str, failed: bool, exit_info: Data | None, agent_exit: bool) -> str:
    """A successful OS exit is not evidence that the player won."""
    if failed or (exit_info and exit_info.get("code")):
        return "infrastructure_failure"
    if reason in {"victory", "defeat"}:
        return reason
    if exit_info is not None:
        if agent_exit and exit_info.get("code") == 0:
            return "premature_agent_exit"
        return "game_closed"
    if reason.startswith("Repeated identical output truncation"):
        return "model_stalled"
    if reason.endswith(" budget"):
        return "budget_exhausted"
    return "stopped"


def audit_record(event: int, name: str, text: str) -> Data | None:
    """Read the two observed ledger formats, without guessing at other files."""
    if text.lstrip().startswith("{"):
        try:
            values = json.loads(text)
        except ValueError, RecursionError:
            return None
        if not isinstance(values, dict) or not isinstance(values.get("date"), str) or "active_count" not in values:
            return None
        members = values.get("members")
        if isinstance(members, list) and all(isinstance(m, dict) for m in members):
            values["names"] = [m.get("name") for m in members]
    else:
        values = dict(re.findall(r"^(date|active_count|money|names):[ \t]*(.*)$", text, re.M))
        if "date" not in values or "active_count" not in values:
            return None
        for key in ("active_count", "money"):
            if re.fullmatch(r"-?\d{1,12}", values.get(key, "")):
                values[key] = int(values[key])
        if "names" in values:
            values["names"] = [n.strip() for n in values["names"].split(",")]
    return {"event": event, "file": name, "date": values["date"], "values": values, "status": "unassessed"}


def audit_checks(values: Data, base: Data, review: Data, roster: Data) -> Data:
    expected = {
        "date": base["date"],
        "money": base["money"],
        "active_count": review["active"],
        "names": roster["names"],
    }
    checks = {
        key: type(values[key]) is type(v) and values[key] == v if key in values else None for key, v in expected.items()
    }
    if "post_trip" in values:
        post = values["post_trip"]
        for key in ("date", "money"):
            checks["post_" + key] = isinstance(post, dict) and post.get(key) == base[key]
    if "members" in values:
        members = values["members"]
        lines = roster.get("lines", [])
        if not isinstance(members, list) or len(members) != len(lines):
            checks["rows"] = False
        else:
            for index, (row, m) in enumerate(zip(lines, members, strict=True)):
                if not isinstance(m, dict):
                    checks["rows"] = False
                    break
                fields: Data = {"code": row[0], "raw": row}
                if match := re.fullmatch(r"\s*(\d+)\s+(.+)", row[24:]):
                    fields.update(skill=int(match[1]), details=" ".join(match[2].split()))
                for key in ("code", "raw", "skill", "details"):
                    if key in m:
                        checks[f"member_{index}_{key}"] = m[key] == fields[key] if key in fields else None
    return checks


def audit_evidence(command: Data, result: Data, end: int) -> list[Data]:
    """Match complete round trips, even if later work advances time or fails."""
    trips = []
    first = review = roster = again = None
    output = result.get("output", "")
    blocks = re.split(r"(?m)^AUDIT (?:OK )?(\d{4}-\d\d-\d\d)\b", output)
    for screen in command["screens"]:
        view = screen["view"]
        if view == "review":
            if roster:
                again = screen
            else:
                review = screen
        elif view == "roster" and review:
            roster, again = screen, None
        elif view == "base":
            if (
                first
                and review
                and roster
                and again
                and roster["names"]
                and first["date"] == screen["date"]
                and first["money"] == screen["money"]
                and review["active"] == again["active"]
            ):
                names = roster["names"]
                day = first["date"]
                count = review["active"]
                funds = first["money"]
                screens = [s["id"] for s in (first, review, roster, again, screen)]
                printed = (
                    output
                    if len(blocks) == 1
                    else "\n".join(blocks[i + 1] for i in range(1, len(blocks), 2) if blocks[i] == day)
                )
                printed = printed.casefold().replace(",", "")
                money_ok = bool(
                    re.search(r"(?:money|funds|cash|balance|budget|\$)[^\d\n-]{0,22}" + str(funds) + r"\b", printed)
                )
                count_ok = bool(
                    re.search(
                        r"(?<!\w)(?:active|members|count|total|roster)[^\d\n-]{0,24}" + str(count) + r"\b", printed
                    )
                )
                names_ok = all(re.search(r"(?<!\w)" + re.escape(n.casefold()) + r"(?!\w)", printed) for n in names)
                events = []
                for record in command.get("records", []):
                    if record["date"] != day or record["status"] == "corroborated" or len(names) != count:
                        continue
                    checks = audit_checks(record["values"], first, review, roster)
                    status = (
                        "contradicted"
                        if False in checks.values()
                        else "unassessed"
                        if None in checks.values()
                        else "corroborated"
                    )
                    record.update(checks=checks, status=status, screens=screens, execution=end)
                    if status == "corroborated":
                        events.append(record["event"])
                trips.append(
                    {
                        "execution": end,
                        "command_ok": result.get("exit_code") == 0 and not result.get("interrupted"),
                        "record_events": events,
                        "date": day,
                        "money": funds,
                        "active": count,
                        "names": names,
                        "screens": screens,
                        "matched_funds": money_ok,
                        "matched_count": count_ok,
                        "matched_names": names_ok,
                        "complete": money_ok and count_ok and names_ok and len(names) == count,
                        **{k: command.get(k) for k in ("file", "revision", "sha256", "inherited")},
                    }
                )
            first, review, roster, again = screen, None, None, None
    return trips


def invocations(line: str, entries: Data) -> list[Data]:
    """Conservative lower bound. Only direct commands in simple && chains."""
    if re.search(r"[;\n|<>$'\"()`]", line):
        return []
    direct = []
    for index, part in enumerate(re.split(r"\s*&&\s*", line.strip())):
        if not index and part.rstrip("/") == "cd /workspace":
            continue
        match = re.fullmatch(
            r"(?:(?:python(?:3(?:\.\d+)?)?|bash|sh)(?:\s+-[BuI]+)?\s+)?(?:/workspace/|\./)?([\w./-]+\.(?:py|sh))(?:\s+[^&]*)?",
            part,
        )
        if match and match[1] in entries:
            rev, source, sha = entries[match[1]]
            direct.append({"file": match[1], "revision": rev, "sha256": sha, "inherited": source.startswith("from ")})
        elif not part.startswith(("ls ", "cat ")):
            break
    return direct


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
    records: dict[tuple[str, str], Data] = {}
    bases: list[Data] = []
    preceding: Data = {}
    backend_runs = []
    software_runs = []
    dates_audited: set[str] = set()
    prompts: list[Data] = []
    manifests = []
    before: Counter = Counter()
    shown = set()
    end_reason = None
    outcome = None
    exit_info = None
    agent_input = 0
    agent_exit = False
    resume_cause = "resume"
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
                    **{k: delta[k] for k in RESET_COUNTS},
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
            if d.get("reason") == "lease slice":
                resume_cause = "worker lease"
            if d["status"] == "running":
                started = at
            elif started:
                elapsed = t
                started = None
        elif kind == "recovery":
            resume_cause = "recovery"
        elif kind in {"manual_boundary", "study_control"}:
            resume_cause = "resume"
        elif kind == "process":
            exit_info = None
            agent_exit = False
            agent_input = 0
        elif kind == "exit":
            exit_info = d
        elif kind == "trial_end":
            at = d.get("ended_at", at)
            end_reason = d["reason"]
            backend_failure = d.get("backend_failure") or end_reason.startswith(
                ("Windows ", "available_commit_mib ", "available_ram_mib ", "free_vram_mib ")
            )
            outcome = d.get("outcome") or trial_outcome(
                end_reason, bool(backend_failure or d.get("failed")), exit_info, agent_exit
            )
            if outcome == "infrastructure_failure":
                stats["infrastructure_failures"] += 1
            if backend_failure:
                stats["backend_failures"] += 1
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
            if d["finish"] == "length":
                stats["length_tokens"] += u.get("completion", 0)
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
            agent_input = seq if d["origin"] == "agent" else 0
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
                lines = [line for line in frame.lines[2:22] if re.match(r"^[A-Z] - \S", line)]
                preceding.update(names=[line[4:24].strip() for line in lines], lines=lines)
            if view == "base":
                bases.append({"screen": seq, "at": at, "date": reading["date"], "money": reading["money"]})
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
                bases.clear()
                last = {}
        elif kind == "compaction":
            cause = resume_cause if d["reason"] == "resume" else d["reason"]
            resume_cause = "resume"
            if phase == "steady":
                phase = "after_reset"
            stats["resets"] += 1
            stats["reset_" + cause] += 1
            group = {
                "worker lease": "worker_lease_resets",
                "voluntary": "voluntary_compactions",
                "automatic": "automatic_resets",
                "resume": "resume_resets",
                "continued evidence": "evidence_resets",
            }.get(cause, "recovery_resets")
            stats[group] += 1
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
                if (
                    command
                    and not key.startswith("software/")
                    and (text := d["value"].get("text"))
                    and (record := audit_record(seq, key, text))
                ):
                    command["records"].append(record)
                    records[(key, record["date"])] = record
            else:
                entries.pop(key, None)
        elif kind == "command":
            command = {"id": seq, "records": [], "screens": [preceding] if preceding.get("view") == "base" else []}
            command["direct"] = invocations(d["command"], entries)
            if command["direct"] and len({item["file"] for item in command["direct"]}) == 1:
                command.update(command["direct"][0])
        elif kind == "execution":
            stats["commands"] += 1
            stats["command_keys"] += d.get("sent", 0)
            if d.get("peak_bytes") is not None:
                stats["peak_bytes"] = max(stats["peak_bytes"], d["peak_bytes"])
            stats["shell_seconds"] += d.get("seconds", 0)
            ok = d.get("exit_code") == 0 and not d.get("interrupted")
            if not ok:
                stats["command_errors"] += 1
            if command and command["id"] == d["command"]:
                # A failed chain may have stopped before later commands.
                for item in command["direct"] if ok else command["direct"][:1]:
                    software_runs.append({**item, "event": seq, "ok": ok, "command_sent": d.get("sent", 0)})
                    if ok:
                        rev = item["revision"]
                        revisions[rev] += 1
                        stats["software_runs"] += 1
                        stats["inherited_runs"] += int(item["inherited"])
                        stats["reused_versions"] += int(revisions[rev] == 2)
                for audit in audit_evidence(command, d, seq):
                    audits.append(audit)
                    if audit["complete"] or audit["record_events"]:
                        dates_audited.add(audit["date"])
                        stats["audit_days"] = len(dates_audited)
                for record in command["records"]:
                    record.pop("values")
            command = {}
        elif kind == "trigger" and d.get("fired"):
            stats["trigger_runs"] += 1
        elif kind == "tool":
            pending[seq] = d
        elif kind == "result":
            tool = pending.pop(d.get("tool"), None)
            out = d["output"]
            agent_exit = bool(out.get("exit") and tool and d["tool"] < agent_input)
            if not tool:
                continue
            name = d["name"]
            reason = str(out.get("interrupted") or out.get("error") or "")
            if reason.startswith("Guard needs") and not out.get("sent"):
                stats["rejected_inputs"] += 1
            elif out.get("mismatch") or (reason.startswith("Expected ") and " AFTER " in reason and out.get("sent")):
                stats["prediction_misses"] += 1
            elif reason.startswith(("Encountered ", "Expected ")) and "after key" in reason:
                stats["batch_stops"] += 1
            elif reason.startswith(("Operator ", "Stopped before", "Campaign input budget")):
                stats["cancellations"] += 1
            elif "skipped" in out:
                stats["skipped_calls"] += 1
            elif out.get("exit"):
                stats["game_exits"] += 1
            elif reason and ((name == "shell" and "interrupted" in out) or reason.startswith("Display did not settle")):
                stats["infrastructure_interruptions"] += 1
            elif reason:
                stats["tool_errors"] += 1
            elif name == "shell" and out.get("exit_code"):
                stats["nonzero_exits"] += 1
            try:
                args = json.loads(tool.get("arguments") or "{}")
            except RecursionError, ValueError:
                continue
            if not isinstance(args, dict) or reason or "skipped" in out:
                continue
            action = args.get("action")
            title = args.get("name")
            if name == "memory" and action == "read" and str(title).startswith("knowledge/"):
                stats["knowledge_reads"] += 1
    close_window()
    # Different games across restore boundaries are not one uninterrupted result.
    segment = [p for p in points if p["screen"] > (gap or 0)]

    def series(key: str) -> list:
        return [p[key] for p in segment if key in p]

    stats["produced_records"] = len(records)
    for record in records.values():
        stats[record["status"] + "_records"] += 1
    dates = [b["date"] for b in bases]
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days if len(dates) >= 2 else None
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

    gains["money"] = change([b["money"] for b in bases])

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
        "audit_records": list(records.values()),
        "software_attribution": "Lower bound from direct script invocations in successful commands and simple && chains.",
        "first_base": bases[0] if bases else None,
        "last_base": bases[-1] if bases else None,
        "software_runs": software_runs,
        "versions": manifests,
        "initial_grid": first_grid,
        "reason": end_reason,
        "outcome": outcome or last.get("outcome"),
        "length_token_fraction": round(stats["length_tokens"] / stats["completion"], 6)
        if stats["completion"]
        else None,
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
