# Local results and limits

These are measurements on Windows with one RTX 4080 (16 GiB) and 64 GiB system RAM. Game version 4.12.68 runs in an unmodified Windows console. The local inference service and dashboard also run natively. Guest measurements cover the Linux command only. Keep raw journals, save files, credentials, machine settings and model files outside the public repository.

## Did a local model actually write reusable Python?

**Yes, under a directed objective.** Qwen4 35B A3B Q4_K_M used Bash to write a 3,114-byte Python audit, executed the same revision on five in-game dates, and a second player of the same model inherited and ran it unchanged in a different world. The auditor had to read the live base, review the active count, visit the roster, return through Review to base, print the names, count and funds, and persist the dated record. Reopening the volumes after a restart found the same program digest and only each world's own ledger.

| Evidence | Author | Software-only successor |
| --- | ---: | ---: |
| Distinct dates with matching screen, output and record | 5 | 5 |
| Successful runs of that revision | 5 | 5 |
| Model turns | 23 | 11 |
| Output tokens | 4,893 | 1,350 |
| Prompt tokens | 206,398 | 60,714 |
| Reported prompt cache reuse | 94.8% | 88.6% |
| Active seconds | 123.4 | 55.3 |
| Trial seconds including startup | 156.1 | 63.1 |
| Peak command memory (MiB) | 40.1 | 25.5 |
| Change in active membership, money, elite laws | 0, 0, 0 | 0, 0, 0 |

Both trials ended with normal native saves. A separate read of the starting and ending saves on disposable copies found the same active membership and law positions. Each had one active member and 49 steps remaining across the visible law bars. There were no unpaired tools or unconfirmed gameplay inputs. This is evidence of transfer and lower observed setup cost for the recipient. The two roles had different instructions and worlds, a single seed and explicit route guidance. No causal advantage, independent invention rate or win probability can be estimated from this pair.

The audit pilot used a neutral system message with an explicitly directed task, seed 123, temperature 0.4, 32,768 context, 4,096 maximum output per response, and limits of five game days, 380 active seconds, 19,000 output tokens or 48 turns. The single-slot llama.cpp build 13526 used Q8 K/V, a 7,168 MiB expert cache and 2,048 batch and microbatch. For the equivalent current design use the [runner](experiments.md) with `--design audit --successor OTHER_SAVE_ID --seeds 123 --seconds 380 --turns 48 --days 5 --output 19000 --max-tokens 4096 --slice-seconds 295`. The specific private saves and model-authored source are intentionally excluded.

## What the later journals show

A second directed Qwen4 audit on build 13880 produced five verified dates for the author in 13 turns and seven for the successor in 10 turns. The successor ran the inherited script ten times across four shell commands. Checking each dated record against screens and output recovered successful work that a later error in the same command had obscured.

In a separate eight-trial comparison, all four Qwen4 trials attempted shell work. Each ended after 9–14 turns when Windows commit headroom fell to 12,190–12,250 MiB against a 12,288 MiB threshold. Guest peaks were 24.62–38.98 MiB under the then-current 512 MiB limit. The four GPT-OSS 20B trials reached 130 turns apiece without a shell call. The previous guard policy recorded 75 pre-input refusals and 41 missed final predictions. Unequal exposure prevents a fair model ranking.

Only one of those eight trials had two comparable save measurements. The last base was January 27, 2009 and the last eligible save was January 26. Both showed $447, down $60 from January 1. The other seven trials had baseline evidence only.

In the neutral three-hour Qwen4 trial, the agent saved and quit after 88 minutes 22 seconds of active play and 280 turns. The original runner recorded a clean process exit with `failed: false`. The tool result, input and exit events establish a premature agent exit. Twenty length-limited responses used 81,920 of 224,620 generated tokens (36.5%). Turns 68–78 repeated the same messages, fixed seed and identical reasoning without a tool call. The 34 context resets comprised four worker lease changes, six voluntary compactions, five automatic rebuilds and 19 incomplete-response recoveries. These are observations from the original trial before the recovery change.

## Memory and template checks

