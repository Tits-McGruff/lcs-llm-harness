# Experiments

Start with a short solo run and inspect replay. For comparisons, a **plan** has a common budget and repeated seeds. Each arm describes a campaign and its inheritance policy. Trials run sequentially. A folder under `var/experiments/` holds the frozen plan, progress receipts and reports. Journals, stages and saves live with the campaigns. Keep both folders private.

## From an existing endpoint

Run `python -B scripts/launch.py list` to bootstrap the checkout and list campaign IDs. Start the model server separately. Prepare a source campaign with one native save by using Stop at base. Choose the context size the **server actually allocated** and allow enough tokens for thinking and full tool calls. A typical paired experiment is below. Replace the campaign ID and the local model ID.

```powershell
$python = ".venv\Scripts\python.exe"
$root = "var/experiments/paired"
& $python scripts/plan.py var/paired.json --checkpoint SAVE_ID --design prompt --models "player:on=MODEL_ID" --seeds 125 226 --seconds 1100 --turns 130 --output 51000 --keys 1560 --days 100 --context 32768 --max-tokens 6144
& $python scripts/study.py $root --plan var/paired.json --dashboard --assess
```

`--models` accepts short labels and an optional reasoning setting, for example `"small:medium=gpt-oss:20b"`. For endpoints that select the mode themselves use `"small:default=MODEL_ID"`. Set `--profile` to a table in `harness.local.toml`. `--manual` adds the installed text manual. Omit it for a fresh undocumented start. Supplying a previous library, explicit navigation hints or a solved checkpoint also changes what “blind” means. Record those conditions separately.

Use `--checkpoint-at EVENT` to pin a specific archived save. Otherwise keep the source stopped throughout. The runner checks the copied save digest and the restored text and colour grid. Seeds apply to inference, subject to backend support. The game and GPU may still vary. Alternating the order by seed reduces order effects for independent arms. Keep all versions, templates, starting conditions, output budgets and manual access comparable.

The study dashboard owns the normal server lock. Stop a separate instance before launching with `--dashboard`. The optional port follows the flag. Use the normal access code. The master settings control the host. A dashboard Pause or manual takeover blocks autonomous work for that trial until Resume. Stop pauses the study. Any operator input should be disclosed and excluded from untouched comparisons.

## Resume and report

```powershell
& $python scripts/study.py $root --dashboard --assess
& $python scripts/study.py $root --report
& $python scripts/study.py $root --report --assess
```

The first command resumes using the saved plan. Never run two writers for a study. An empty file named `pause` in the study folder holds the runner between slices. Remove your hold before resuming. The dashboard controls interrupt sooner. Stopped unfinished games in menus may be awaiting a decision. The runner preserves these sessions for inspection. It does not discard unsaved progress to close a trial.

`--report` rechecks SQLite integrity and the recorded model request digests and rebuilds reports through each trial’s end. It needs neither Docker nor a model. `--assess` also measures completed trials on **disposable copies** of archived native saves. It reuses validated local evidence when available. If needed it launches the matching Windows game and visits Review and Agenda through normal keys. The player never sees those observations. The first and last eligible saves are measured, plus two interior samples for at least 30 archived versions. The command reports unavailable evidence on unexpected menus, missing files or a different executable.

The first reached limit ends a trial. Budgets cover active seconds, returned output tokens, turns and optional key and game-day limits. Day limits are checked on recognized screens at turn boundaries. A batch can advance more than one day. A running key can finish while interruption is pending. A stream cut short may have no provider token count. Reports therefore show partial generations separately. A terminal budget does not guarantee the game was at a saveable screen. An interrupted study resumes against the existing campaign using charges already recorded. It never automatically replays a pending input.

## Study designs

| `--design` | Question and treatment |
| --- | --- |
| `prompt` | Does the agent choose to automate? Compare the same neutral win objective with and without an explicit request to develop software and knowledge. |
| `neutral` or `directed` | Run one side of that comparison, for example in longer campaigns. |
| `audit` | Give the first model a known route and a specific Python roster task. The second trial inherits only that software. Use `--successor ID` and, optionally, `--successor-at EVENT` to switch starting world. |
| `memory` | Compare the same neutral objective with recent rounds, with handoff-only rebuilding, or with recent rounds and reasoning omitted. |
| `transfer` | Provide `--library PLAYER_ID`. The four conditions are no library, knowledge only, software only, and both. Keep the target save fixed. Check the source actually contains the nominated material. |

