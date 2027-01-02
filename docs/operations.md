# Operation and recovery

## Starting and stopping

LCS keeps its base commands visible behind some prompts. A daily report replaces the squad navigation line, and the slogan editor displays a cursor. Stop requires an unobstructed base menu to save. If it refuses, take control, read the prompt and finish or dismiss it before stopping again. In the slogan editor, Escape can enter a literal control character.

Run `Start.cmd` or `Doctor.cmd` from this checkout. The wrappers use the system Python only to bootstrap the locked Python 3.15 environment. Run `python -B scripts/launch.py serve --port 8766 --open` to change the default port. After setup you can use `.venv\Scripts\lcs-harness.exe` directly.

A dashboard process owns the data directory. Opening Start again can reuse that running server. Each opened campaign also has an exclusive process lock. Multiple games can run, but the model server may serialize requests, evict models or run out of memory. Start with one active agent. Closing the browser has no effect on play. Ctrl+C in the server terminal pauses the agents and detaches the console readers. Use the dashboard's Stop control at base first if you want a native checkpoint and no open games.

The local server listens at `http://127.0.0.1:8765`. The desktop launcher passes an access token in a URL fragment. The UI removes the fragment and keeps the code in session storage. A second device can paste the printed code. The token is stored at `var/dashboard.key` by default. To rotate it, stop the server and move this file somewhere private before restarting, or set `LCS_HARNESS_TOKEN` to a long random ASCII value in the launch environment. There are no separate read-only permissions. Treat exports and screenshots as private too.

Set [dashboard] host and port in the local file. The default is loopback. Host 0.0.0.0 listens on every IPv4 interface. Alternatively, with the loopback host, use `Start.cmd --lan` to add a private IPv4 listener. If Windows chooses a virtual adapter, pass the PC's desired VPN or private address after `--lan`. Check that the phone can reach the PC and that the Windows firewall permits the chosen port on the intended private network. There is no automatic firewall exception or remote tunnel. The built-in HTTP transport is unencrypted. A phone controls the same server as the desktop and never needs direct access to the model endpoint.

## Inference profiles

Settings are read from `harness.local.toml` on startup. Use `--config PATH` **before** the subcommand to select another file. Paths in that file are relative to it. The server supports OpenAI-compatible Chat Completions, function calls, streaming deltas and optional non-streaming responses. Use your server's actual model ID. The dashboard's model field supports discovery and manual entry.

