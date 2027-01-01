# Windows validation record

The [current experiment results](findings.md) record Linux workspace measurements and model qualification. The older pilot tables below describe the interface available at the time. They are retained as historical observations. Earlier procedure references describe retired tools.

These results come from local tests with the Windows build. The journals, saves, executables and access credentials stay outside Git. See [Development](development.md) for the validation commands.

## Native game

The installed Windows build reported LCS 4.12.68 and produced an 80 × 25 character and colour grid.

- A throwaway game accepted a world name through Windows console key events. An unsafe stop during creation was refused. Detaching and reconnecting preserved the screen. The test completed character creation, stopped at base, reopened the single save and compared the base header. The source installation's top-level file timestamps stayed unchanged.
- A separate test killed just the test dashboard process in the middle of name entry. A new dashboard opened the campaign paused, reattached to the original game PID and read the identical screen. Explicit discard closed the temporary game.
- An independent restore test used a copy of Atlas's save. The copy reopened and saved normally. With a second save present, two successive Resume requests both stopped before inference. Manual control could open the picker. The original save remained byte-identical.
- The test also opened the roster on a child copy, kept the key sequence with `save_as`, rehearsed the four recorded keys without new input and ran the saved procedure live. All three visits produced the same intermediate roster. Stop in the slogan editor left the input history unchanged. The test then returned to base and saved normally.
- LCS occasionally exited with Windows status `0xC0000409` at founder acceptance. This happened with both history settings. The cause remains unknown. The agent can recover at most twice before the first checkpoint, with each exit and dropped batch recorded. Separate tests cover the recovery limit, a pause during input, a save appearing during exit and a previously deleted checkpoint. The native test requires a real save and reload even if recovery occurs.

## Historical local model pilots

The local llama.cpp endpoint served a 9B Qwen model. Each run used temperature 0.45, an output budget of 1,024 tokens and a 0.1 second inter-turn delay. The model selected all gameplay inputs. Each of the following four runs reached its configured turn ceiling.

| Pilot | Starting knowledge | Context | Turns | Agent keys / batches | Largest batch | Resets | Latest game date / reloaded date |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Pioneer | Blind | 12,288 | 64 | 87 / 58 | 16 | 2 | Jan 5 / Jan 4 |
| Atlas | Manual, procedure objective, thinking enabled | 16,384 | 90 | 93 / 74 | 9 | 3 | Jan 1 / Jan 1 |
| Relay | Copy of Atlas's notes and procedures | 12,288 | 180 | 217 / 163 | 25 | 8 | Jan 8 / Jan 7 |
| Compass | Manual and Atlas's notes and procedures | 12,288 | 192 | 335 / 164 | 22 | 13 | Jan 4 / Jan 3 |

An earlier two-turn pilot, Scout, exited from the title with Esc. This led to the title-screen recovery rule. All five SQLite journals passed integrity checks. The four saved campaigns were reopened from disposable copies. Each restored at base with its library intact. The dates above are in January 2009 in-game. An autosave can precede the last screen by a day.

Atlas recorded backend reasoning on 82 turns. It saved, used and revised a startup procedure after being asked to develop one. Relay received a copy and updated its scratchpad but never invoked the inherited procedure. These runs demonstrate the mechanics of inheritance. The varying objectives, worlds and budgets prevent any conclusion about improved competence.

Relay spent its final 85 turns visiting known screens. Replaying the recorded grids through the subsequent repetition detector in isolation triggered a warning at turn 111, a context reset at 127 and a pause at 159. Those are retrospective triggers. The model's reaction to the new prompts would change the trajectory.

Compass ran in two sessions of 96 turns each. The first session closed its registry and console reader. The second opened the journal, verified that the library was unchanged, reattached to the live game with an identical grid and continued. Five resets were voluntary, four were automatic, three were triggered by repetition and one followed the restart. The player issued 335 keys, including a 22-key batch, but did not run the inherited procedure. Later changes put procedure descriptions at the top of the memory index to improve discoverability.

## Comparing local models

The [procedure study](procedure-study.md) compares five local models starting from copies of the same native save. It tracks procedure creation, reuse, actual roster visits and generation cost separately.

## Historical checks and limits

- A full validation run passed 63 tests with 80% branch-aware coverage, Ruff, ty, TypeScript, Prettier, packaging and both dependency audits. An earlier native test recorded a founder exit, recovered and completed a save and reload. Coverage measures the test process and does not count the console bridge child.
- A disposable instance bound to loopback and the auto-selected private IPv4 address on the game PC. Both listeners returned 401 without a code and served the same authenticated dashboard setup with a code. This checks local binding and authentication only. A phone's route to the PC and Windows firewall permissions still depend on the network.
- The earlier browser test exercised sign-in, campaign creation, the live stream, notes, three tool calls in one response, procedure replay, guidance, editing, manual keys, pause, resume, search, comparison filters and stop. It checks five viewport sizes down to 350 × 680 in Chrome using a scripted model and terminal. A separate preview with copies of 21 real journals verified that replaying the first of four uses of an inherited procedure showed only the first attempt. Returning to the latest view showed all four again.
- The launcher was exercised in a clean checkout, and the installed wheel separately ran the game diagnostic. The test suite uses HTTP fixtures for split reasoning tags, streamed tool arguments, non-streaming responses, usage accounting, cancellation and recovery.
- Only the llama.cpp backend was used for live gameplay. Actual LM Studio and Ollama installations, a physical phone connection, a full Windows reboot and a complete winning campaign remain unverified.
