"""Read completed tool/template probes without starting a model. Optional one-row-per-request CSV."""

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def rows(folder: Path):
    for path in sorted(folder.glob("*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8-sig"))
        alias = path.parent.name
        for n, probe in enumerate(result.get("probes") or [{}], start=1):
            template = probe.get("template", {})
            renders = template.get("renders", {})
            for request in probe.get("requests") or [{}]:
                u = request.get("usage", {})
                duration = u.get("generation_seconds")
                yield {
                    "folder": folder.name,
                    "alias": alias,
                    "probe": n,
                    "mode": probe.get("mode"),
                    "slot": min(template.get("slot_contexts", []), default=None),
                    "template": template.get("template_sha256"),
                    "renders_history": renders.get("reasoning_content", {}).get("reasoning_visible"),
                    "after_user": renders.get("reasoning_content_then_user", {}).get("reasoning_visible"),
                    "field": request.get("field"),
                    "finish": request.get("finish"),
                    "valid": request.get("valid"),
                    "correct": request.get("correct"),
                    "reasoning": request.get("reasoning_emitted"),
                    "tokens_s": round(u["completion"] / duration, 2) if duration else None,
                    **{
                        k: u.get(k)
                        for k in (
                            "prompt",
                            "cached",
                            "evaluated",
                            "prompt_seconds",
                            "first_token_seconds",
                            "reasoning_chars",
                            "completion",
                            "generation_seconds",
                            "seconds",
                        )
                    },
                    **{k: result.get(k) for k in ("load_s", "min_ram_mib", "min_free_vram_mib", "total_seconds")},
                    "error": result.get("error") or probe.get("error"),
                }


def compact(group: list[dict[str, Any]]) -> str:
    first = group[0]
    errors = list(dict.fromkeys(str(r["error"]).splitlines()[0][:105] for r in group if r["error"]))
    requests = [r for r in group if r["field"]]
    symbols = {True: "Y", False: "N", None: "?"}
    count = sum(bool(r["correct"]) for r in requests)
    sequences = sum(r["field"] == "initial" for r in requests)
    warm = [r for r in requests if r["field"] != "initial"]
    seconds = sum(r["generation_seconds"] or 0 for r in requests)
    speed = sum(r["completion"] or 0 for r in requests) / seconds if seconds else None
    ram = first["min_ram_mib"]
    vram = first["min_free_vram_mib"]
    return " ".join(
        (
            str(first["alias"]),
            str(first["mode"] or "-"),
            str(first["slot"] or "-"),
            symbols[first["renders_history"]] + symbols[first["after_user"]],
            f"{count}/{len(requests)}({sequences})",
            f"{sum(bool(r['reasoning']) for r in requests)}R",
            f"{speed:.1f}t/s" if speed else "-",
            f"{first['prompt_seconds']:.1f}s" if first["prompt_seconds"] is not None else "-",
            f"{sum(r['prompt_seconds'] or 0 for r in warm) / len(warm):.1f}s" if warm else "-",
            f"{ram:.0f}/{vram:.0f}" if ram is not None and vram is not None else "-",
            " ".join(errors),
        )
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    records = []
    for folder in args.folders:
        groups = {}
        for row in rows(folder):
            records.append(row)
            groups.setdefault((row["alias"], row["mode"]), []).append(row)
        print(
            folder.name,
            "mode slot history/after-user correct/attempted(starts) reasoning decode first-prefill followup-prefill min-RAM/VRAM-MiB",
        )
        for group in groups.values():
            print(compact(group))
    if args.csv and records:
        with args.csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=records[0].keys())
            writer.writeheader()
            writer.writerows(records)


if __name__ == "__main__":
    main()
