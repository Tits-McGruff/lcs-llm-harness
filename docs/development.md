# Development

## Locked source setup

The source checkout uses Hatchling, a `src/` package, uv and Python 3.15, dependency groups, Ruff, ty, pytest, Hypothesis, Playwright and a lock-based dependency audit. Type checking covers the whole package, scripts and tests. The browser uses Preact, TypeScript, Lucide icons and esbuild. Assets load locally with no CDN. The wheel contains the compiled bundle.

```powershell
python -B scripts/validate.py
python -B scripts/validate.py --game "$env:LCS_GAME_DIR" --browser --audit --ci --docker
```

The first command bootstraps a locked environment, builds the UI, checks both languages, runs offline unit and property tests with branch coverage, and builds a wheel. The second adds the installed-game test, headless browser flow, dependency audits, a clean npm install and the offline Linux container tests. Set up [Docker](workspace.md) for that last option. To test restore on an existing disposable copy, supply a path to a known save with `--test-save`. Set `LCS_GAME_DIR` to the installation directory before using the second example or provide a path to `--game`. It is read-only. Real integration tests create disposable campaign directories under the checkout's ignored `.tooling` folder. They never send requests to a language model. On Windows, the browser test defaults to installed Chrome. Set `LCS_BROWSER_CHANNEL=msedge` for Edge. On Linux use Playwright's Chromium build. The native driver requires Windows.

Optionally pass `--test-save PATH` alongside `--game` to run a second native test with a known 4.12.68 save from a stopped test campaign at base with an active roster. This check is independent of random character creation. It reloads a copy, saves at base and starts a separate child. On that child it records a roster visit, reads a previous observation without sending keys, repeats the batch live, compares the observations and checks that Stop sends no input in the slogan editor. The test also creates an ambiguous save menu, checks that repeated Resume attempts still block and verifies that Take control can open the picker. It verifies that the supplied file stayed byte-identical.

For individual steps after setup, use the checkout-local virtual environment.

```powershell
.venv\Scripts\ruff.exe check .
.venv\Scripts\ruff.exe format .
.venv\Scripts\ty.exe check
.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix web run format
npm.cmd --prefix web run check
npm.cmd --prefix web run build
```

When using uv directly, sync with `uv sync --locked`. If the global cache is not writable, set `$env:UV_CACHE_DIR = "$PWD\.tooling\uv-cache"`. The launch and validation wrappers already default to that location. Build the JS bundle before `uv build --wheel`. The Python and npm lockfiles belong in source control. The compiled JS and local dependency folders are ignored.

## Continuous integration

[Validate](../.github/workflows/ci.yml) uses a standard GitHub-hosted Windows runner. The job runs only in a public repository, on publication, pushes to main, pull requests or manual dispatch. The job has read-only repository permissions and runs `python -B scripts/validate.py --browser --ci --audit`. The tests use a scripted game and local HTTP fixtures. No installation, model, credentials or private campaign files are needed. Run the native tests locally as described above.

Before sharing changes, review staged files for machine paths, endpoint credentials, private transcripts and game assets. Keep any custom data directory outside the checkout or explicitly ignore it. Distribute the built wheel with the MIT license and web dependency notices included.

## Boundaries

- `screen.py` defines a text grid, terminal protocol and keyboard vocabulary. `windows.py` owns the game process and a disposable console reader. `win_bridge.py` opens CONIN$ and CONOUT$ through pywin32. A separate child allows the web server to keep its own console. The adapter waits for consumed input and a quiet display, with a three-second ceiling per key. These are observations, not a recording of every paint operation.
- `lcs.py` owns discovery, isolated staging, title, base, filename and save-menu rules. `session.py` connects those rules to the terminal protocol and journal. For another game, adapt discovery and staging, readiness, terminal geometry, save and shutdown behavior, and the game-specific UI label. Preserve the screen and keyboard interfaces so the player, tool engine and history remain reusable.
- `campaign.py` serializes operator controls, snapshots inheritance and owns the single agent task per campaign. `agent.py` handles a sequence of complete generations, validated tools and bounded recovery. Each input has a journal intent. A failed response cannot be retried as a second batch of keys.
- `inference.py` assembles streamed deltas by tool index. It accepts both reasoning fields and tagged output. `context.py` manages complete conversation rounds and handoffs. `tools.py`, `memory.py` and `workspace.py` define the player's capabilities.
- `docker.py` builds the content-addressed guest from three files under `guest/`. The Docker CLI uses only named volumes. The Windows host validates every guest request and applies the same terminal synchronization and stop flag used for direct play.
- `delivery.py` accounts for observations pending acknowledgement. `study.py` records budgeted trials. `evaluate.py` scores immutable event data separately from live play.
- `store.py` writes campaign events, search text and projections in a single SQLite transaction. The last revision at or before the chosen event determines replay state. `web.py` exposes authenticated JSON requests, an NDJSON live stream and an event export. `web/` contains the client source.
- `scripts/launch.py` runs the application via `uv run --locked --no-dev`. This uses the interpreter uv selects, including after automatic environment repair. A current web bundle skips npm. `scripts/validate.py` syncs the locked development environment before running checks. Windows launchers do not install anything system-wide.

## Adding tests

Use small scripted terminals to exercise stale actions, stop conditions and duplicate prevention. HTTP fixtures drive the actual OpenAI SDK parser. Test server profiles with both usage-present and usage-absent responses. The browser regression drives normal user controls across desktop and phone viewports. Separately run the native integration test for changes to console or save handling. For extended play, give the local model a turn ceiling, record the objective, inheritance, profile and context, and keep the resulting journal private.
