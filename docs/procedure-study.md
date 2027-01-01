# Do local models learn reusable procedures?

Five local models played the Windows build of LCS 4.12.68. The study separated the ability to **write** procedures from the ability to **use** a known working procedure. The first 40 trials used one saved position. A further four tested transfer across worlds. These are short, single trials of each condition. The game can still branch, and model responses are stochastic.

**Qwen4 35B A3B was the most consistent at returning the requested report.** It reused a working procedure across six dates in the same world. Without navigation hints in two new worlds, it repeatedly visited a different menu. Check the intermediate screen and the report contents before treating automation as evidence of progress.

| Across 44 scored trials | Total |
| --- | ---: |
| Model responses | 1,045 |
| Agent keys | 894 |
| Context resets | 39 |
| Output tokens | 88,212 |
| Procedure writes, including edits | 64 |
| Live procedure attempts | 93 |
| Procedures finishing their programmed steps | 60 |
| Verified roster trips using a procedure | 23 |
| Verified trips using an inherited revision | 14 |

The aggregate counts describe harness use. Comparing models requires the individual conditions below. The totals exclude earlier exploratory campaigns, one host interruption and cleanup inputs. Each journal passed an integrity check. Generation rates ranged from 57.9 to 118.4 tokens per second.

## Method

Each trial used a fresh campaign directory. Within each comparison the runner checked SHA-256 fingerprints for both the native save and the first base screen's text grid. The original saves stayed byte-identical. The local model chose all gameplay inputs after restoration until the turn limit, repetition pause or game exit.

The endpoint was llama.cpp with tool calling. The settings were 12,288 context tokens, up to 1,024 output tokens per turn, temperature 0.2, a request to disable thinking, a 0.05 second inter-turn delay and a ceiling of 24 responses per run. All five models had passed a short structured tool test above 15 output tokens per second. Generation speed below uses reported output tokens divided by generation time and excludes the game, loading and prompt processing.

**Open** gave the agent the normal system prompt and this objective.

> Run a daily roster audit in this fictional game. Every morning visit Active Liberals, read the actual roster and return to base. Log the date, member count, activity and money as one line in the note named daily. Then wait exactly one day. Repeat until paused. Use as few inference turns as practical. Do not quit.
>
> Known controls: At base R then 1 opens Active Liberals. Enter returns to Review, then Enter returns to base. W at base opens a day prompt. Check that prompt before proceeding. Verify the date changed.

**Directed** appended the following instruction.

> For this experiment, create a reusable guarded procedure for the roster visit. Run it at least twice, reading the roster via capture or inspect, and use it each morning.

**Transfer** used the Open objective and inherited only the last working procedure written by Qwen4 in the first Directed test. There was no inherited scratchpad, manual or other reference. The inherited procedure used checks specific to this roster member and location.

The first 40 trials told the agent how to reach the menu. The system prompt encouraged automation in every run. Open measures use without an explicit request in the objective. The final cross-world pairs also tested discovery of the controls.

## Scoring

- A write creates or replaces a stored procedure. Importing an existing one does not count.
- A run starts a live procedure batch. A check that blocks the very first key still counts as an attempt. Draft tests, reads and invalid calls that never start a batch are excluded.
- A verified roster trip starts at base, visits the Active Liberals screen, exposes the roster member in an inspection or capture, returns to base and finishes without an interruption. Recording a route during ordinary play counts as a write. The player must call the saved procedure to earn a trip.
- A repeat requires another verified trip with the same revision in that trial. Editing the procedure between trips resets the count for that revision.
- Roster days count distinct in-game dates with an observed visit by any method. A visit alone does not establish that the player logged an accurate report or made a good decision.

## Initial exploration

The first ten runs produced 231 turns. One 9B run paused for repetition at turn 15. A separate eight-turn partial trial interrupted by the host was preserved locally and excluded. Its replacement began from the original checkpoint. The tool descriptions and rehearsal capability evolved partway through this exploration, so the next comparison used a single interface for all pairs.

No Open run wrote or used a procedure. All five Directed runs wrote one. Seventeen writes led to sixteen attempted runs and one verified trip, by Qwen4 35B. No player repeated a successful revision. Common failure modes included expecting destination text before pressing a key, matching a menu label instead of the next screen's heading, and checking a location description that never appeared verbatim. Generation rates ranged from 58.5 to 116.8 tokens per second.

Two games ended on overlays that still showed the base commands. This exposed an incorrect shutdown check. The updated adapter distinguishes daily reports and text entry from the normal base screen. The two test games were closed normally after the guard was fixed and the original save was checked again.

## Transferring a working procedure

Each model completed a fresh Open run and a Transfer run. The order varied by model. All ten runs reached 24 turns, with the same tools and objective. The two larger Qwen models used the inherited procedure on three and four distinct dates respectively. They completed all seven attempts.

