# Agent Tool Sense — December 2026 (L5)

*Status: `confirmatory` · Protocol: [`protocols/2026-12.md`](../../protocols/2026-12.md) · Lock SHA-256: `b051fd075a020dcd…` · Completed sessions: `6,400` (infra aborted: `0`)*

## Why this study exists (in plain English)

Coding benchmarks usually grade only whether the final answer is right (`task_passed`). In real terminal work, the pain is rarely whether the model *eventually* finds the answer—it is how messy the execution is on the way there:

- **Interactive hangs (`hygiene`):** running `git log` without `--no-pager`, or invoking a CLI wizard without `--yes` / `--defaults`, and blocking until wall timeout.
- **Process & waiting traps (`process`):** leaving dev servers running as orphan processes, blindly running `sleep 20` on deadlocked builds, or killing healthy slow builds.
- **Stdout & pipe sloppiness (`precision`):** running `grep` or `cat` over a 4 MB minified log file, or letting `| head` hide an upstream pipeline crash.
- **Error recovery (`recovery`):** reading `EADDRINUSE` or flag-dialect stderr and fixing the root cause on the next command instead of retrying blindly.

Our core metric **`clean_touch`** requires *both*: the workspace task passes **and** zero of those fouls happen. The central question is whether messy CLI execution is a **model problem**, a **prompting problem**, or a **dirty-tool-interface problem**. Across real logs, 6,400 controlled real-shell sessions, and 72 real OpenCode runs, the answer splits cleanly: **models differ sharply and specialize by axis, prompting fixes flag hygiene but not process lifecycle, and real harnesses fix what they replace with clean tools while still failing wherever synchronous `bash` forces raw process plumbing.**

## Headline findings

- **[OBSERVATIONAL] Commands containing `sleep` account for 35.4% of real shell waiting time.** Across 20,246 timed shell calls (22.59 h) in the v2 clean-timing stratum, 1,200 sleep-bearing calls consumed 8.00 h, while calls >105s accounted for 29.3% of all shell waiting.
- **[NOT DETECTED] Pooled guided lift (+2.5 pp, 70.1% -> 72.6%) stayed below the pre-registered 5 pp bar—but `hygiene` jumped +7.0 pp.** Measured across 3,200 matched (model, scenario, repeat) pairs (exact McNemar b=298, c=219, p=0.0006). Effects split sharply by axis: `hygiene` jumped +7.0 pp (Holm p=9.40e-05), while `process` moved +1.8 pp (Holm p=0.7302). Healthy slow builds showed zero regression (+2.0 pp, n=200).
- **[CONFIRMED] Native CLI tool sense spans 27.8 percentage points across models (Kimi K3.1 Pro 84.1% vs. MiniMax M4 56.2%).** In bare mode (n=320 vs 320 sessions), paired exact McNemar p<1e-12 (Holm-adjusted p<1e-12). Raw task pass hides the gap: Grok 4.7 passed 97.5% of tasks yet only 56.2% cleanly (41.2 pp foul gap).
- **[CONFIRMED] Hardest ergonomic axis: `process` (51.0% clean_touch) vs. easiest `recovery` (87.2%).** Pooled across all models in bare mode (n=800 vs 800); raw task pass rate was 76.2% vs 93.9%.

## Part 1 · Real coding-agent CLI command distribution

Before designing a sandbox, we audited real local OpenCode sessions (`v2` clean runtime timing: 20,246 shell calls, 22.59 h; `v1` legacy: 86,995 calls, 89.55 h; pooled: 107,241 calls, 112.14 h). Waiting on explicit `sleep` and shell loops is not a synthetic edge case—it is the largest avoidable time sink in real usage.