| Preset | Built-in endpoint | Notes |
| --- | --- | --- |
| llama.cpp | `http://127.0.0.1:8080/v1` | Select a tool-capable model and chat template. The thinking template option sets `chat_template_kwargs.enable_thinking`. See the [server reference](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md). |
| LM Studio | `http://127.0.0.1:1234/v1` | Start its local server, choose the loaded ID and check [tool support](https://lmstudio.ai/docs/developer/openai-compat/tools). |
| Ollama | `http://127.0.0.1:11434/v1` | Use a local model tag. If supported select a reasoning effort. Check the [compatibility API](https://docs.ollama.com/api/openai-compatibility) for model-specific options. |

The harness's context limit is a client budget. Set it at or below the server's actual model allocation. A large client value does not resize a server's KV cache. Set the output budget high enough for reasoning and complete function arguments. If the backend omits usage, estimated turns are labeled. Overall speed uses returned generation timing when present, otherwise time after the first chunk or the whole response for one-shot completions.

For an additional trusted endpoint, add a table to the local file.

```toml
[profiles.lab]
base_url = "http://127.0.0.1:9000/v1"
model = "my-tool-model"
key_env = "LOCAL_MODEL_KEY"
context = 32768
timeout = 180
retries = 3
recover_outages = true
total_timeout = 3600
reasoning_field = "auto"
stream = true
include_usage = false
extra_body = { top_k = 30, min_p = 0.02 }
```

Omit `key_env` if authentication is disabled. It holds the **name** of an environment variable. Keep credentials out of URLs, extra fields, prompts and notes. Set `include_usage = false` if the server rejects the stream usage option. Use `stream = false` for servers with only complete responses. Settings supplied via `extra_body` must be accepted by that backend. The harness sends text observations and function schemas. Choose a chat model that emits structured calls, since text that merely describes a key is never executed.

Inference inactivity uses `timeout` and a complete streaming attempt also has a `total_timeout` in seconds. Generation mode, reasoning history and context allocation are separate. See [verification](experiments.md) for checking template behavior and per-slot lengths.

## Local worker

For an existing trusted `agent_workload` installation, enable the optional profile in `harness.local.toml` shown in [the example](../harness.example.toml). Point `native_config` at the private JSON file described in [Experiments](experiments.md#optional-resource-managed-llamacpp-experiments). Use the exact model ID and alias. Keep this file and all model paths outside version control.

1. Run `python -B scripts/launch.py doctor --profile "Qwen4 bounded" --models --game` to check the configured alias, game and image. Discovery reads the configured model ID. The worker starts on demand.
2. In **Start.cmd → New campaign → Endpoint**, select **Qwen4 bounded**. For the measured preset use a 32,768-token context, 4,096 maximum output and thinking enabled.
3. **Create & start** acquires the existing GPU lease and checks the loaded slot. **Pause**, **Take control** and **Stop** release the campaign worker. A resume starts a fresh worker. Other services keep their own settings.

The bounded preset uses a 5,632 MiB expert cache, 1,024 batch, 128 microbatch, two context checkpoints and Q8 K/V. Its private model settings use `min_free = 0` for the placement-based GPU check, `min_ram_mib = 6144` and `min_commit_mib = 4096` for Windows headroom. The latter two apply during admission and throughout play. A preflight refusal waits before any gameplay. A runtime failure records the reason and pauses. Inspect the campaign and its `var/native/` measurement before resuming. A study stores measurements under its own `native/` directory.

## Data ownership

A new campaign gets `var/campaigns/<id>/`. It contains the following local data.

| Location | Contents |
| --- | --- |
| `game/` | A staged executable, DLLs, art data, private init file, logs and LCS save files. Source saves, scores, soundtrack, original config and logs are excluded. SDL uses the dummy audio driver. Missing music messages in the game's log are expected. |
| `game/.process.json` | The game PID and process start time. The executable path is checked before reattachment. |
| `history.sqlite3` | Append-only events, searchable text, revision pointers and current settings. SQLite may also have active WAL and shared-memory sidecars. |
| `.owner.lock` | Campaign lock maintained by the operating system. Its existence alone does not mean an owner is running. |

The persistent Docker volume is separate. **For a full backup**, stop from base, close the harness and copy the entire campaign directory plus its [Docker volume](workspace.md#backup-and-recovery). Restore it to the same relative location with the server stopped. The history export holds the event stream only. It is useful for analysis and does not contain a playable save. The game itself may delete a save on defeat. A native checkpoint has a fingerprint and an archived copy when available. Use the checkpoint event ID to select a specific starting state. The harness does not roll a defeated game back to an earlier date. Disk usage grows with observations and reasoning. Keep enough free space for a complete run.

## Headless runs

```powershell
python -B scripts/launch.py run --name "Trial" --turns 60 --save-at-base
python -B scripts/launch.py list
python -B scripts/launch.py run --resume CAMPAIGN_ID --turns 60
python -B scripts/launch.py run --name "Independent copy" --checkpoint-from CAMPAIGN_ID --turns 60
python -B scripts/launch.py run --name "Transfer" --checkpoint-from SAVE_ID --inherit-from PLAYER_ID --inherit software --turns 60
```

`run` owns the selected campaign until it exits. Use the dashboard instead for simultaneous control and live viewing. The optional `--save-at-base` requests the native exit at a normal turn limit if the player is at base. Otherwise the game stays open for reconnection. A resumed experiment keeps its settings. An explicit `--turns` updates the stored cap. Use `--turns 0` to remove it.

Use `--checkpoint-from` to copy the single native save of a stopped campaign into a new one. This starts a separate recording and agent memory. The creation event stores the source ID and SHA-256 of the copied bytes. If the source game is resumed and saved again, later copies may have a different fingerprint.

To copy a particular archived save include `--checkpoint-at EVENT_NUMBER`. For library transfer combine `--inherit-from PLAYER_ID` with a choice below. Add `--manual` for the installed game manual or `--documents FILE` for a UTF-8 reference. These options apply to new campaigns.

| Inheritance mode | Content copied |
| --- | --- |
| `knowledge` | Only notes under knowledge/ |
| `software` | Captured files under software/ |
| `learned` | Knowledge and software together |
| `notes` | All notes, including scratchpad and campaign-specific information |
| `both` | All notes and software |

For repeat trials use the same objective, context, generation budget, sampling options and delay. Replace the example checkpoint and model identifiers with values from the local dashboard.

```powershell
$options = @(
    "--checkpoint-from", "SAVE_ID", "--profile", "llama.cpp",
    "--objective", "Check the roster each morning and record changes.",
    "--context", "12288", "--max-tokens", "1024", "--turns", "24",
    "--reasoning", "off", "--temperature", "0.2", "--delay", "0.05"
)
python -B scripts/launch.py run @options --model MODEL_ID --name "Fresh library"
python -B scripts/launch.py run @options --model MODEL_ID --name "Prior software" --inherit-from PLAYER_ID --inherit software
```

Other options include `--top-p` and `--system-prompt`. Keep private material out of command arguments and console logs. Inspect the final state of each copy and return to base to save any progress you want to keep.

## Diagnosing failures

- **Missing or blank game** — run `Doctor.cmd`. Check the full 4.12.68 installation, including pdcurses, SDL DLLs, Visual C++ runtime and the art directory. Prefer a short local data path. A mismatched console title fails startup.
- **Lost dashboard process** — reopen it and use Resume or Take control. The bridge attaches to the campaign's live executable if present. If LCS has exited, the harness launches a new copy and chooses a save only after checking the visible menu. With ambiguous saves, take control and choose manually.
- **Cannot stop here** — the model is paused. Use Take control, return to the base with the visible quit command and use Stop. Explicit discard terminates that campaign's game and loses unsaved progress. A normal stop from base checks the native exit code and whether the save metadata changed. If the dashboard cannot confirm an update, treat the last checkpoint as potentially older.
- **Native process exit** — inspect the exit event and last screen. LCS 4.12.68 occasionally exited with Windows code `0xC0000409` on accepting the founder, with both childhood settings. The cause is unresolved. During an agent batch, an exit on the title or founder setup screen with no previous or current save gets up to two relaunches per dashboard session. Each interruption drops the rest of the batch and returns the new screen to the agent. Manual play leaves the decision to you.
- **Offline model or busy GPU** — run `python -B scripts/launch.py doctor --profile "llama.cpp" --models`. With automatic outage recovery enabled, transient inference failures back off and keep trying until the service returns or the operator intervenes. A partial generation is journaled without executing it. Permanent request or authentication errors need correction. Endpoint profiles connect to an existing service. Only an explicitly configured local worker launches its own process.
- **Shell launch failed** — verify Linux container mode and the chosen Docker Engine, rebuild the [workspace image](workspace.md#installation), then inspect the last execution in Workspace. Persistent data stays on its volume.
- **Repetition** — neutral and replacement prompts log repeated actions. Guided mode warns, resets and can pause. Finite turn limits apply to each Start or Resume, including restarts from changed guidance.
- **Slow or unavailable dashboard** — close old replay tabs, check local disk space and verify the UI assets with Doctor. A phone in portrait mode fits the complete grid by default. Use expanded view for horizontal magnification.
