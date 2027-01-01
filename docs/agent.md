# Player tools and memory

## Screen contract

The player sees the actual fixed-width text grid with blank rows and leading spaces preserved. A separate legend groups colour spans by foreground and background using 1-based row and column coordinates. For example, `gray 9:31-41` identifies a dim option without inserting markup into the grid. Hidden cursors are omitted. A normal response limits the legend to 140 spans to protect context. Use `observe` with optional `first` and `last` rows to get full colour detail. The journal always keeps the grid, all runs and any visible cursor with zero-based coordinates.

The Windows adapter reads the console's character and attribute buffers and sends paired key-down and key-up records. No focus, screen OCR, debugger, injected library or game memory access is needed. LCS remains in a private hidden console. The dashboard renders the same characters and colour indices with a web palette.

## Play

A play call is an ordered batch. It returns only the last observation unless `inspect` requests intermediate ones. Each named key counts once. Literal text counts once per character. Checks and inspections count individual keys starting at one. Text matches are case-insensitive substrings. `guard` applies before a step, `checks` after specific keys, `after` after the step, and `stop_on` after every key.

```json
{
  "keys": ["Space", "Orchid", "Enter"],
  "guard": "Press ESC now to quit",
  "checks": [{"at": 1, "expect": "name for the save file"}],
  "inspect": [1, 7],
  "after": "Advanced Gameplay Options",
  "stop_on": ["Choose a Save File", "Are you sure"]
}
```

Here Space opens a new game, six letters enter a world name and Enter confirms it. If a saved world exists the batch stops before typing a name. A failed check also skips pending calls in the same response. Previously sent keys stay sent. Each settled observation, even for an ignored key, is recorded. The result includes the event IDs `start_screen` and `end_screen`. Very brief repaints between observations may not be sampled.

### Learn a route while playing

Add `save_as` to a play call to keep an uninterrupted batch. For example, a player who knows how to open and close the roster can inspect the second screen and keep all four keys, including the checks, for future visits.

```json
{
  "keys": ["R", "1", "Enter", "Enter"],
  "guard": "R - Review",
  "checks": [{"at": 2, "expect": "Active Liberals"}],
  "inspect": [2],
  "after": "TAB - Next Squad",
  "save_as": "visit_roster"
}
```

The player can then call `procedure` with `{"action":"run","name":"visit_roster"}`. Saving a batch requires a new name and at least one sent key. An invalid or existing name rejects the call before input. An interruption leaves the library unchanged. To edit the route or add parameters, read the saved steps and use `procedure` with `action` set to `save`. Completion means the specified checks passed. Choose meaningful checks and verify the resulting screen.

Use `Enter Space Esc Tab Backspace Up Down Left Right Home End PageUp PageDown Delete Insert F1` through `F12`, or printable ASCII. Named keys ignore case. `text:Tab` types three letters. Use simple letters, digits, spaces, underscore or hyphen for save names. LCS interprets these as local filenames. The harness blocks path syntax and reserved file names on this prompt.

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

Each line is a separate call. List supports a prefix, search returns matching excerpts from the current library and history uses full-text search over prior events. For older history use the returned `older_than` event ID as `offset`. A read returns up to 5,000 characters from a 0-based offset. Notes hold up to 64,000 characters each. Large documents are split into addressable 6,000-character sections under `docs/manual/` or `docs/operator/` and are read-only. List and search use result offsets. The player chooses which notes to consult. The harness never sends private server credentials or opens arbitrary document paths for it.

## Procedures

A procedure stores an ordered list of steps. The model can read one, change it, save it again under the same name or delete it. Previous revisions remain visible in replay. Each step accepts the play fields plus `when` to skip a step if text is absent, and `capture` to collect nonblank lines. Capture can filter by `contains` and a 1-based inclusive row range. Each result includes a label, count and lines.

This example illustrates roster collection in a hypothetical menu. The guards and letters must come from the actual game observations.

```json
{
  "action": "save",
  "name": "inspect_roster",
  "description": "Visit each selected roster entry and return just its skill lines.",
  "steps": [
    {"guard": "Roster", "keys": ["{letter}"], "after": "Profile"},
    {"capture": {"label": "{person}", "first": 2, "last": 15, "contains": "skill"}},
    {"guard": "Profile", "keys": ["Esc"], "after": "Roster"}
  ]
}
```

```json
{
  "action": "run",
  "name": "inspect_roster",
  "rows": [{"letter": "a", "person": "Ada"}, {"letter": "b", "person": "Bob"}]
}
```

The rows repeat the whole procedure within a single inference turn. Common `args` supply defaults and a row can override them. Use `{"action":"read","name":"inspect_roster"}`, `{"action":"list"}` or `{"action":"delete","name":"inspect_roster"}`. The agent can turn collected rows into a note on its next turn. A single call is limited to 128 individual keys, 32 source steps and 100 expanded steps. All rows and budgets are validated before the first key. The interpreter performs literal parameter substitution. It has no Python evaluation, shell, network access, file operations or recursion.

