"""Run or rescore a study. The folder is both a resume point and a private evidence bundle."""

from __future__ import annotations

import argparse
import asyncio
import csv
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from filelock import FileLock

from lcs_harness.assessment import assess
from lcs_harness.campaign import Registry
from lcs_harness.cli import access_token
from lcs_harness.config import Profile, Settings
from lcs_harness.evaluate import RESET_COUNTS, report
from lcs_harness.qualification import adapter
from lcs_harness.screen import GameExited
from lcs_harness.store import Data, encode
from lcs_harness.study import Study, Trial, compact, durable, initialize, load
from lcs_harness.web import create_app


@asynccontextmanager
async def dashboard(cfg: Settings, port: int | None):
    if not port:
        registry = Registry(cfg)
        try:
            yield registry
        finally:
            await registry.close()
        return
    cfg.data_dir.mkdir(exist_ok=True, parents=True)
    with FileLock(cfg.data_dir / ".server.lock", timeout=0):
        app = create_app(cfg, access_token(cfg))
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=cfg.dashboard.host,
                port=port,
                log_level="warning",
                access_log=False,
                proxy_headers=False,
                timeout_graceful_shutdown=4,
            )
        )
        task = asyncio.create_task(server.serve())
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Dashboard failed to start")
                await asyncio.sleep(0.05)
            print(f"Dashboard on {cfg.dashboard.host}:{port} using the normal local access code", flush=True)
            yield app.state.registry
        finally:
            server.should_exit = True
            await task


async def isolated(trial: Trial, native: Any, setup: Data) -> str:
    loop = asyncio.get_running_loop()
    spec = setup["models"][trial.native]

    def workload(port, manifest):
        p = Profile(
            base_url=f"http://127.0.0.1:{port}/v1", model=spec["id"], recover_outages=False, retries=1, timeout=150
        )
        result = asyncio.run_coroutine_threadsafe(trial.play(p, manifest), loop)
        return result.result()

    case = trial.directory.parent / "native" / (trial.name + f"-{trial.info['attempts'] + 1:03}")
    result = await asyncio.to_thread(native.run_case, setup["config"], spec, case, workload)
    if result.get("admission_deferred"):
        durable(
            trial.directory.parent / "status.json",
            {"state": "waiting for capacity", "trial": trial.name, "reason": result["error"]},
        )
        await asyncio.sleep(45)
        return "waiting"
    if result.get("error"):
        return (await trial.finish(result["error"], failed=True))["state"]
    outcome = result["workload"]
    if outcome["state"] == "finished":
        return (await trial.finish(outcome["reason"]))["state"]
    return outcome["state"]


async def run(cfg: Settings, plan: Study, root: Path, options: argparse.Namespace) -> None:
    initialize(root, plan)
    native, setup = adapter(options.native) if options.native else (None, {})
    if any(a.native and a.native not in setup.get("models", {}) for a in plan.arms):
        raise ValueError("Supply --native with the specified aliases")
    async with dashboard(cfg, options.dashboard) as registry:
        for name, seed, arm in plan.schedule():
            mark = load(root / name / "status.json")
            if mark.get("state") in {"done", "failed"}:
                continue
            if (root / "pause").exists():
                durable(root / "status.json", {"state": "paused", "next": name})
                return
            model = setup["models"][arm.native]["id"] if arm.native else None
            trial = Trial(registry, root, plan, name, seed, arm, model)
            while True:
                if (root / "pause").exists() or trial.c.study_stopped:
                    durable(root / "status.json", {"state": "paused", "trial": name})
                    return
                if not trial.permit.is_set():
                    durable(root / "status.json", {"state": "operator", "trial": name})
                    if not options.dashboard:
                        return
                    await trial.permit.wait()
                    continue
                durable(root / "status.json", {"state": "running", "trial": name, "id": trial.c.id})
                try:
                    if arm.native:
                        outcome = await isolated(trial, native, setup)
                    else:
                        outcome = (await trial.play())["state"]
                except Exception as exc:
                    if type(exc).__name__ == "Busy":
                        durable(root / "status.json", {"state": "waiting for lease", "trial": name})
                        await asyncio.sleep(45)
                        continue
                    trial.save(state="error", error=f"{type(exc).__name__} {str(exc)[:400]}")
                    raise
                if outcome in {"operator", "waiting"}:
                    continue
                if outcome in {"done", "failed"}:
                    print(
                        encode(
                            {
                                "trial": name,
                                "state": outcome,
                                "outcome": trial.info.get("outcome"),
                                "id": trial.c.id,
                                "reason": trial.info.get("summary", {}).get("reason", trial.info.get("error")),
                            }
                        ),
                        flush=True,
                    )
                    break
                if outcome not in {"yielded", "recover"}:
                    raise RuntimeError("Unrecognized campaign state")
                if arm.native:
                    await asyncio.sleep(5)
        if options.assess:
            await assess_completed(cfg, plan, root)
        summarize(cfg, plan, root, refresh=False)


