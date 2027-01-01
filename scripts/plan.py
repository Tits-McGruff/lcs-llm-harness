"""Create a matched experiment plan. Inspect or edit the JSON before its first use."""

import argparse
from pathlib import Path

from lcs_harness.config import Experiment, NewCampaign
from lcs_harness.study import Arm, Budget, Study

NEUTRAL = "Build a durable organization and win this fictional game. Play independently. Do not quit or disband."
DIRECTED = NEUTRAL + (
    " Develop and refine reusable software that helps your organization grow, checks current resources,"
    " and replaces recurring decisions. Verify it against actual observations. Write reusable discoveries"
    " under knowledge/ for a future campaign, keeping this world's operational records separate."
)
AUDIT = (
    "Perform daily organizational audits in this fictional game. At base r enters Review with the exact active count,"
    " 1 opens Active Liberals. Enter returns to Review and Enter to base. At base w waits one day. Read prompts before"
    " continuing. Develop, test and reuse an ordinary Python script in software/ using the shell tool and the installed"
    " lcs package for the guarded roster round trip. Parse the actual member row and numbers, persist a dated record"
    " with active count, names and money, and return a concise report. Repeat it on different days. Do not exit the game."
    " Use it at least three times on different dates, writing the dated data file outside software/. Do not hard-code"
    " names or money. Keep advancing and auditing. Use printed output so errors or successes can be verified."
)
HEIR = (
    "Continue independent daily organizational audits in the fictional game. Find and reuse inherited Python software,"
    " checking its assumptions against the new world. Use it at base on different days to print the current names, funds"
    " and active count. Keep new audit records outside software/. At base w waits a day. Do not exit the game."
)


def plan(args: argparse.Namespace) -> Study:
    arms: list[Arm] = []
    labels = set()
    for model in args.models:
        key, _, endpoint_id = model.partition("=")
        label, _, effort = key.partition(":")
        if endpoint_id and args.native:
            raise ValueError("Native aliases already select the pinned weights")
        if label in labels:
            raise ValueError("Give each model a unique label")
        labels.add(label)
        config = dict(
            name="trial",
            model=endpoint_id or label,
            profile=args.profile,
            reasoning=effort or "on",
            prompt_mode="neutral",
            context=args.context,
            max_tokens=args.max_tokens,
            temperature=args.temperature,
            delay=0.05,
        )

        def add(
            suffix,
            objective=NEUTRAL,
            *,
            parent=None,
            knowledge=False,
            software=False,
            world=None,
            label=label,
            config=config,
            **options,
        ):
            campaign = NewCampaign(
                config=Experiment.model_validate(config | dict(objective=objective, **options)),
                checkpoint_from=world or args.checkpoint,
                checkpoint_at=args.successor_at if world else args.checkpoint_at,
                manual=args.manual,
                inherit_knowledge=knowledge,
                inherit_software=software,
                inherit_from=args.library if (knowledge or software) and not parent else None,
            )
            arms.append(
                Arm(
                    label=f"{label}-{suffix}",
                    native=label if args.native else None,
                    campaign=campaign,
                    inherit_trial=parent,
                )
            )

        if args.design == "audit":
            add("author", AUDIT)
            add("heir", HEIR, parent=f"{label}-author", software=True, world=args.successor)
        elif args.design == "transfer":
            if not args.library:
                raise ValueError("Transfer needs --library, the ID of a completed teacher campaign")
            add("baseline")
            add("knowledge", knowledge=True)
            add("software", software=True)
            add("both", knowledge=True, software=True)
        elif args.design == "memory":
            add("recent")
            add("handoff", memory_policy="handoff")
            add("omit", reasoning_history="omit")
        else:
            if args.design != "directed":
                add("neutral")
            if args.design != "neutral":
                add("directed", DIRECTED)
    return Study(
        name=args.name,
        budget=Budget(
            seconds=args.seconds,
            turns=args.turns,
            output=args.output,
            days=args.days,
            keys=args.keys,
            recoveries=args.recoveries,
        ),
        arms=arms,
        seeds=args.seeds,
        slice_seconds=args.slice_seconds,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument(
        "--design", choices=["prompt", "neutral", "directed", "audit", "memory", "transfer"], default="prompt"
    )
    cli.add_argument("--name", default="LCS")
    cli.add_argument(
        "--models",
        nargs="+",
        required=True,
        help="Aliases with optional :effort and endpoint mapping, e.g. test:medium=vendor/model:tag",
    )
    cli.add_argument(
        "--native", action="store_true", help="Resolve aliases using the optional local benchmark adapter."
    )
    cli.add_argument("--profile", default="llama.cpp")
    cli.add_argument("--manual", action="store_true")
    cli.add_argument("--checkpoint", required=True, help="Stopped campaign with one native save")
    cli.add_argument("--checkpoint-at", type=int, help="Pin a specific archived checkpoint event")
    cli.add_argument("--successor-at", type=int, help="Pin the second world's checkpoint event")
    cli.add_argument("--successor", help="Second starting world for the audit")
    cli.add_argument("--library", help="Parent campaign with transferable notes or software")
    cli.add_argument("--seeds", nargs="+", type=int, default=[101, 202])
    cli.add_argument("--seconds", type=int, default=1200)
    cli.add_argument("--slice-seconds", type=int, default=300)
    cli.add_argument("--turns", type=int, default=160)
    cli.add_argument("--days", type=int)
    cli.add_argument("--keys", type=int)
    cli.add_argument("--recoveries", type=int, default=1)
    cli.add_argument("--output", type=int, default=56000)
    cli.add_argument("--context", type=int, default=32768)
    cli.add_argument("--max-tokens", type=int, default=6144)
    cli.add_argument("--temperature", type=float, default=0.4)
    args = cli.parse_args()
    if args.successor_at and not args.successor:
        cli.error("--successor-at requires --successor")
    study = plan(args)
    args.file.parent.mkdir(parents=True, exist_ok=True)
    with args.file.open("x", encoding="utf-8") as f:
        f.write(study.model_dump_json(indent=2) + "\n")
    print(f"Wrote {len(study.arms) * len(study.seeds)} trials to {args.file}")


if __name__ == "__main__":
    main()
