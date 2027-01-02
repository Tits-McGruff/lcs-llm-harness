# LCS Agent Lab

Run an autonomous local model against the Windows version of Liberal Crime Squad 4.12.68. Watch the actual 80 × 25 console, rewind to any key, inspect what the player remembered, and compare a new model with a previous player. The dashboard runs on the game PC. Closing its browser tab leaves the agent running.

## First launch on Windows

Install Git, Python 3.10 or newer with pip, and Node.js 22 or newer with npm. Have a working installation of LCS and a local chat model with OpenAI-style function calling. The game and model are supplied separately.

1. Clone the repository. Copy [harness.example.toml](harness.example.toml) to `harness.local.toml` and set `game_dir` to the folder containing `crimesquad.exe`. Set the model ID in your preferred profile. Set up [Linux containers](docs/workspace.md#installation) and run `python -B scripts/launch.py workspace` once. Double-click **Doctor.cmd** to check a disposable game, the keyboard, Docker image and model discovery.
2. Double-click **Start.cmd**. It opens the local dashboard on port 8765. Keep the launcher running.
3. Choose **New campaign**, give it an objective and select an endpoint and model ID. The initial preset reads the local llama.cpp profile. LM Studio and Ollama presets are available too. For a configured [local worker](docs/operations.md#local-worker), select its profile here.
4. For a short first experiment, expand **Inference & autonomy** and set **Turns per run** to 30. A value of zero removes this cap. **Create & start** begins autonomous play. Clear **Start immediately** to create a manual session first.

The model can write ordinary Python and Bash in a private Docker volume. The installed Python package talks to the live Windows console through the harness. Offline commands default to 4 GiB of memory, normal CPU scheduling and 30 minutes. Set `workspace.timeout = 0` for unlimited time. Pause and Take control remain available. Windows continues to host the game, dashboard and inference.

On first launch the checkout bootstraps uv if needed, installs the locked web dependencies and builds the local UI. Each launch uses `uv run --locked` with the project’s Python 3.15 environment. This needs internet access. Game observations and inference go to the selected endpoint. There is no cloud inference fallback.

```powershell
# From the configured checkout
python -B scripts/launch.py workspace
python -B scripts/launch.py doctor --game --models
python -B scripts/launch.py serve --open
```

Alternatively, set `LCS_GAME_DIR` in the launch environment and omit `game_dir`. Restart after configuration changes. Keep local paths, server credentials, saves, recordings and exports private. The default data folder `var/` and `harness.local.toml` are ignored by Git.

## Operator controls

| Control | What happens |
| --- | --- |
| **Start / Resume** | Connects to this campaign's private game. If necessary, launches LCS and selects the one matching native save. The model receives the current screen, objective, scratchpad, index, handoff and recent evidence. |
| **Pause** | Interrupts inference and shell commands, lets a key already sent finish and cancels remaining keys. The process stays open at its current screen. |
| **Take control** | Pauses the agent. Click the console for hardware keys, use the special-key buttons or send literal text. **Return to agent** starts from the resulting state. |
| **Message** | Preserves guidance in the journal. While running, interrupts the old turn and sends the new instruction in a fresh window. A paused campaign stays paused. |
| **Campaign settings** | Changes the objective, model, prompt, context and sampling settings. Applying settings during play restarts the agent's window. |
| **Stop** | At base, sends the normal LCS save-and-quit command. At the title or save picker, exits. In another menu, pauses and offers manual control or explicit discard of unsaved play. |
| **Replay** | Steps through observations, turns, tools, note edits, file versions, commands, context resets, loop warnings, saves, guidance or individual events. Playback has its own cursor and speed. A live agent keeps running unless you pause it. |
| **History** | Search phrases, filter event types, open an event to seek, expand the selected event for raw details or download the full NDJSON journal. |
| **Workspace** | Read the agent’s files at the selected point, inspect shell commands, output, errors, exit codes and peak memory, and jump to the relevant events. |

**Before a reboot, stop from base and check the native save.** The dashboard can reattach to a still-running game after a server restart. After a game or Windows restart only the game's own saves can restore gameplay. LCS normally autosaves between days. The journal preserves what happened after a checkpoint, including unsaved moves. It never blindly retypes those moves. Replay is read-only.

## Phone access

The example binds to loopback. To serve a phone and desktop together, edit the existing section in `harness.local.toml` and restart the dashboard.

~~~toml
[dashboard]
host = "0.0.0.0"
port = 8765
~~~

Open `http://127.0.0.1:8765` on the desktop or use the PC’s private IP in place of `127.0.0.1` on the phone. Enter the access code printed at startup. For a single launch, `Start.cmd --host 127.0.0.1 --port 8766` overrides the settings. `--no-open` suppresses browser launch. Use [a specific private interface](docs/operations.md#starting-and-stopping) to limit exposure.

Anyone with the code and network access can read histories, spend local inference time and control games. The built-in listener uses unencrypted HTTP. Use a trusted network or private VPN, keep the code private and avoid internet port forwarding. The launcher leaves firewall rules unchanged. For a larger grid, expand the terminal, rotate the phone or tap the magnification button.

## Experiments

A **blind** campaign starts with its objective, available tools and visible console. **Knowledge & inheritance** can add the installed text manual, pasted reference material, selected notes and reusable Python files. A starting save can be copied independently. Each child receives a snapshot. Measure transfer on another world to detect code that assumes a particular roster.

New campaigns default to **Neutral**. Leave additional strategy instructions blank for independent play. The model still sees its tools. Guided play encourages batching, notes and scripting. Use **Compare campaigns** for resource and activity measurements. Inspect the saved evidence for actual gains in resources, membership or political outcomes. A successful command can do nothing useful.

- [Agent tools, memory and context](docs/agent.md)
- [Docker installation, Python API and file persistence](docs/workspace.md)
- [Running and scoring paired experiments](docs/experiments.md)
- [Endpoints, storage, diagnostics and recovery](docs/operations.md)
- [Development and validation](docs/development.md)
- [Campaign results and limitations](docs/findings.md)
- [Earlier Windows checks](docs/validation.md)
- [Earlier menu automation experiments](docs/procedure-study.md)

## License

The original harness code is available under the [MIT License](LICENSE). The dashboard bundles Preact and Lucide with their [third-party notices](THIRD_PARTY_NOTICES.txt). Liberal Crime Squad is supplied separately and retains its own license. This repository contains no game source, executable, manual, art or music. The harness launches a separate, unmodified game process and interacts through ordinary console input and output.