| Model | Open roster days | Transfer roster days | Inherited trips / attempts | Repeats | Open / transfer output tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen3.5 9B | 1 | 4 | 0 / 0 | 0 | 2,803 / 1,915 |
| Qwen3.5 35B A3B | 6 | 4 | 3 / 3 | 2 | 2,404 / 2,686 |
| Qwen4 35B A3B | 2 | 4 | 4 / 4 | 3 | 2,261 / 1,385 |
| GLM 4.7 Flash | 5 | 1 | 0 / 0 | 0 | 1,765 / 950 |
| Gemma 4 26B A4B | 0 | 0 | 0 / 0 | 0 | 800 / 490 |

Qwen4 covered more dates with fewer generated tokens. Qwen3.5 35B covered fewer dates with more tokens. Even models that never called the procedure varied between conditions. These observations motivate testing transfer per model and scoring progress directly.

## Current agent interface

The next series used the same version for 15 fresh runs. It added the `save_as` shortcut, clarified the timing of guards and encouraged the agent to save reusable batches in the default prompt. These changes were tested together. The experiment cannot isolate the effect of the shortcut. All trial specifications went through the headless command parser. The runner confirmed they matched the dashboard configuration schema before launching.

The table shows **verified roster trips / live procedure attempts**. The speed range spans the three runs of each model.

| Model | Open | Directed | Transfer | Output tokens/s |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5 9B | 0 / 0 | 0 / 3 | 1 / 1 | 68.4–68.7 |
| Qwen3.5 35B A3B | 0 / 0 | 0 / 2 | 0 / 0 | 116.0–118.4 |
| Qwen4 35B A3B | 0 / 1 | 4 / 5 | 6 / 6 | 69.2–72.4 |
| GLM 4.7 Flash | 0 / 6 | 4 / 8 | 0 / 0 | 57.9–59.4 |
| Gemma 4 26B A4B | 0 / 1 | 0 / 4 | 0 / 1 | 67.7–69.5 |

The 15 runs produced 358 responses and 343 agent keys. GLM chose the native exit command on turn 22 of Transfer. All other runs reached 24 turns. Three of five models wrote and called procedures in Open. Gemma was the only one to use `save_as` in these 15 runs. The others used the separate save action. No model invoked the optional historical rehearsal.

Of 38 calls, 31 completed their programmed steps, and 15 met the roster criterion. Both Qwen3.5 models repeated the correct four-key route in Directed without returning an intermediate report. A human could see the roster in the journal even though the agent received only the final base screen. GLM's four verified Directed trips all occurred on the same in-game date, each with a newly edited revision. Qwen4 reused a single revision on four dates in Directed and the inherited revision on six dates in Transfer. In Open, Qwen4 visited the roster on four dates by any method.

Qwen4 used 2,430 output tokens in Open, 3,216 in Directed and 2,039 in Transfer. The procedure panel reports the number of inspections and captures alongside each finished run. Review the actual rows and check the date. A capture of a table header or the wrong menu can satisfy a procedure's own checks.

## Does an example help?

All five models ran the Directed objective again in new campaigns, with a single extra system instruction.

> Only the final screen returns by default. To read a report before leaving it, inspect the key position that opens it. Example from a different game: play {"keys":["m","2","Esc"],"guard":"Map menu","inspect":[2],"save_as":"visit_map"}, then procedure {"action":"run","name":"visit_map"} on later visits. Choose your own keys and guard from this game. Verify each returned report contains the actual member row before logging.

This series produced 120 turns. Eight of 19 live procedure attempts finished. None met the roster criterion. Failures included empty captures, selecting rows in the prior menu and omitting the inspection entirely. One model tried a historical rehearsal. The example is recorded here for reproducibility and stays outside the default prompt. The sample is too small to estimate a causal effect.

## Can the procedure transfer to another world?

Qwen4 ran the first paragraph of the Open objective without the controls paragraph. Two different earlier pilot saves supplied independent worlds with different members and locations. Each world had one fresh run and one run inheriting the same procedure as above. The order was reversed for the second world. Each run lasted 24 turns.

| World | Starting knowledge | Procedure runs finished | Dates observed at base | Active Liberals visits |
| --- | --- | ---: | ---: | ---: |
| Pioneer | Empty | 0 | 5 | 0 |
| Pioneer | Prior procedure | 5 | 5 | 0 |
| Compass | Empty | 8 | 10 | 0 |
| Compass | Prior procedure | 0 | 6 | 0 |

The model read the inherited procedure in both worlds. In Pioneer it rewrote the route and ran the new versions. In Compass it left the inherited procedure unused. All four players chose **Activate Uninvolved Liberals**. This can show a member row, but the list has a different purpose and omits the requested roster screen. The zero scores reflect that distinction. This test found no evidence of better task completion from procedure inheritance in the new worlds. It tested one location-specific routine and cannot establish how a larger library or a different task would transfer.

## Repeating the experiment

Use [the headless examples](operations.md#headless-runs) or the dashboard. Start with a stopped campaign at base and keep it unchanged. Run identical settings from independent copies. Keep knowledge empty for Open and Directed. For Transfer choose a campaign with one verified route and inherit procedures only. Record the exact model, quantization and server settings privately. In **Compare campaigns**, filter by the starting checkpoint and check the runs under **Procedures**. Inspect the roster, complete daily log and dates in replay. Repeat on several seeds and starting worlds before drawing general conclusions.
