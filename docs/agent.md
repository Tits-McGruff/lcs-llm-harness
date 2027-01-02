# Player tools and memory

## Screen contract

The player sees the actual fixed-width text grid with blank rows and leading spaces preserved. A separate legend groups colour spans by foreground and background using 1-based row and column coordinates. For example, `gray 9:31-41` identifies a dim option without inserting markup into the grid. Hidden cursors are omitted. A normal response limits the legend to 140 spans to protect context. Use `observe` with optional `first` and `last` rows to get full colour detail. The journal always keeps the grid, all runs and any visible cursor with zero-based coordinates.

The Windows adapter reads the console's character and attribute buffers and sends paired key-down and key-up records. No focus, screen OCR, debugger, injected library or game memory access is needed. LCS remains in a private hidden console. The dashboard renders the same characters and colour indices with a web palette.

## Play

A play call is an ordered batch. It returns only the last observation unless `inspect` requests intermediate ones. Each named key counts once. Literal text counts once per character. Checks and inspections count individual keys starting at one. Text matches are case-insensitive substrings. Only `keys` is required. The result includes `sent` and the actual final screen. An optional `after` prediction adds `mismatch` if the expected text is absent. Subsequent calls can still run. Use `checks` at specific keys or `stop_on` after each key for explicit stops. If the display changes during inference, the harness drops the stale action before dispatch.

```json
{
  "keys": ["Space", "Orchid", "Enter"],
  "checks": [{"at": 1, "expect": "name for the save file"}],
  "inspect": [1, 7],
  "after": "Advanced Gameplay Options",
  "stop_on": ["Choose a Save File", "Are you sure"]
}
```

Here Space opens a new game, six letters enter a world name and Enter confirms it. If a saved world exists the batch stops before typing a name. A failed check also skips pending calls in the same response. Previously sent keys stay sent. Each settled observation, even for an ignored key, is recorded. The result includes the event IDs `start_screen` and `end_screen`. Very brief repaints between observations may not be sampled.