All built-in designs use the neutral system prompt. Directives live in the objective. Models always see tool descriptions, including how to use the shell. Neutral measures spontaneous **use of an advertised capability**. A guided audit measures whether the model can implement and reuse it when asked. Inspect the plan JSON before first use to run other arms, vary the context, supply custom documents or change the system prompt. Changing a frozen plan requires a new study folder.

## Reading a result

- `status.json` is the runner receipt. `summary.json` and `comparison.csv` compare arms. Each trial has its own `status.json` and `report.json`. `assessment.json` links to raw terminal evidence in `assessments/`. Reports are derived and can be rebuilt.
- Compare **saved changes** for active members, deaths, sleepers, funds, the 22 law positions and elite representation. Check starting digest, ending date lag and whether the end is a confirmed save-and-quit. A day-aligned autosave can still predate later decisions. Missing evidence stays blank. Count a win only from an observed victory screen. Smaller `law_steps_remaining` is closer to the elite end of the law bars. It is a proxy, with no assumed conversion to winning probability.
- Live `observations` and `milestones` use only recognized stable screens, even if the model failed to mention them. The active roster comes from Review. Squad slots alone cannot establish total membership. A restore starts a new comparison segment. Inspect `manual`, `unconfirmed_inputs`, `unpaired_tools`, retries, length finishes and interruptions before drawing conclusions.
- `epochs` groups turns for changes in progress, cost, error rate, note use and successful software executions. `audits` links a base → review → active roster → review → base trip to matching names, active count and funds in the output. `record_events` identifies matching dated records outside `software/`. Program attribution counts direct invocations of tracked files. Shell pipelines, inline programs or imported helpers can do useful work without being attributable to one version.
- `active_seconds` covers active play. `wall_seconds` runs from trial registration through its end including queueing, model loading, interruptions and operator waits. The optional hardware measurements include load time, available memory and inventory checks. Per-hour and token-normalized saved changes in the CSV use these separate denominators. Compare like budgets and inspect variation across seeds.
- `prefill` separates the first response, steady play, the first response after a context rebuild and the first after a new native worker. Measured cached tokens, evaluated prompt tokens and time to first token describe different effects. Use the saved template and raw request history to check whether a configuration change actually preserves the prefix.
- `versions`, `backend`, the frozen plan and the recorded `manifest` and `request` events identify the harness, prompt, tool schemas, request parameters, hardware worker, template and weights where available. A regular endpoint may lack model hashes or slot diagnostics. Keep local reports private. They include model IDs, generated code and campaign data.

## Optional resource-managed llama.cpp experiments

The ordinary endpoint workflow above is self-contained. For a private installation that already has its own hardware admission service, `--native` uses a **trusted local** `agent_workload` module in the configured benchmark directory. Only the command-line operator selects this adapter. It starts one isolated worker through the existing resource lease and shuts it down after a bounded slice, giving other workloads a chance to acquire the device. The runner preserves the live game between slices. Model reloads cost real time and affect caching.

Use a private JSON file with `benchmarks` (directory), `config` (local router configuration path) and `models` (dictionary of alias to adapter-specific spec). Each native alias names an enabled inventory model or an independently reviewed hash-pinned candidate. The adapter checks `/props` and `/slots` against one actual slot. A request for more context than was allocated fails. Native-only arguments are never exposed to the model or dashboard.

```powershell
& $python scripts/qualify.py --native var/native.json --output var/experiments/tools --reasoning on off --tokens 1536 --repeats 2 small
& $python scripts/probes.py var/experiments/tools --csv var/tools.csv
& $python scripts/plan.py var/native-plan.json --design memory --checkpoint SAVE_ID --native --models small:on --seeds 125 226 --slice-seconds 345
& $python scripts/study.py var/experiments/memory --plan var/native-plan.json --native var/native.json --dashboard --assess
```

The qualification task uses a fictional roster fixture. The model must form a guarded batch, inspect only the specified intermediate key, and then store a fact from that observation. Follow-ups are tested with and without returned reasoning. Separate `/apply-template` probes insert a marker into a synthetic tool history and check whether it survives a subsequent user boundary. A correct first call followed by two correct continuations counts as **one start** with paired continuations. Use the fixture as a diagnostic. Only a campaign can show whether the player sustains a strategy. Reuse the same output path to skip unchanged completed cases. Use a fresh folder when changing weights, settings, harness or prompt.
