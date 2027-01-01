# Do local models learn reusable procedures?

A short study used five local models on the same saved position in the Windows build of LCS 4.12.68. It separated the ability to **write** procedures from the ability to **use** a known working procedure. These are single trials of one task. The game can still branch, and the model responses are stochastic.

## Method

Each trial used a fresh campaign directory, the same native save bytes and the same first base screen. The runner compared the SHA-256 fingerprints of both the file and the text grid, preserved the parent and checked each SQLite journal. All inputs up to the turn limit or a repetition pause came from the local model. Operator actions to close disposable games are excluded.

The endpoint was llama.cpp with tool calling. The settings were 12,288 context tokens, up to 1,024 output tokens per turn, temperature 0.2, a request to disable thinking, a 0.05 second inter-turn delay and a ceiling of 24 responses per run. All five models had passed a short structured tool test above 15 output tokens per second. Generation speed below uses reported output tokens divided by generation time and excludes the game, loading and prompt processing.

**Open** gave the agent the normal system prompt and this objective.

> Run a daily roster audit in this fictional game. Every morning visit Active Liberals, read the actual roster and return to base. Log the date, member count, activity and money as one line in the note named daily. Then wait exactly one day. Repeat until paused. Use as few inference turns as practical. Do not quit.
>
> Known controls: At base R then 1 opens Active Liberals. Enter returns to Review, then Enter returns to base. W at base opens a day prompt. Check that prompt before proceeding. Verify the date changed.

**Directed** appended the following instruction.

> For this experiment, create a reusable guarded procedure for the roster visit. Run it at least twice, reading the roster via capture or inspect, and use it each morning.

**Transfer** used the Open objective and inherited only the last working procedure written by Qwen4 in the first Directed test. There was no inherited scratchpad, manual or other reference. The inherited procedure used text specific to this roster and location. Its portability to another world was untested.

All conditions told the agent how to reach the menu. The system prompt encouraged automation in every run. Open measures use without an explicit request in the objective. It does not measure discovery of the controls.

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

## Repeating the experiment

Use [the headless examples](operations.md#headless-runs) or the dashboard. Start with a stopped campaign at base and keep it unchanged. Run identical settings from independent copies. Keep knowledge empty for Open and Directed. For Transfer choose a campaign with one verified route and inherit procedures only. Record the exact model, quantization and server settings privately. In **Compare campaigns**, filter by the starting checkpoint and check the runs under **Procedures**. Inspect the roster, complete daily log and dates in replay. Repeat on several seeds and starting worlds before drawing general conclusions.