### Fixed-width reports

For a table with a name in columns 5 through 24 and a status in columns 34 through 41, a capture can extract both values and count rows by status. The positions are 1-based and inclusive. Each returned field has its outside whitespace stripped. Set `summary_only` to true to return only the label, row count and grouped counts. A different game layout needs different bounds.

```json
{
  "action": "save",
  "name": "status_report",
  "description": "Read the visible roster page and count members by status",
  "steps": [{
    "guard": "CODE NAME",
    "capture": {
      "label": "members",
      "first": 3,
      "last": 22,
      "columns": {"name": [5, 24], "status": [34, 41]},
      "group_by": "status",
      "summary_only": false
    }
  }]
}
```

### Test before running

The player can rehearse a stored procedure or a draft using exactly the same interpreter as live play. Get a starting screen ID from a prior batch or a `memory` history search with `kind` set to `screen`. Replace the example number with that ID.

```json
{"action":"test","at":123,"name":"status_report"}
{"action":"test","at":123,"steps":[{"guard":"Roster","keys":["{letter}"],"after":"Profile"}],"args":{"letter":"a"}}
```

Rehearsal returns the number of matched keys, captures, inspections, the last historical screen reached and the unchanged live screen. It sends zero keys. A key must match the next recorded input exactly and have an observation in the same batch. The first divergence, missing receipt, interruption, intervening redraw or process boundary stops the test. A successful rehearsal only describes the recorded sequence. Keep the live guards in place. The journal records the test request and outcome, while a draft leaves the procedure library untouched.

### Review a procedure

In **Procedures**, choose a saved procedure to see its definition and up to eight recent runs of that revision. The source distinguishes inherited procedures from those written in this campaign. Select an attempt to move replay to its result. Expand the report to read captured rows and intermediate inspections, or step back by screen to see individual inputs. **Activity** shows these reports during live play too. The journal preserves full reports even when a large tool response is shortened to fit the agent's context budget.

Select the revision number to see when it was written. The list respects the playhead, so a batch with no result yet stays marked **No result**. **Finished** means the procedure sent keys or collected a report and passed its checks. A completed run can still be strategically wrong. A route marked **Final screen only** can cross a useful report without giving its contents to the model. Use `inspect` on the key that displays the report or place a `capture` before the step that closes it.

## Context management

The active conversation grows by complete assistant and tool rounds. The harness reserves the requested output budget, measures the latest provider-reported prompt when available and estimates subsequent growth. Estimates include tool schemas. A warning appears at 70% of the remaining input budget. At 91% the next request opens a fresh window. Either threshold can be crossed in one large tool reply. A provider overflow triggers one smaller rebuild before surfacing repeated failure.

The model can save notes and invoke `compact` earlier.

```json
{"summary":"Phase 2. Verified two roster pages. Read roster/Ada. Next, check whether training changes cash before repeating the assignment."}
```

The next window includes the objective, system instructions, recent operator guidance, last voluntary handoff, scratchpad, library index, recent receipts and current grid. The index leads with names and brief descriptions of up to five recently edited procedures. Long excerpts are bounded. Automatic resets use actual tool evidence and the last model-authored summary. No additional model performs a speculative rewrite. A resume after pause also starts a new window and contributes to the reset count. Reasoning is kept in the journal, separate from the messages sent back to the player.

## Repetition

Two independent checks can warn the player, trigger a fresh context and eventually pause. The first looks for three, five or eight repetitions of an action and screen pattern up to six turns long, or consecutive turns without an effective action. The second tracks the last 256 observed grids including intermediate screens. It counts turns without a new text or colour layout, even if the model keeps changing its action. Its thresholds are 16, 32 and 64 turns. A task that deliberately visits the same few menus can trigger this safeguard. Inspect the loop events and the surrounding game screens before resuming. Resume clears the counters.

## Design influences

- The [original Vending-Bench paper](https://arxiv.org/abs/2502.15840) studied scratchpads, external stores and long-run failure modes. Here the scratchpad returns automatically, named notes support precise edits, and SQLite supplies local retrieval without a separate embedding service.
- [Vending-Bench 2](https://andonlabs.com/evals/vending-bench-2) emphasized sustained play. The harness records both routine work and stalls. [Epoch's technical review](https://epoch.ai/benchmarks/vending-bench-2/review) motivated separate accounting for exposed reasoning, explicit handoffs and reported versus estimated token usage.
- [Vending-Bench 3](https://andonlabs.com/evals/vending-bench-3) reported both gains and errors from scripts. Here bounded procedures share the same input path, guards, history and interruption controls as ordinary play.

A single run cannot establish that inheritance improved competence. Compare repeated runs with a common objective, model, sampling settings, budget and knowledge condition. Native LCS worlds vary. Record failure rates and the trajectory of useful progress alongside tokens or keys per batch.