async def assess_completed(cfg: Settings, plan: Study, root: Path) -> None:
    for name, _, _ in plan.schedule():
        status = load(root / name / "status.json")
        if status.get("state") not in {"done", "failed"}:
            continue
        journal = cfg.data_dir / "campaigns" / status["id"] / "history.sqlite3"
        try:
            evidence = await assess(cfg, journal, root, report(journal))
        except (GameExited, ValueError, OSError, RuntimeError) as exc:
            evidence = {"status": "unavailable", "unavailable": f"{type(exc).__name__} {str(exc)[:400]}"}
        durable(root / name / "assessment.json", evidence)


RESOURCE_COLUMNS = (
    "slices",
    "load_seconds",
    "inventory_seconds",
    "peak_gpu_mib",
    "peak_backend_gpu_mib",
    "min_ram_mib",
    "min_commit_mib",
    "peak_committed_mib",
    "commit_limit_mib",
    "peak_pagefile_usage_pct",
    "peak_wsl_working_set_mib",
    "peak_wsl_private_mib",
)


def resources(root: Path, trial: str) -> Data:
    """Optional hardware sidecars. Never estimate missing measurements."""
    rows = [load(path) for path in sorted((root / "native").glob(trial + "-[0-9][0-9][0-9]*/measurement.json"))]
    if not rows:
        return {}
    samples = [t for r in rows for t in r.get("telemetry", [])]

    def peak(field: str):
        return max((t[field] for t in samples if t.get(field) is not None), default=None)

    def total(values):
        measured = [v for v in values if v is not None]
        return round(sum(measured), 3) if measured else None

    return {
        "slices": len(rows),
        "load_seconds": total(r.get("load_s") for r in rows),
        "inventory_seconds": total(r.get("manifest", {}).get("inventory_seconds") for r in rows),
        "peak_gpu_mib": max((r["peak_gpu_mib"] for r in rows if r.get("peak_gpu_mib") is not None), default=None),
        "peak_backend_gpu_mib": max(
            (
                v
                for r in rows
                for t in r.get("telemetry", [])
                if (v := t.get("gpu_process_dedicated_mib", {}).get(str(r.get("backend_pid")))) is not None
            ),
            default=None,
        ),
        "min_ram_mib": min(
            (t["available_ram_mib"] for t in samples if t.get("available_ram_mib") is not None), default=None
        ),
        "min_commit_mib": min(
            (t["available_commit_mib"] for t in samples if t.get("available_commit_mib") is not None), default=None
        ),
        "peak_committed_mib": peak("committed_mib"),
        "commit_limit_mib": peak("commit_limit_mib"),
        "peak_pagefile_usage_pct": peak("pagefile_usage_pct"),
        "peak_wsl_working_set_mib": peak("wsl_working_set_mib"),
        "peak_wsl_private_mib": peak("wsl_private_mib"),
    }


def comparison(t: Data) -> Data:
    s = t.get("summary") or {}
    stats = s.get("stats", {})
    a = t.get("assessment", {})
    delta = a.get("change_between_saves", {})
    saved = (a.get("observations") or [{}])[-1]
    observed = s.get("last_base") or {}
    wall = s.get("wall_seconds") or 0
    output = stats.get("completion", 0)
    return {
        "trial": t["trial"],
        "seed": t["seed"],
        "arm": t["arm"],
        "state": t["state"],
        "reason": s.get("reason") or t.get("error"),
        "manual": s.get("manual"),
        "rollback": bool(s.get("segment_start")),
        "initial_grid": s.get("initial_grid"),
        "outcome": s.get("outcome") or s.get("last_observed", {}).get("outcome"),
        "length_token_fraction": s.get("length_token_fraction"),
        "observed_days": s.get("days"),
        "observed_change_money": s.get("change", {}).get("money"),
        **{"last_base_" + k: observed.get(k) for k in ("screen", "at", "date", "money")},
        "assessment": a.get("status", "unavailable" if a.get("unavailable") else "not_assessed"),
        **{"checkpoint_" + k: saved.get(k) for k in ("event", "at", "date", "money")},
        "start_matched": a.get("matches_start"),
        "checkpoint_lag_days": a.get("days_behind_last_base"),
        "checkpoint_ahead_days": a.get("days_ahead_of_last_base"),
        "save_and_quit": saved.get("save_and_quit"),
        **{
            "saved_change_" + k: delta.get(k)
            for k in (
                "days",
                "active",
                "deaths",
                "money",
                "sleepers",
                "elite_laws",
                "law_steps_remaining",
                "house_elite",
                "senate_elite",
                "court_elite",
                "executive_elite",
            )
        },
        "active_seconds": s.get("active_seconds"),
        "wall_seconds": s.get("wall_seconds"),
        "container_limit_mib": s.get("trial", {}).get("workspace", {}).get("memory_mib"),
        "container_peak_mib": round(stats["peak_bytes"] / 2**20, 2) if "peak_bytes" in stats else None,
        **{k: t["resources"].get(k) for k in RESOURCE_COLUMNS},
        **{
            k: stats.get(k, 0) if s else None
            for k in (
                "turns",
                "prompt",
                "completion",
                "length",
                "length_tokens",
                "partial_responses",
                "resets",
                *RESET_COUNTS,
                "tool_errors",
                "rejected_inputs",
                "prediction_misses",
                "batch_stops",
                "cancellations",
                "skipped_calls",
                "game_exits",
                "infrastructure_interruptions",
                "infrastructure_failures",
                "backend_failures",
                "nonzero_exits",
                "loop",
                "commands",
                "command_errors",
                "source_files",
                "source_edits",
                "software_runs",
                "inherited_runs",
                "reused_versions",
                "trigger_runs",
                "audit_days",
                "produced_records",
                "corroborated_records",
                "contradicted_records",
                "unassessed_records",
                "knowledge_reads",
                "knowledge_writes",
                "working_writes",
            )
        },
        "tokens_per_second": s.get("generation_tps"),
        "cache_fraction": s.get("cache_fraction"),
        **{
            kind + "_mean_evaluated": s.get("prefill", {}).get(kind, {}).get("mean_evaluated")
            for kind in ("initial", "steady", "after_reset", "backend_restart")
        },
        **{
            k + "_per_wall_hour": round(delta[k] * 3600 / wall, 4) if k in delta and wall else None
            for k in ("active", "money", "law_steps_remaining")
        },
        **{
            k + "_per_10k_output": round(delta[k] * 10000 / output, 4) if k in delta and output else None
            for k in ("active", "money", "law_steps_remaining")
        },
    }


