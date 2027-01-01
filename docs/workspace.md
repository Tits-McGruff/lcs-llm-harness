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
memory_mib = 512
cpus = 1
timeout = 45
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

`software/` is on the Python import path. Put reusable programs and tests there. Save the current roster, ledgers, logs and captured observations elsewhere in `/workspace`. The shell can create, edit, inspect, import and run files normally. A failed Python call returns a normal traceback. Commands return a combined output stream and exit code. For long output the immediate receipt gives a preview and a corresponding journal event. The journal preserves up to 64 KiB of output. Redirect substantial output to files and ask for selected excerpts.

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
| `history(query="", before=None, limit=10)` | Up to 20 earlier matching screens, newest first. Pass the oldest ID as `before` to continue. |
| `play(keys, guard=None, *, after=None, checks=(), inspect=(), stop_on=(), details=False)` | Press one key or a list through the normal, journaled game interface. Returns text or, with `details=True`, the batch result including inspection and event IDs. Interrupted calls raise an exception and suppress further input for the command. |
| `memory(action, **kwargs)` | The same note, document, receipt and search actions as the [memory tool](agent.md#durable-notes). |

See `python -c 'import lcs; help(lcs)'` for the installed API. The bridge uses dedicated file descriptors. Python subprocesses that close inherited descriptors can run normal tests but need to keep `LCS_IN` and `LCS_OUT` open to call the live API. Use a single process at a time for game calls.

## Events and control

`trigger` can run a short shell command automatically after gameplay changes the visible screen. For example, a model that has written its own `audit.py` might register this rule.

```json
{"action":"set","name":"audit","when":"Active Liberals","command":"python software/audit.py","times":3}
```

Matching uses literal case-insensitive text on the current stable screen at a turn boundary. At most one trigger runs per boundary. There are up to eight named rules with 1–25 firings each. The harness consumes a firing before execution, records the result and removes a failed rule. Use `list` or `remove` to manage rules. They stay with their campaign and are cleared on native save restoration. A Python program can also observe the screen, make decisions, send several guarded batches and update records in one invocation.

Pause or take control to stop a command. A key already delivered can take effect. A stopped process may have changed files. Check the grid, execution history and files before repeating anything. Subsequent file snapshots refresh the dashboard. A host interruption leaves the container subject to its own deadline. An exclusive directory lock prevents another command entering the volume during that interval.

## Boundaries and limits

The container runs unprivileged as UID 10001 with a read-only image, no Linux capabilities, no new privileges and [loopback-only networking](https://docs.docker.com/engine/network/drivers/none/). It receives only its own [named volume](https://docs.docker.com/engine/storage/volumes/), a 64 MiB temporary filesystem, the shell command, any inherited software and the limited interface above. There is no host folder, Docker socket, model endpoint, journal, executable or save mount. Documented runs can read the supplied texts through memory. A blind start has no documents or inherited library. Files and notes can contain knowledge, so count any inheritance as a separate experimental condition.

[Docker resource limits](https://docs.docker.com/engine/containers/resource_constraints/) apply to memory, swap and CPU. Other limits include 64 processes, 256 open files per process, 16 MiB per written file and 256 API requests or 128 individual keys per shell invocation. The host records the cgroup memory peak when available. The file-size limit is per file. Watch disk space during long runs. Ordinary container isolation is designed for a personal local experiment. Use only a trusted local Engine and treat all scripts, output and documents as untrusted data on the host.

The **Workspace** tab shows regular files from completed command snapshots and the associated execution events. It captures content for files up to 128 KiB each and 2 MiB combined, with a 512-entry traversal limit. Larger files can stay in the volume with metadata only. Links, special files and cache or version-control directories are skipped. Inheritance copies captured regular files under `software/` to a fresh volume. It does not copy environment variables, triggers or unrelated files. Inspect snapshot warnings before transfer.

## Backup and recovery

Keep the stopped campaign directory and volume together. Find the volume name in its `workspace` journal event. The journal contains file revisions but cannot replace a complete volume backup. For a dedicated WSL installation, stop the harness and back up the distribution using [WSL export](https://learn.microsoft.com/en-us/windows/wsl/basic-commands#export-a-distribution). Alternatively, follow [Docker's volume backup and restore procedure](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes) for the individual named volume. Restore it under the same name on the configured Engine. Never prune volumes while keeping campaigns you intend to resume.

If a recorded volume is missing, the harness stops the command before launching a replacement. Select the original daemon or restore the volume. Historical journals, recordings and saves from the earlier automation engine remain usable. Those legacy programs are archival only.