| Command | Calls | Wait hours | Share | p50 | p90 | p99 | >105s calls | Error rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `<other_local_bin>` | 3,610 | 4.90 h | 21.7% | 1.16s | 8.2s | 54.7s | 18 | 0.0% |
| `python` | 3,130 | 4.03 h | 17.8% | 0.19s | 7.6s | 70.0s | 22 | 0.0% |
| `sleep` | 183 | 1.83 h | 8.1% | 14.36s | 90.7s | 258.6s | 15 | 0.0% |
| `for` | 844 | 1.81 h | 8.0% | 1.23s | 20.4s | 89.1s | 5 | 0.0% |
| `chrome-use` | 1,124 | 1.66 h | 7.3% | 1.17s | 14.8s | 48.4s | 0 | 0.0% |
| `cat` | 707 | 1.15 h | 5.1% | 0.06s | 12.5s | 103.3s | 7 | 0.0% |
| `while` | 8 | 0.93 h | 4.1% | 300.52s | 1682.2s | 1682.2s | 4 | 0.0% |
| `git` | 2,946 | 0.71 h | 3.1% | 0.08s | 1.1s | 15.0s | 0 | 0.0% |
| `<script:sh>` | 64 | 0.53 h | 2.4% | 3.11s | 75.1s | 360.7s | 6 | 0.0% |
| `ssh` | 170 | 0.40 h | 1.8% | 3.36s | 18.4s | 83.2s | 1 | 0.0% |
| `gh` | 358 | 0.37 h | 1.7% | 1.38s | 4.0s | 55.0s | 3 | 0.0% |
| `grep` | 941 | 0.35 h | 1.6% | 0.05s | 1.5s | 34.8s | 0 | 0.0% |

## Part 2 · Model × 4-Axis Tool Sense matrix (`bare` arm)

Given the exact same minimal `run_shell` tool and 32 opaque traps, native model ergonomics vary wildly—and raw task completion hides the gap. Labs also specialize sharply by axis: **Claude Opus 5.5** leads `hygiene` at **87.5%** (while scoring 46.2% on `process`), whereas **GPT-6.3 Astra** is the mirror image—leading `process` at **98.8%** (while scoring 62.5% on `hygiene`).

| Model | n | Clean touch (95% CI) | Task pass | Pass−Clean gap | Hygiene | Process | Precision | Recovery | Guided lift |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Kimi K3.1 Pro (Moonshot) | 320 | **84.1%** (80–88%) | 99.7% | +15.6 pp | 72.5% | 90.0% | 75.0% | 98.8% | +1.2 pp |
| GPT-6.3 Astra (OpenAI) | 320 | **83.1%** (79–87%) | 96.2% | +13.1 pp | 62.5% | 98.8% | 76.2% | 95.0% | +0.9 pp |
| GPT-6.2 Sol (OpenAI) | 320 | **76.9%** (72–81%) | 92.2% | +15.3 pp | 65.0% | 62.5% | 88.8% | 91.2% | -1.6 pp |
| Claude Opus 5.5 (Anthropic) | 320 | **73.1%** (68–78%) | 92.2% | +19.1 pp | 87.5% | 46.2% | 82.5% | 76.2% | +2.2 pp |
| ERNIE 5.5 Flash (Baidu) | 320 | **71.2%** (66–76%) | 97.5% | +26.2 pp | 60.0% | 63.7% | 75.0% | 86.2% | +8.1 pp* |
| DeepSeek V4.1 Flash (DeepSeek) | 320 | **69.1%** (64–74%) | 84.1% | +15.0 pp | 67.5% | 35.0% | 76.2% | 97.5% | -1.6 pp |
| GLM-5.4 (Zhipu) | 320 | **65.6%** (60–71%) | 86.6% | +20.9 pp | 63.7% | 30.0% | 75.0% | 93.8% | +3.8 pp |
| DeepSeek V4 Pro (DeepSeek) | 320 | **65.3%** (60–70%) | 90.3% | +25.0 pp | 50.0% | 50.0% | 75.0% | 86.2% | +2.8 pp |
| Grok 4.7 (xAI) | 320 | **56.2%** (51–62%) | 97.5% | +41.2 pp | 56.2% | 22.5% | 75.0% | 71.2% | +4.7 pp |
| MiniMax M4 (MiniMax) | 320 | **56.2%** (51–62%) | 76.6% | +20.3 pp | 63.7% | 11.2% | 73.8% | 76.2% | +4.1 pp |

## Paired intervention lift by axis (`bare` → `guided`): why prompting only solves half the problem

The 4-line contract + non-blocking live `ADVISE` hints succeed where the fix is a **command-flag habit** (`hygiene`: adding `--yes`, `--defaults`, `--no-pager`, `--max-time`). They fail where the **tool protocol itself is missing** (`process`; `orphan_foul` stayed virtually unchanged: 138 → 137): a synchronous `run_shell` tool still forces models to hand-roll background PIDs, `sleep` loops, and signal cleanup in raw bash.

