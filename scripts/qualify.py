"""Repeat a pair of tool calls with the model's actual template and resource limits."""

import argparse
import asyncio
import importlib
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from lcs_harness.config import Experiment, Profile
from lcs_harness.qualification import probe
from lcs_harness.store import Data, encode


def adapter(filename: Path) -> tuple[Any, Data]:
    # A local operator option only. Never accepted from a dashboard or a model.
    setup = json.loads(filename.read_text(encoding="utf-8-sig"))
    sys.path.insert(0, str(Path(setup["benchmarks"]).resolve(strict=True)))
    return importlib.import_module("agent_workload"), setup


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--native", type=Path, required=True, help="Trusted native adapter settings")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--reasoning", nargs="+", default=["on", "off"])
    cli.add_argument("--tokens", type=int, default=1536)
    cli.add_argument("--repeats", type=int, default=1)
    cli.add_argument("--timeout", type=int, default=120)
    cli.add_argument("aliases", nargs="+")
    args = cli.parse_args()
    native, setup = adapter(args.native)
    for alias in args.aliases:
        model = setup["models"][alias]
        folder = args.output / alias
        case = {
            "spec": model,
            "reasoning": args.reasoning,
            "tokens": args.tokens,
            "repeats": args.repeats,
            "timeout": args.timeout,
        }
        if (folder / "result.json").exists():
            if json.loads((folder / "result.json").read_text())["case"] != case:
                raise ValueError("Use another output directory for a different configuration")
            continue
        folder.mkdir(exist_ok=True, parents=True)
        native.write_json(folder / "status.json", {"state": "loading", "case": case})

        def operation(port: int, manifest: Data, folder=folder) -> Data:
            profile = Profile(
                base_url=f"http://127.0.0.1:{port}/v1", model=manifest["weights"]["id"], timeout=args.timeout
            )
            results = []
            for index in range(args.repeats):
                for mode in args.reasoning:
                    campaign = Experiment.model_validate(
                        {
                            "name": "Qualification",
                            "model": profile.model,
                            "context": manifest["allocated_context"],
                            "max_tokens": args.tokens,
                            "reasoning": mode,
                            "seed": 100 + index,
                            "temperature": 0.3,
                            "prompt_mode": "neutral",
                        }
                    )
                    fields = ["reasoning_content", "omit"]
                    if index % 2:
                        fields.reverse()
                    row: Data
                    try:
                        row = asyncio.run(probe(profile, campaign, fields, timeout=args.timeout))
                    except (httpx.HTTPError, ValueError, TimeoutError, RuntimeError, ConnectionError) as exc:
                        row = dict(error=f"{type(exc).__name__} {str(exc)[:300]}")
                    results.append({"mode": mode, "config": campaign.model_dump(), **row})
                    native.write_json(folder / "probe.json", results)
                    if "error" in row or row["requests"][0]["finish"] == "length":
                        break
            return {"probes": results}

        summary: Data
        try:
            row = native.run_case(setup["config"], model, folder, operation)
            summary = {
                k: row.get(k) for k in ("error", "load_s", "min_free_vram_mib", "total_seconds", "resource_limit_hit")
            }
            summary["min_ram_mib"] = min((t["available_ram_mib"] for t in row.get("telemetry", [])), default=None)
            summary["probes"] = (row.get("workload") or {}).get("probes", [])
        except (RuntimeError, ValueError, OSError) as exc:
            summary = dict(error=f"{type(exc).__name__} {str(exc)[:300]}")
        native.write_json(folder / "result.json", {"case": case, **summary})
        native.write_json(folder / "status.json", {"state": "failed" if summary.get("error") else "done"})
        print(
            encode(
                {
                    "alias": alias,
                    "error": summary.get("error"),
                    "valid": [
                        [r["mode"], [e["correct"] for e in r.get("requests", [])]] for r in summary.get("probes", [])
                    ],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