def summarize(cfg: Settings, plan: Study, root: Path, *, refresh: bool = True) -> None:
    trials = []
    for name, seed, arm in plan.schedule():
        status = load(root / name / "status.json")
        if not status:
            continue
        values = {
            "trial": name,
            "seed": seed,
            "arm": arm.label,
            "id": status["id"],
            "state": status["state"],
            "resources": resources(root, name),
            "assessment": load(root / name / "assessment.json"),
        }
        if refresh:
            path = cfg.data_dir / "campaigns" / status["id"] / "history.sqlite3"
            result = report(path)
            durable(root / name / "report.json", result)
            values["summary"] = compact(result)
        else:
            values["summary"] = status.get("summary")
        if status.get("error"):
            values["error"] = status["error"]
        trials.append(values)
    done = all(t["state"] == "done" for t in trials) and len(trials) == len(plan.arms) * len(plan.seeds)
    durable(root / "summary.json", {"trials": trials})
    if trials:
        rows = [comparison(t) for t in trials]
        temp = root / "comparison.tmp"
        with temp.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(root / "comparison.csv")
    if not refresh:
        durable(root / "status.json", {"state": "done" if done else "incomplete", "trials": len(trials)})
    for t in trials:
        s = t.get("summary") or {}
        print(
            t["trial"],
            t["state"],
            s.get("outcome"),
            s.get("reason"),
            s.get("stats", {}).get("turns"),
            s.get("days"),
            "days",
            s.get("change", {}).get("active"),
            "active change",
            s.get("change", {}).get("money"),
            "funds change",
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, help="Private study directory under var")
    cli.add_argument("--config", type=Path, default=Path("harness.local.toml"))
    cli.add_argument("--plan", type=Path, help="JSON plan. Omit to resume the recorded plan.")
    cli.add_argument("--native", type=Path, help="Optional trusted local benchmark adapter settings")
    cli.add_argument("--report", action="store_true", help="Rescore without model inference or live campaign input")
    cli.add_argument("--assess", action="store_true", help="Examine disposable native save copies on completed trials")
    cli.add_argument(
        "--dashboard",
        type=int,
        nargs="?",
        const=0,
        help="Serve the authenticated dashboard using the configured host and optional port override",
    )
    opt = cli.parse_args()
    cfg = Settings.load(opt.config.resolve())
    if opt.dashboard == 0:
        opt.dashboard = cfg.dashboard.port
    plan = Study.model_validate_json((opt.plan or opt.folder / "study.json").read_text(encoding="utf-8-sig"))
    opt.folder.mkdir(parents=True, exist_ok=True)
    with FileLock(opt.folder / ".study.lock", timeout=0):
        if opt.report:
            if opt.assess:
                asyncio.run(assess_completed(cfg, plan, opt.folder))
            summarize(cfg, plan, opt.folder)
        else:
            try:
                asyncio.run(run(cfg, plan, opt.folder, opt))
            except (Exception, KeyboardInterrupt) as exc:
                durable(
                    opt.folder / "status.json",
                    {"state": "interrupted", "reason": f"{type(exc).__name__} {str(exc)[:400]}"},
                )
                raise


if __name__ == "__main__":
    main()