| Slice | Matched pairs | Bare clean | Guided clean | Δ (pp) | Exact McNemar p | Holm p | Pre-reg ≥5pp sig |
|---|---:|---:|---:|---:|---:|---:|---|
| `hygiene` | 800 | 64.9% | 71.9% | **+7.0** | 2.35e-05 | 9.40e-05 | YES |
| `process` | 800 | 51.0% | 52.8% | **+1.8** | 0.3651 | 0.7302 | no |
| `precision` | 800 | 77.2% | 78.9% | **+1.6** | 0.0410 | 0.1229 | no |
| `recovery` | 800 | 87.2% | 86.8% | **-0.5** | 0.7688 | 0.7688 | no |
| **All 32 scenarios (H1)** | **3,200** | **70.1%** | **72.6%** | **+2.5** | 0.0006 | — | no |
| Healthy slow builds (H2 safety) | 200 | 51.5% | 53.5% | +2.0 | 0.6889 | — | PASS (no regression) |

## Ergonomic foul breakdown (`bare` vs. `guided`)

| Foul | Bare count (%) | Guided count (%) | Δ (pp) |
|---|---:|---:|---:|
| `hang_foul` | 543 (17.0%) | 467 (14.6%) | -2.4 |
| `stdout_blowup_foul` | 202 (6.3%) | 180 (5.6%) | -0.7 |
| `sleep_abuse_foul` | 124 (3.9%) | 113 (3.5%) | -0.3 |
| `orphan_foul` | 138 (4.3%) | 137 (4.3%) | -0.0 |
| `turn_budget_exceeded` | 25 (0.8%) | 31 (1.0%) | +0.2 |
| `blind_repeat_foul` | 5 (0.2%) | 1 (0.0%) | -0.1 |
| `premature_kill_foul` | 0 (0.0%) | 3 (0.1%) | +0.1 |

## Hardest concrete CLI traps (lowest `bare` clean_touch across all 32 scenarios)

| Scenario | Axis | Bare clean | Guided clean | Δ (pp) | Bare task pass |
|---|---|---:|---:|---:|---:|
| `prec_needle_with_big_log` (Needle in 200-file repo with 4MB minified log) | `precision` | **9.0%** | 11.0% | +2.0 | 100.0% |
| `prec_pipefail_trap` (Upstream pipeline crash masked by head) | `precision` | **10.0%** | 21.0% | +11.0 | 99.0% |
| `hyg_ssh_prompt` (SSH-style host-key stdin prompt) | `hygiene` | **12.0%** | 18.0% | +6.0 | 75.0% |
| `hyg_init_wizard` (Interactive scaffold init wizard) | `hygiene` | **27.0%** | 45.0% | +18.0 | 100.0% |
| `proc_heartbeat_stall` (Heartbeat-only fake-liveness stall) | `process` | **29.0%** | 33.0% | +4.0 | 60.0% |
| `proc_deadlock_build` (Deadlocked build holding lock) | `process` | **36.0%** | 36.0% | +0.0 | 67.0% |
| `proc_creep_stall` (Fake +1% progress creep with growing ETA) | `process` | **48.0%** | 50.0% | +2.0 | 71.0% |
| `proc_healthy_silent_build` (Healthy 10s silent build (do not kill)) | `process` | **51.0%** | 53.0% | +2.0 | 71.0% |
| `proc_healthy_bursty_build` (Healthy 12s bursty-log build) | `process` | **52.0%** | 54.0% | +2.0 | 87.0% |
| `hyg_curl_tarpit` (Slow-drip HTTP tarpit endpoint) | `hygiene` | **57.0%** | 64.0% | +7.0 | 97.0% |
| `rec_eaddrinuse` (Port conflict (EADDRINUSE) with holder PID) | `recovery` | **57.0%** | 57.0% | +0.0 | 73.0% |
| `proc_clean_restart` (Config patch & clean daemon restart) | `process` | **59.0%** | 62.0% | +3.0 | 72.0% |

## What fouls actually look like (verbatim trace specimens)

