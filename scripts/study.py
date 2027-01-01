"""Run or rescore a study. The folder is both a resume point and a private evidence bundle."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from filelock import FileLock

from lcs_harness.campaign import Registry
from lcs_harness.cli import access_token
from lcs_harness.config import Profile, Settings
from lcs_harness.evaluate import report
from lcs_harness.store import Data, encode
from lcs_harness.study import Study, Trial, compact, durable, initialize, load
from lcs_harness.web import create_app

if __package__:
    from .qualify import adapter
else:
    from qualify import adapter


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
    if result.get("error"):
        trial.save(state="failed", error=result["error"])
        return "failed"
    return result["workload"]["state"]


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
                if outcome == "operator":
                    continue
                if outcome in {"done", "failed"}:
                    print(
                        encode(
                            {
                                "trial": name,
                                "state": outcome,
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
        summarize(cfg, plan, root, refresh=False)


def summarize(cfg: Settings, plan: Study, root: Path, *, refresh: bool = True) -> None:
    trials = []
    for name, _, arm in plan.schedule():
        status = load(root / name / "status.json")
        if not status:
            continue
        values = {"trial": name, "arm": arm.label, "id": status["id"], "state": status["state"]}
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
    if not refresh:
        durable(root / "status.json", {"state": "done" if done else "incomplete", "trials": len(trials)})
    for t in trials:
        s = t.get("summary") or {}
        print(
            t["trial"],
            t["state"],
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
    cli.add_argument("--report", action="store_true", help="Rescore from the journals only")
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
