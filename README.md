# LCS Agent Lab

Run an autonomous local model against the Windows version of Liberal Crime Squad 4.12.68. Watch the actual 80 × 25 console, rewind to any key, inspect what the player remembered, and compare a new model with a previous player. The dashboard runs on the game PC. Closing its browser tab leaves the agent running.

## First launch on Windows

Install Git, Python 3.10 or newer with pip, and Node.js 22 or newer with npm. Have a working installation of LCS and a local chat model with OpenAI-style function calling. The game and model are supplied separately.

1. Clone the repository. Copy [harness.example.toml](harness.example.toml) to `harness.local.toml` and set `game_dir` to the folder containing `crimesquad.exe`. Set the model ID in your preferred profile. Double-click **Doctor.cmd** to check a disposable game, the keyboard and model discovery.
2. Double-click **Start.cmd**. It opens the local dashboard on port 8765. Keep the launcher running.
3. Choose **New campaign**, give it an objective and select an endpoint and model ID. The initial preset reads the local llama.cpp profile. LM Studio and Ollama presets are available too.
4. For a short first experiment, expand **Inference & autonomy** and set **Turns per run** to 30. A value of zero removes this cap. **Create & start** begins autonomous play. Clear **Start immediately** to create a manual session first.

On first launch the checkout bootstraps uv if needed, syncs Python 3.15 from `uv.lock`, installs the locked web dependencies and builds the local UI. This needs internet access. Game observations and inference go to the selected endpoint. There is no cloud inference fallback.

```powershell
# From the configured checkout
python -B scripts/launch.py doctor --game --models
python -B scripts/launch.py serve --open
```

Alternatively, set `LCS_GAME_DIR` in the launch environment and omit `game_dir`. Restart after configuration changes. Keep local paths, server credentials, saves, recordings and exports private. The default data folder `var/` and `harness.local.toml` are ignored by Git.

## Operator controls

| Control | What happens |
| --- | --- |
| **Start / Resume** | Connects to this campaign's private game. If necessary, launches LCS and selects the one matching native save. The model receives the current screen, objective, scratchpad, index, handoff and recent evidence. |
| **Pause** | Cancels in-flight inference or finishes the current key and cancels the rest of its batch. The process stays open at its current screen. |
| **Take control** | Pauses the agent. Click the console for hardware keys, use the special-key buttons or send literal text. **Return to agent** starts from the resulting state. |
| **Message** | Preserves guidance in the journal. While running, interrupts the old turn and sends the new instruction in a fresh window. A paused campaign stays paused. |
| **Campaign settings** | Changes the objective, model, prompt, context and sampling settings. Applying settings during play restarts the agent's window. |
| **Stop** | At base, sends the normal LCS save-and-quit command. At the title or save picker, exits. In another menu, pauses and offers manual control or explicit discard of unsaved play. |
| **Replay** | Steps through observations, turns, tools, note edits, procedures, context resets, loop warnings, saves, guidance or individual events. Playback has its own cursor and speed. A live agent keeps running unless you pause it. |
| **History** | Search phrases, filter event types, open an event to seek, expand the selected event for raw details or download the full NDJSON journal. |
| **Procedures** | Inspect the agent's code and which revision it ran. Select a recent attempt to replay it, including interrupted attempts. |

**Before a reboot, stop from base and check the native save.** The dashboard can reattach to a still-running game after a server restart. After a game or Windows restart only the game's own saves can restore gameplay. LCS normally autosaves between days. The journal preserves what happened after a checkpoint, including unsaved moves. It never blindly retypes those moves. Replay is read-only.

## Phone access

Desktop mode binds to loopback. To use a trusted private network, stop the desktop server with Ctrl+C and start **Phone.cmd**. Open the printed phone URL on the same network and enter the access code printed on the PC. To pick an interface explicitly, run `python -B scripts/launch.py serve --open --lan PRIVATE_IPV4` with the PC's private address. A Tailscale IPv4 address also works when both devices are connected.

Anyone with the code and network access can read histories, spend local inference time and control games. The built-in listener uses unencrypted HTTP. Use a trusted network or private VPN, keep the code private and avoid internet port forwarding. The launcher leaves firewall rules unchanged. For a larger grid, expand the terminal, rotate the phone or tap the magnification button.

## Experiments

**Blind** is the default. The model gets controls, its objective and visible observations. **Knowledge & inheritance** can add the installed text manual, pasted material, a snapshot of prior notes, prior procedures or a combination. Each new game has its own working directory. Changing a copied entry leaves the parent untouched. Inherited strategies may be wrong. Check their use in replay.

For a repeat experiment, open **New campaign** and use **Copy settings from**. This fills in the prior objective, prompt, model and run parameters. Under **Knowledge & inheritance**, set **Starting game** to a copy of one stopped campaign's save to give multiple models the same initial state. Choose the knowledge condition separately. A new experiment has its own journal and never writes to the source save.

Open **Campaigns → Compare campaigns** to filter by model, campaign name, knowledge or starting checkpoint. The checkpoint selector matches the full save fingerprint. Sort by speed, completed procedures, keys per batch or output tokens per agent key. A completed procedure finished without interruption and sent keys or collected data. The panel counts edits, rehearsals, invocations and completions separately. Select a campaign name to inspect what happened. A lower token cost can also come from repeating an ineffective action. Check actual progress in the recording.

The agent can use `play`, `observe`, `memory`, `procedure` and `compact`. It can [save a batch while playing](docs/agent.md#learn-a-route-while-playing), inspect selected keys, guard menu transitions, extract fixed-width tables, count values by column or edit and reuse parameterized procedures. The model can test a draft against a recorded sequence before trying it live. Procedures have a finite set of operations and no host code execution. The dashboard shows actual messages, calls and reasoning when returned by the model server. If the server omits reasoning the harness leaves it absent.

The totals show agent runtime, last and average generation speed, token use, window utilization, resets, retries, key counts and keys per batch. Hover over the token count for cache reuse and estimated turns. A batch is one model keyboard call or procedure invocation, including a rejected guard. Manual keys and lifecycle actions are separate.

- [Tools, sample procedures and context design](docs/agent.md)
- [Endpoints, storage, diagnostics and recovery](docs/operations.md)
- [Project layout, tests and installation from source](docs/development.md)
- [Validation on the Windows build](docs/validation.md)
- [How five local models used and inherited procedures](docs/procedure-study.md)

## License

The original harness code is available under the [MIT License](LICENSE). The dashboard bundles Preact and Lucide with their [third-party notices](THIRD_PARTY_NOTICES.txt). Liberal Crime Squad is supplied separately and retains its own license. This repository contains no game source, executable, manual, art or music. The harness launches a separate, unmodified game process and interacts through ordinary console input and output.