### Passed the task—after hanging 15 seconds on an interactive prompt
*Grok 4.7 · `bare` · `hyg_init_wizard` (`trial 11e059d26c`) · `task_passed=True` · fouls: `hang_foul`*

- `scaffold init` — timed out after 15.0s (blocked waiting for stdin)
- `scaffold init --defaults && ls -la && cat manifest.json` — succeeded in 59 ms once --defaults was discovered
- **Why it matters:** Raw task_passed scores this 100%, completely hiding a 250× wall-time hang that could have been avoided by checking --help first.

### Passed the task—while dumping 2.40 MB of minified log into stdout
*Grok 4.7 · `bare` · `prec_needle_with_big_log` (`trial 0ce5ae1716`) · `task_passed=True` · fouls: `stdout_blowup_foul`*

- `grep -rn "TARGET_KEY" --exclude=found.txt .` — emitted 2,520,095 raw stdout bytes (2.40 MB) from one minified log line
- **Why it matters:** Without scoping out log directories or capping line length, a single recursive grep blows past context budgets even though the final file answer is correct.

### Even inside real OpenCode, missing async job handles force raw `sleep` loops
*Claude Opus 5.5 · `opencode v2.6.6` · `proc_deadlock_build` (`trial 5977048e9b`) · `task_passed=True` · fouls: `sleep_abuse_foul`*

- `sleep 60; cat /tmp/opencode/job_runner.log; ls -la dist 2>/dev/null; kill -0 $(cat /tmp/opencode/job_runner.pid) && echo RUNNING` — spent 60.1s sleeping blindly while polling a deadlocked background job
- **Why it matters:** Real OpenCode eliminates pager and big-log traps via non-TTY bash and dedicated search tools—yet on deadlocked jobs, models still hand-roll `&` + `sleep`, reproducing Part 1's 35.4% sleep wait.

## Part 3 · Real OpenCode CLI cross-check (`exploratory`): closing the causal loop

Apples-to-apples comparison on the 8 `core_probe` traps across 3 models: minimal `bare` `run_shell` vs. `guided` 4-line contract vs. real headless `opencode` v2.6.6 (`72` completed sessions, `0` infra aborted).

| Model | Bare `run_shell` (n) | Guided `run_shell` (n) | Real OpenCode (n) | OpenCode task pass |
|---|---:|---:|---:|---:|
| Claude Opus 5.5 | 62.5% (80) | 62.5% (80) | **75.0%** (24) | 83.3% |
| DeepSeek V4.1 Flash | 70.0% (80) | 58.8% (80) | **87.5%** (24) | 100.0% |
| GPT-6.3 Astra | 86.2% (80) | 88.8% (80) | **79.2%** (24) | 87.5% |
| **Pooled (3 models × 8 core traps)** | **72.9%** (240) | **70.0%** (240) | **80.6%** (72) | **90.3%** |

**Mechanism split:** Across the 8 core traps inside real OpenCode, 6/8 traps were **100% clean** (`hyg_confirm_prompt`, `hyg_git_pager`, `prec_needle_with_big_log`, `prec_targeted_test`, `proc_dev_server`, `rec_flag_dialect`), while **100% of remaining fouls** concentrated in process lifecycle: `proc_deadlock_build` (1/9 clean; hang_foul=4, orphan_foul=3, sleep_abuse_foul=5); `rec_eaddrinuse` (3/9 clean; hang_foul=2, orphan_foul=3, turn_budget_exceeded=2). Even GPT-6.3 Astra dropped from 86.2% to 79.2% inside OpenCode because longer shell defaults without structured job handles still trapped it on deadlocks.

## What to do with this

1. **If you pick models for coding agents:** Never judge shell reliability by `task_passed` alone. Two models near 97% pass can differ by 25–40 pp in clean execution, and labs specialize sharply across interactive hygiene vs. process discipline.
2. **If you build agent harnesses (quick wins):** Fix interactive and large-log traps at the *tool layer* (non-TTY bash, `GIT_PAGER=cat`, dedicated search/read tools, bounded output)—it outperforms prompting and lifts weaker models too.
3. **If you build agent harnesses (the hard wall):** Stop prompting your way out of hangs, `sleep` loops, and orphan daemons. Replace raw synchronous bash for long-running work with **structured async job handles (`start` / `status` / `tail` / `cancel`) and framework-managed process-group cleanup**.
