# Linux workspace

The agent can use Bash, CPython 3.14 and its standard library. Each command starts in `/workspace`. Files persist across commands, context resets, dashboard restarts and Docker restarts. Use files for state, since variables, processes, the current directory and environment changes end with the command. Windows owns the actual game and the SQLite journal.

## Installation

Use a Docker Engine running Linux containers. Either of these arrangements works with the launcher.

- For [Docker Desktop on Windows](https://docs.docker.com/desktop/setup/install/windows-install/), leave `wsl_distribution` unset. Verify `docker info --format '{{.OSType}}'` prints `linux`.
- For Docker Engine in WSL2, use a separate Ubuntu distribution. [Import a distribution](https://learn.microsoft.com/en-us/windows/wsl/use-custom-distro) with a distinct name such as `LCS-Docker`. Inside that distribution use [Docker's Ubuntu installation instructions](https://docs.docker.com/engine/install/ubuntu/) with the signed apt repository, Docker Engine, CLI, containerd and Buildx. Enable and start the Docker service in that distribution. Verify `wsl.exe -d LCS-Docker -u root --cd / --exec docker info --format '{{.OSType}}'` prints `linux`. Set the distribution name below. Other distributions and global WSL resources can stay as they are.

In `harness.local.toml` use the existing section. The limits apply to each running workspace command. The Docker daemon, VM, dashboard and inference process use additional system resources.

```toml
[workspace]
wsl_distribution = "LCS-Docker"  # omit for Docker directly on PATH
memory_mib = 4096
# cpus = 8           # omit to use normal OS scheduling
pids_limit = 1024    # 0 removes the Docker PID limit
timeout = 1800       # seconds, 0 for unlimited time
```

Build the image once and rebuild it after changing guest code or updating to a release that changes the image.

```powershell
python -B scripts/launch.py workspace
python -B scripts/launch.py doctor --game
```

The Docker build downloads a digest-pinned official Python base when missing. Its build context contains only a Dockerfile, the installed `lcs` package and the command bridge. The image tag depends on these sources. Gameplay runs with `--pull=never`. If the image is unavailable, direct keyboard tools and replay still work.

## Writing a program

A `shell` tool call takes a single Bash `command`. Here is a complete example command for a synthetic label. No keys are needed to develop or test a parser.

```bash
cat > software/roster.py <<'PY'
def entries(rows):
    return [line.split(' - ', 1)[1].strip() for line in rows.splitlines()
            if len(line) > 4 and line[1:4] == ' - ']

if __name__ == '__main__':
    from lcs import screen
    print(entries(screen()))
PY
python -c "from roster import entries; assert entries('A - Example') == ['Example']"
python software/roster.py
```

`software/` is on the Python import path. Put reusable programs and tests there. Save the current roster, ledgers, logs and captured observations elsewhere in `/workspace`. The shell can create, edit, inspect, import and run files normally. A failed Python call returns a normal traceback. Commands return a combined output stream and exit code. For long output the immediate receipt gives a preview and a corresponding journal event. The journal preserves up to 64 KiB. For longer output the receipt points to the complete `.lcs-output-*.log` file in the volume. Read selected portions with `head`, `tail` or Python. Redirect to a named file to control its location.

The following example works with observations this campaign has already acquired. An unvisited screen will yield no matches.

```python
from pathlib import Path
from lcs import grid, history, memory, play, screen

print(grid()["id"])
for row in history("Active Liberals", limit=3):
    if not row["transient"]:
        Path("sample.txt").write_text(screen(at=row["id"]))
        break
print(memory("list", query="docs/"))
```

| Function | Effect |
| --- | --- |
| `screen(at=None)` | Live or recorded plain text, preserving rows and spacing. |
| `grid(at=None)` | Screen event ID, lines, width, cursor and zero-based colour spans. |
| `history(query="", *, before=None, after=0, limit=10)` | Matching screens, newest first. Both event ID bounds are exclusive. Request any positive number or use `limit=None` for all matches. For large histories, pass the oldest ID as `before` to page through results. |
| `play(keys, guard=None, *, after=None, checks=(), inspect=(), stop_on=(), details=False)` | Press one key or a list through the normal, journaled game interface. Returns text or, with `details=True`, the batch result including inspection and event IDs. An optional Python `guard` checks the current screen. A failed guard, explicit check or stop condition raises `lcs.PlayInterrupted`, a `RuntimeError`. Catch it, inspect `exc.result["sent"]` and `exc.result["text"]`, then continue. A missed `after` returns the actual screen with a warning or a `mismatch` field in detailed mode. |
| `memory(action, **kwargs)` | The same note, document, receipt and search actions as the [memory tool](agent.md#durable-notes). |

See `python -c 'import lcs; help(lcs)'` for the installed API. A container-local Unix socket lets ordinary Python subprocesses use the same API. Game calls are serialized. Use one writer to avoid competing keyboard sequences.

## Events and control

`trigger` can run a short shell command automatically after gameplay changes the visible screen. For example, a model that has written its own `audit.py` might register this rule.

```json
{"action":"set","name":"audit","when":"Active Liberals","command":"python software/audit.py","times":3}
```

Matching uses literal case-insensitive text on the current stable screen at a turn boundary. At most one trigger runs per boundary. There are up to eight named rules with 1–25 firings each. The harness consumes a firing before execution, records the result and removes a failed rule. Use `list` or `remove` to manage rules. They stay with their campaign and are cleared on native save restoration. A Python program can also observe the screen, make decisions, send batches and update records in one invocation.

Pause or take control to stop a command. A key already delivered can take effect. A stopped process may have changed files. Check the grid, execution history and files before repeating anything. Subsequent file snapshots refresh the dashboard. A host crash can leave the container running until its deadline. With unlimited time, use the exact container name from the `command` event to stop an abandoned container on the configured Engine. An exclusive directory lock prevents another command entering the volume during that interval.

## Boundaries and limits

The container runs as UID 10001 with a read-only image, dropped capabilities, no new privileges and [loopback-only networking](https://docs.docker.com/engine/network/drivers/none/). It has a private [named volume](https://docs.docker.com/engine/storage/volumes/), a writable temporary filesystem and shared memory. Host folders, the Docker socket, model service, game, saves and journal stay outside the guest. The game and memory API provide the documented observations. Treat programs, documents and output as untrusted on the host.

[Docker resource limits](https://docs.docker.com/engine/containers/resource_constraints/) apply to each running command. The memory ceiling includes temporary memory use and allows no additional swap. It reserves no physical RAM. Workspace reports measured cgroup peak separately from the ceiling. Windows commit, physical memory, WSL usage and GPU allocations are separate host measurements. There are no cumulative shell budgets for API calls or keystrokes. Game calls use a 1 MiB request frame. Ordinary files are limited by available storage. Watch free disk space on long campaigns.

The **Workspace** tab records changed regular files, with contents through 128 KiB per file and metadata for larger files. There is no file-count or combined size cutoff. Previews skip links, special files, `.git`, `.cache` and `__pycache__`. Snapshot warnings indicate a partial view.

Software inheritance copies the entire `software/` tree into a fresh volume at campaign creation. Stop or pause the parent first so no command is writing. A separate copy step reads the locked parent volume without executing campaign code. It preserves packages, databases, resources, links and empty directories. The child runs with only its own volume. Files outside `software/` and triggers stay with the parent. Legacy campaigns without a volume can transfer only files for which the journal holds contents.

## Backup and recovery

Keep the stopped campaign directory and volume together. Find the volume name in its `workspace` journal event. The journal contains file revisions but cannot replace a complete volume backup. For a dedicated WSL installation, stop the harness and back up the distribution using [WSL export](https://learn.microsoft.com/en-us/windows/wsl/basic-commands#export-a-distribution). Alternatively, follow [Docker's volume backup and restore procedure](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes) for the individual named volume. Restore it under the same name on the configured Engine. Never prune volumes while keeping campaigns you intend to resume.

If a recorded volume is missing, the harness stops the command before launching a replacement. Select the original daemon or restore the volume. Historical journals, recordings and saves from the earlier automation engine remain usable. Those legacy programs are archival only.