A synthetic two-step task tests a guarded batch with one intermediate observation and a fact extracted into memory. Each successful first step gets two continuations, with and without a returned reasoning field. These short probes use a real endpoint. Their generation rates are useful for screening. They are sensitive to prompt length, caching, server build and the number of generated tokens.

- On the initial 32,768-token fixtures, Qwen4 35B, Qwen3.8 27B, Qwen3.5 35B and Gemma 4 26B each answered six of six attempted requests in both requested thinking modes across two starts. The disabled mode stopped exposed reasoning for those probes. Mistral 5 Nano GSQ-RCO IQ2_S still emitted reasoning in all four attempted requests with thinking disabled. That build completed three of four correctly in each mode. An accepted setting alone does not establish its effect.
- One GPT-OSS 20B start using build 13880 answered the initial call and both continuations correctly at about 187 generated tokens/s in aggregate. Qwen4 answered the same three at about 65. The models return different lengths of reasoning. Measure wall time per verified outcome before using that speed difference.
- The automatic reasoning history setting is a heuristic. In llama.cpp [reasoning preservation](https://github.com/ggml-org/llama.cpp/blob/b13880/tools/server/README.md) depends on the template. Compare rendered marker visibility immediately after a tool result and after an intervening user message. Verify the actual slot as well as the model’s advertised maximum. The journal records the request actually sent, including tool arguments and any returned reasoning. The server decides what is ultimately rendered.

## Weight placement and inference

The [GSQ-RCO release](https://huggingface.co/ISTA-DASLab/NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-GGUF) reports retention of 99.9%, 99.8% and 98.7% of its base task average for IQ3_S, IQ3_XXS and IQ2_S. These are the publisher's tasks. Test LCS locally before transferring those results. [Unsloth UD-IQ3_XXS](https://huggingface.co/unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF) is a different build from GSQ-RCO IQ3_XXS. [Upstream MXFP4](https://huggingface.co/ggml-org/NemoChonk-Nano-95B-A7B-Preview-GGUF) keeps routed experts at their native precision and uses a separate MTP draft file.

The initial IQ2_S memory-mapped runs were roughly 41–45 generated tokens/s on the synthetic task. Another placement reached the available-RAM guard, as did an IQ3_S trial. With [upstream expert caching and direct I/O](https://github.com/ggml-org/llama.cpp/blob/b13880/docs/moe-cache.md), IQ2_S passed three requests at about 17 tokens/s, retaining at least 32,555 MiB free system RAM. First prefill was 25.1 seconds and continuation prefills averaged 2.6 seconds. An 8 GiB host tier triggered the Windows shared-memory guard. These settings differ in several respects. They do not isolate a pure direct-I/O effect. No guard was relaxed.

A Qwen4 [ngram speculation](https://github.com/ggml-org/llama.cpp/blob/b13880/docs/speculative.md) pilot produced roughly 61 tokens/s with thinking enabled. The earlier Qwen4 MTP setup could not create a draft context. Neither result justifies a shared preset change. The [vLLM installation notes](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/) require a different deployment path for Windows. [SGLang HiCache](https://docs.sglang.io/docs/advanced_features/hicache_design) and [vLLM prefix caching](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching/) address reuse of attention state. Loading sparse expert weights has separate capacity and storage costs. Neither alternative was installed into the shared inference stack.

## Recovery and native reliability

The original founder-screen exit code `0xC0000409` remains unexplained. A randomized 48-attempt reproduction with `scripts/probe_founder.py --blocks 12 --both-audio-layouts` reached the next expected screen in every case. Each combination of soundtrack present or omitted and immediate or delayed confirmation had 12 trials. This small negative result cannot rule out a rare bug. The harness keeps the interrupted input and last observations, bounds startup recovery to unsaved fresh games and checks the running version even on reattachment.

On the Windows account, `Start.cmd --no-open` reused a running authenticated dashboard. The loopback and LAN addresses each returned 401 without the code and 200 with it. This verifies the local listeners. Testing a separate handset, other inference providers and a full Windows reboot remains separate from those checks.