`observe` takes a prior screen event ID in `at` or reads the current display. Lines and colours can also be retrieved from [Python](workspace.md#writing-a-program). The live terminal and recorded observations are available to the player. The game’s internal state, save contents and experiment measurements are outside this interface.

## Durable notes

`memory` uses a persistent namespace with a default note named `scratchpad`. Names such as `roster/Ada`, `mechanics/training` or `ideas/to-test` organize notes without granting filesystem access. A write replaces the entire note. Append adds the exact text. Replace requires a unique old substring in `query`. Delete removes the current entry while replay retains every revision.

```json
{"action":"write","text":"Current menu, priorities, outstanding checks and facts I trust."}
{"action":"append","name":"roster/Ada","text":"Day 1. Check skill before recruiting."}
{"action":"replace","name":"roster/Ada","query":"Day 1","text":"Day 2"}
{"action":"list","query":"roster/"}
{"action":"search","query":"recruiting"}
{"action":"read","name":"roster/Ada","offset":0}
{"action":"history","query":"Wait a day"}
{"action":"history","kind":"screen","query":"Roster"}
```

Each line is a separate call. List supports a prefix, search returns matching excerpts from the current library and history uses full-text search over prior events. History returns up to 12 excerpts per call. For older history use the returned `older_than` event ID as `offset`. The [Python history function](workspace.md) retrieves full screens with a separate limit.

A read returns up to 6,000 characters from a 0-based offset. Notes hold up to 64,000 characters each. Large documents are split into addressable 6,000-character sections under `docs/manual/` or `docs/operator/` and are read-only. List and search use result offsets. The player chooses which notes to consult. The harness never sends private server credentials or opens arbitrary document paths for it.

A transferable note has a `knowledge/` prefix. Use other names for this world’s working state. Inherited entries carry the source campaign and revision. The new player can edit its copy. `memory` with `{"action":"receipt","at":123,"offset":0}` reads a prior result by event number in 6,000-character pages. Historical searches return excerpts, and `observe` retrieves complete matching screens.

## Software

`shell` runs one command in persistent `/workspace`. For example, `{"command":"python -c 'from lcs import screen; print(screen())'"}` reads the current grid. `trigger` runs a named command when a changed screen matches a literal string. The player can use saved observations as fixtures, run tests, import helpers, make conditional decisions and maintain its own records. See the [workspace guide](workspace.md) for the Python interface, event rules, output retention, interruption and inheritance.

## Context management

The active conversation grows by complete assistant and tool rounds. The harness reserves the requested output budget, measures the latest provider-reported prompt when available and estimates subsequent growth. Estimates include tool schemas. A warning appears at 70% of the remaining input budget. At 91% the next request opens a fresh window. Either threshold can be crossed in one large tool reply. A provider overflow triggers one smaller rebuild before surfacing repeated failure.

The model can save notes and invoke `compact` earlier.

```json
{"summary":"Phase 2. Verified two roster pages. Read roster/Ada. Next, check whether training changes cash before repeating the assignment."}
```

The next window includes the system prompt, current objective and live observation. Pending tool results and one-time messages take priority. When space permits it includes a voluntary handoff, the scratchpad, the library index with ownership, and compact recent receipts. Handoffs are dated and expire after 24 turns or an intervening operator, configuration or restore boundary. A manual takeover and native reload invalidate stale plans. A restore also rolls operational notes back to their checkpoint. Learned knowledge and workspace files persist. Check ledger dates against the current game before using them.

A delivery cursor is committed with the **next complete model response**. This proves a request containing the observation completed. It cannot prove the model understood it. Timeouts, interrupted streams and unfinished generations leave pending evidence available. If an entire tool round fits, compatible assistant calls, reasoning and tool results stay together. Otherwise a rebuilt context contains paged receipts with IDs and offsets. New results get space beside older pages, including in small contexts. When the grid is identical to the final screen of a paged result, the player sees it once. A crash between tool intent and completion leaves an uncertain-action receipt. The harness checks the live state and never replays those keystrokes automatically.

`recent` may replay up to three complete acknowledged tool rounds across routine resets. `handoff` omits that history. Both retain pending results. A voluntary reset or repetition intervention drops the optional rounds. Neither uses an additional model to invent a summary. One-time operator guidance is delivered through the same cursor. Put a standing order in the objective. A resume after a pause starts a new window and counts as a reset.

The dashboard records only reasoning actually returned by the inference backend. The history setting can send it as `reasoning_content`, `reasoning` or omit it. The automatic profile choice is a model-name heuristic. Verify rendering on the actual server. The generation setting (thinking mode or effort) controls a different part of the request. A model can produce reasoning and then lose it at the next template boundary. The [experiment runner](experiments.md) records these choices, usage and measured prefill cost.

## Repetition

Neutral and replacement prompts log repetition without intervening. In Guided mode two checks can warn the player, trigger a fresh context and eventually pause. The first looks for three, five or eight repetitions of an action and screen pattern up to six turns long, or consecutive turns without an effective action. The second tracks the last 256 observed grids including intermediate screens. It counts turns without a new text or colour layout, even if the model keeps changing its action. Its thresholds are 16, 32 and 64 turns. A task that deliberately visits the same few menus can trigger this safeguard. Inspect the loop events and the surrounding game screens before resuming. Resume clears the counters.

## Design influences

- The [original Vending-Bench paper](https://arxiv.org/abs/2502.15840) studied scratchpads, external stores and long-run failure modes. Here the scratchpad returns automatically, named notes support precise edits, and SQLite supplies local retrieval without a separate embedding service.
- [Vending-Bench 2](https://andonlabs.com/evals/vending-bench-2) emphasized sustained play. The harness records both routine work and stalls. [Epoch's technical review](https://epoch.ai/benchmarks/vending-bench-2/review) identified distorted budgets from counting encrypted reasoning as ordinary text and discarding old messages without a summary. Here a request uses reported prompt counts when available, estimates only subsequent growth, and reserves room for generation. Unreported reasoning remains unknown.
- [Vending-Bench 3](https://andonlabs.com/evals/vending-bench-3) reported both gains and errors from scripts. Here the Linux shell, Python package and event triggers share terminal synchronization and operator cancellation with direct play.

A single run cannot establish that inheritance improved competence. Compare repeated runs with a common objective, model, sampling settings, budget and knowledge condition. Native LCS worlds vary. Record failure rates and the trajectory of useful progress alongside tokens or keys per batch.
