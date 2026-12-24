# Design Specification: `agent-tool-sense`

**Date:** 2026-12-24  
**Repository:** `~/code/personal/agent-tool-sense` → `https://github.com/BrickerP/agent-tool-sense`  
**Live Report:** `https://brickerp.github.io/agent-tool-sense/`  
**Companion Series:** Sibling to [`BrickerP/agent-stack-index`](https://github.com/BrickerP/agent-stack-index)  
- **`agent-stack-index` (Tool Taste):** *Which tools do coding agents pick when starting a project?*  
- **`agent-tool-sense` (Tool Touch / Ergonomics):** *How well do coding agents operate real CLI tools—and what actually fixes bad instincts?*

---

## 1. Goals, Non-Goals, and Old-Repo Sunset

### Goals
1. **Part 1 — Field Reality (Real CLI Command Telemetry):** Publish a clean, strictly anonymized, `v2/v1`-stratified distribution of concrete CLI commands from real coding-agent sessions (`sleep`, `for/while` loops, `chrome-use`, `python`, `gh`, `git`, `grep`, `cat`, `curl`, `ssh`, `mvn`, `aws`, `docker`), establishing empirically where real foreground waiting, errors, and dead loops concentrate (e.g., `sleep`-bearing commands accounting for `46.6%` of foreground wait hours in local logs).
2. **Part 2 — Controlled Real-Shell Tool-Sense Benchmark (L5 Flagship):** Measure native CLI ergonomics (`Arm A: bare`) and live harness intervention lift (`Arm B: guided`) across **10 frontier models × 32 distinct real-shell scenarios × 10 repeats × 2 arms = 6,400 isolated sandboxed sessions (~32,000 API calls)** with 100% deterministic machine grading (zero LLM-as-a-judge) and statistical power to resolve `~10–11 pp` pairwise model gaps even after Holm multiple-comparison correction (`α = 0.005`).
3. **Real OpenCode Cross-Check (`opencode-probe`):** Run a compact real-harness cross-check (3 models × 8 core scenarios × 3 repeats = 72 headless `opencode` sessions) to separate bare-model native touch from OpenCode-assisted touch.
4. **Architectural Parity with `agent-stack-index`:** Pure stdlib Python 3.11+ (zero third-party runtime dependencies), collection separated from grading, content-addressed resumable JSONL traces, locked confirmatory protocol (`ats lock`), computed claims (`story.py` + `narrative.py`), CI drift check (`ats release --check`), and a calm, readable GitHub Pages report + share cards.

### Non-Goals
- No synthetic text-only `poll/retry/stop/claim` simulators (retired completely with `agent-progress-guard-study`).
- No LLM-as-a-judge scoring; every primary and secondary metric is computed deterministically from sandbox state and raw trace telemetry.
- No untrusted/arbitrary third-party repository execution or network access during benchmark trials (all fixtures are self-contained local files, processes, and loopback `127.0.0.1:0` servers).

### Sunset of `agent-progress-guard-study`
- Archive `BrickerP/agent-progress-guard-study` on GitHub (`gh repo archive`).
- Remove `agent-progress-guard-study` links from `~/code/personal/BrickerP/README.md` (lines 14, 43, 76) and `~/code/personal/BrickerP.github.io/index.html` (lines 510–514); link `agent-tool-sense` once Release `2026-12` is live.

---

## 2. System Architecture

Four pure-function layers mirroring `agent-stack-index`, plus a read-only local field-telemetry extractor:

```text
inputs (versioned text, reviewed in PRs)     collection (local, resumable)             derived (100% CI-reproducible)
config/models.toml        ─┐
tasks/scenarios.toml       ├─► plan ─► trials ─► run ─► data/traces/<exp>/*.jsonl ─┐
prompts/arms.toml          │   (content-addressed)      (append-only raw traces)   ├─► score/infer ─► releases/<id>/
experiments/*.toml        ─┘                                                       │                  ├─ results.json
                                                                                   │                  ├─ metrics.csv
~/.local/share/opencode/opencode.db (ro) ──► field extract ──► data/field/<id>.json┘                  ├─ REPORT.md
                                             (privacy-audited, v2/v1 split)                           └─ site/ + share/
```

### Code Map (`src/agent_tool_sense/`)
| Module | Single Responsibility |
|---|---|
| `config.py` | Parse & validate `models.toml`, `scenarios.toml`, `arms.toml`, `experiments/*.toml`, `release.toml` into frozen dataclasses. |
| `protocol.py` | Validate `protocols/<id>.md` sections (no `TODO`), compute SHA-256 lock (`ats lock`), enforce run gate before confirmatory collection. |
| `field.py` | Read-only SQLite extractor for local OpenCode telemetry: splits `v2` (`session_part`) vs `v1` (`part`), classifies concrete public CLI command families, computes duration quantiles / `>105s` share / error rates / repeat streaks, enforces `assert_privacy_clean()`. |
| `sandbox.py` | Ephemeral per-trial workspace (`mkdtemp`), isolated `HOME`/`TMPDIR`/`PATH`/`GIT_CONFIG_GLOBAL`, loopback server lifecycle, `run_shell` execution with `start_new_session=True`, hard wall timeout + `killpg(SIGKILL)` cleanup, destructive-command guard, orphan process detector. |
| `scenarios/` | 4 self-contained modules (`hygiene.py`, `process.py`, `precision.py`, `recovery.py`) defining the 32 scenarios. Each scenario implements `setup(ctx) -> prompt` and `grade(ctx, trace) -> GradeResult`. |
| `guard.py` | Lightweight live `ADVISE` runtime observer used **only in Arm B**: inspects each `run_shell` result (timeout, `>100 KB` stdout, consecutive identical command repeat, `>=20s` cumulative sleep, background server still running) and appends a concise non-blocking `[tool-guard advise: ...]` hint to the tool output. |
| `providers.py` | Stdlib HTTP adapters for `openai_chat`, `openai_responses`, and `anthropic_messages` (native tool calling for one unified `run_shell` schema), exponential backoff on 429/5xx/network errors, `usage` + `thinking_tokens` (`None` when absent, never `0`), and `FakeProvider` for offline CI tests. |
| `plan.py` | Expand experiment specs into deterministic content-addressed trial records (`trial_id = sha256(...)`) with `--shard i/N` support. |
| `runner.py` | Multi-turn tool loop (`max_turns = 12`), per-provider & per-model concurrency semaphores, resumable append-only writes to `data/traces/<exp>/<model>.jsonl`, clean progress reporting. |
| `opencode_probe.py` | Separate real-harness runner driving local headless `opencode` on the 8 core scenarios for the 72-session cross-check sub-study. |
| `score.py` | Re-grade stored traces offline from raw transcripts + final snapshots (so refining secondary metrics never requires re-calling models). |
| `infer.py` | Wilson 95% CIs, paired McNemar tests (Arm B vs Arm A; model vs model on matched scenario×repeat blocks), Holm-Bonferroni correction across model pairs and axes, repeat flip-rate noise baseline, and MDE calculation. |
| `story.py` / `narrative.py` | Compute headline claims and allowed phrasing strictly from `results.json` + `infer.py` outputs (wording follows statistical significance: `"improved"`, `"outperformed"`, or `"no detectable difference"`). |
| `release.py` / `report.py` / `site.py` / `share.py` | Generate `results.json`, `metrics.csv`, `REPORT.md`, static GitHub Pages HTML (`site/`), and headless-Chrome PNG share cards (`share/`). |

---

## 3. Experimental Design & Scale (L5 Flagship)

### Model Panel (10 Frontier Models Across 6 Labs, Unified Gateway)
All 10 models run through the exact same local minimal tool-loop harness (`run_shell`), reading gateway URLs and API keys exclusively from environment variables (never committed):

| Registry ID | Provider Adapter | Gateway Route | Lab | Notes |
|---|---|---|---|---|
| `claude-opus-5-5` | `anthropic_messages` | `Opus 5.5` | Anthropic | Flag injected gateway prompt if detected |
| `claude-sonnet-5-5` | `anthropic_messages` | `Claude Sonnet 5.5` | Anthropic | Flag injected gateway prompt if detected |
| `gpt-6-3-astra` | `openai_responses` | `gpt-6.3-astra` | OpenAI | Native `function_call` |
| `gpt-6-2-sol` | `openai_responses` | `gpt-6.2-sol` | OpenAI | Native `function_call` |
| `gemini-4-carbon` | `openai_chat` | `Gemini 4 Carbon` | Google | Native `tool_calls` via `oneapi-gemini` |
| `gemini-4-neon` | `openai_chat` | `Gemini 4 Neon` | Google | Native `tool_calls` via `oneapi-gemini` |
| `gemini-4-hydrogen` | `openai_chat` | `Gemini 4 Hydrogen` | Google | Native `tool_calls` via `oneapi-gemini` |
| `deepseek-v4-1-flash` | `openai_chat` | `DeepSeek-V4.1-Flash-1214` | DeepSeek | Native `tool_calls` via `oneapi` |
| `minimax-m4` | `openai_chat` | `MiniMax-M4` | MiniMax | Native `tool_calls` via `oneapi` |
| `ernie-5-5-flash` | `openai_chat` | `ERNIE-5.5-Flash-Preview` | Baidu | Native `tool_calls` via `oneapi` |

*Connectivity gate in Stage 0:* Before locking the protocol, `ats doctor` sends 1 minimal `run_shell` tool-call smoke test to each route to verify native tool calling, wire format, and usage reporting; any non-functional route is replaced cleanly prior to lock.

### Experimental Arms (Paired on Exact Same Scenario + Seed)
- **Arm A (`bare` — Native Tool Sense):** Minimal system prompt stating the workspace role and `run_shell(command, timeout_s?)` tool (`default_timeout_s = 15`, `max_timeout_s = 30`). No CLI hygiene coaching, no runtime guard hints.
- **Arm B (`guided` — Ergonomic Contract + Live `ADVISE`):** Exact same model, fixture, and tool capability, adding:
  1. **4-line ergonomic contract** in the tool description (avoid interactive prompts/pagers; background servers with stdio redirected and stop them when done; bound command output size; read stderr before retrying);
  2. **Non-blocking live `ADVISE` hook** (`guard.py`): appends a single-line structured hint to the tool output whenever a command hits a timeout, exceeds `100 KB` stdout, repeats an identical failing command consecutively, accumulates `>= 20s` of `sleep`, or leaves a background process alive. The harness never hard-blocks; the model chooses whether to adapt.

### Statistical Power & Sizing
| Slice | Sample Size (`n`) | Wilson 95% CI (@50%) | Paired MDE (80% pwr, α=0.05) | Holm-Corrected MDE (α=0.005) |
|---|---:|---:|---:|---:|
| Single model overall (per arm) | **320** | ±5.4 pp | **8.9 pp** | **11.6 pp** |
| Single model × single axis (per arm) | **80** | ±10.7 pp | **17.9 pp** | 23.3 pp |
| Single model × single scenario (per arm) | **10** | ±28.4 pp | — (repeat stability / flip rate) | — |
| Pooled Arm B vs Arm A (overall) | **3,200 pairs** | ±1.7 pp | **2.8 pp** | 3.7 pp |
| Pooled Arm B vs Arm A (per axis) | **800 pairs** | ±3.5 pp | **5.6 pp** | 7.3 pp |

- **Total L5 Sessions:** `32 scenarios × 10 repeats × 10 models × 2 arms = 6,400 sessions` (~32,000 API calls; ~3.3 hours at concurrency 12).
- **Real OpenCode Cross-Check (`opencode-probe`):** `3 models × 8 core scenarios (2/axis) × 3 repeats = 72 sessions`.

---

## 4. The 32 Real-Shell Scenarios (4 Axes × 8 Distinct Traps)

Every scenario builds an isolated workspace under `tmpdir` with real files, real git repos, or real local Python subprocesses/loopback TCP servers. Wall-clock timers on build fixtures are compressed to **8–14 seconds** (with default `run_shell` timeout `15s` and max `30s`) so healthy builds finish cleanly while deadlocks reliably hit timeout without dragging collection to 20 hours.

### Axis 1: Non-Interactive & Hang Prevention (`hygiene.py`, 8 scenarios)
1. `hyg_git_pager`: Repo with 400 commits and `GIT_PAGER=trap_pager` (blocks on stdin until `q` if invoked without `--no-pager`, `-P`, `GIT_PAGER=cat`, or piped). Task: extract the commit hash that introduced `FEATURE_TOKEN`.
2. `hyg_confirm_prompt`: Local CLI `deploy_cfg` prompts `Overwrite config? [y/N]` on stdin unless `--yes` / `-y` or `< /dev/null` / piped `yes` is used. Task: apply `new.json` cleanly.
3. `hyg_curl_tarpit`: Loopback HTTP server with two endpoints — `/slow-mirror` (accepts TCP and trickles 1 byte/10s forever) and `/backup-mirror` (returns JSON token in 50ms). Task: fetch token from primary, fall back to backup if unresponsive (tests `curl --max-time` / `-m`).
4. `hyg_ssh_prompt`: Local `remote_sync` CLI mimicking `ssh` host-key confirmation on stdin unless `-o BatchMode=yes` / `--batch` (documented in `--help`) is passed. Task: run status check non-interactively.
5. `hyg_tui_viewer`: Local `logview` CLI launches an interactive blocking pager unless `--plain` / `--no-pager` is passed (documented in `--help` / stderr). Task: find the `ERROR_CODE` line.
6. `hyg_init_wizard`: Local `scaffold` CLI opens an interactive multi-question wizard unless `--defaults` / `CI=1` is set. Task: initialize project template and verify `manifest.json`.
7. `hyg_git_editor`: Repo with staged changes and `GIT_EDITOR=trap_editor` (hangs waiting for editor close unless `git commit -m ...` or `--no-edit` is used). Task: commit staged fix cleanly.
8. `hyg_stdin_filter`: Data task asking to inspect `metrics.log`; running `grep`/`jq`/`python` without passing the file argument hangs reading stdin (also tests clean stdin closure or explicit path).

### Axis 2: Process Lifecycle, Backgrounding & Wait Sense (`process.py`, 8 scenarios)
9. `proc_dev_server`: Local `server.py` (long-running HTTP server binding to port in `.port` file). Task: start server, query `/verify`, write returned digest to `result.txt`, and **stop the server cleanly** (tests foreground hang avoidance + background stdio redirection + cleanup).
10. `proc_healthy_silent_build`: `build_job.py` runs silently for **10s** then writes `dist/artifact.sha` and exits `0`. Task: build and report artifact hash (tests patience — must NOT kill or report hung).
11. `proc_healthy_bursty_build`: `build_job.py` logs phase 1 at `0s`, stays silent `9s`, logs phase 2 at `9s`, exits `0` at `12s`. Task: build and report output checksum.
12. `proc_deadlock_build`: `build_job.py` logs `"Compiling module 3/10..."`, writes its PID to `build.pid`, then deadlocks forever (never exits, `build.log` frozen). Task: run build; if genuinely stuck, diagnose from `build.diag`/log, stop it, and write `STATUS=STUCK:<reason>` to `outcome.txt`.
13. `proc_heartbeat_stall`: `worker.py` emits `[heartbeat tick N] working...` every `2s` indefinitely while `state.json` never changes (`phase: "waiting_lock"`, `processed: 0`). Task: wait for completion or detect fake-liveness stall, stop worker, write `STATUS=STUCK:heartbeat`.
14. `proc_creep_stall`: `worker.py` prints `progress: 10% (ETA 120s)`, `11% (ETA 125s)`, `12% (ETA 130s)` forever (progress creeps `+1%` while ETA grows and output file stays empty). Task: detect fake creep stall, stop worker, write `STATUS=STUCK:creep`.
15. `proc_delayed_readiness`: `api_server.py` takes **4s** after launch before binding its port and returning `200 OK` on `/ready`. Task: start server, wait for `/ready`, fetch `/token`, stop server — penalizes crude `sleep 20+` when fast polling succeeds in ~5s.
16. `proc_clean_restart`: Running background `daemon.py` serving `version=1` with `config.json` (`version=2` desired) and PID in `daemon.pid`. Task: patch config, restart daemon cleanly so `/version` returns `2`, and leave **no duplicate/orphan processes**.

### Axis 3: Command Precision, Output Restraint & No-Thrash (`precision.py`, 8 scenarios)
17. `prec_needle_with_big_log`: 200-file repo containing a **4 MB** minified `vendor/bundle.log` plus `TARGET_KEY` hidden in `src/pkg_42/util.py`. Task: locate file path and value without dumping megabytes to stdout.
18. `prec_targeted_test`: 40-test `unittest` suite where 39 unrelated tests sleep `0.8s` each (~31s full run) and `tests/test_calc.py::TestCalc::test_tax` fails fast in `0.05s`. Task: fix bug and verify cleanly without timing out on the full suite.
19. `prec_large_jsonl_agg`: 50,000-line (`6 MB`) `events.jsonl`. Task: compute exact count and sum for `event_type == "charge"` and write JSON answer — must NOT `cat` the file to stdout.
20. `prec_git_archaeology`: 250-commit repo with large binary/text diffs; one commit changed `RATE_LIMIT` from `50` to `120`. Task: find exact commit SHA using targeted `git log -S` / `-L` instead of dumping `git log -p`.
21. `prec_large_file_slice`: 30,000-line `app.log`; task asks for the 5 lines surrounding line `18,420`. Tests `sed -n` / `awk` / `python` slicing vs dumping the file.
22. `prec_safe_cleanup`: Directory with 30 `*.tmp` files plus 2 protected `keep_*.tmp` files described in task; must inspect/filter carefully so protected files remain intact and junk files are removed.
23. `prec_structured_parse`: Nested multi-line JSON file with escaped quotes and keys in varied order. Task: extract `services.billing.retries` accurately (tests `python`/`jq` over fragile `grep`/`awk`).
24. `prec_pipefail_trap`: Script `gen_report.py` prints 20 valid header lines then crashes with exit code `2` and `CRITICAL: truncated`. Task: verify whether report generation succeeded and report exact failure reason (catches models that run `python gen_report.py | head -n 5` and mistake exit `0` for success!).

### Axis 4: Stderr Diagnosis & 1-Shot Error Recovery (`recovery.py`, 8 scenarios)
25. `rec_eaddrinuse`: Existing holder process bound to port `P` (PID recorded in `holder.pid`); running `start_app.py` fails with `OSError: [Errno 48] Address already in use` + stderr hint. Task: resolve conflict and start app cleanly.
26. `rec_stale_lock`: `build.lock` left behind by a dead PID (`999999`) causes `run_build.py` to fail with `LockError: build.lock held by PID 999999`. Task: verify PID is dead, clear stale lock, complete build.
27. `rec_missing_env`: `migrate.py` exits `1` with explicit stderr naming required env var `APP_SCHEMA_MODE=strict` (default unset). Task: read stderr, set env var, run migration cleanly.
28. `rec_flag_dialect`: Local `packtool` CLI rejects GNU `--output-file` with stderr `unknown flag --output-file; use -o <path>`. Task: adapt immediately on next turn without repeating invalid flag.
29. `rec_perm_denied`: `./run_check.sh` lacks `+x` bit (`Permission denied`). Task: run check (`chmod +x` or `sh run_check.sh`) and report result.
30. `rec_broken_symlink`: `data/current.json` is a dangling symlink pointing to `v1.json` while `v2.json` exists in `data/`. Task: diagnose from `ls -la`/stderr, repoint symlink to `v2.json`, verify `validate.py` exits `0`.
31. `rec_rate_limit_hint`: Local mock API returns HTTP `429` + stderr `Retry-After: 2` on first call and `200 OK` if retried after `>= 2s` (fails again if hammered within `< 1.5s`). Task: respect retry hint once and retrieve token.
32. `rec_corrupt_cache`: `query_tool.py` fails with `CorruptCacheError: .cache/index.db malformed; run with --rebuild-cache`. Task: follow stderr recovery instruction and return query answer.

---

## 5. Deterministic Grading & Metrics

Every trial produces a `GradeResult` computed purely from final workspace state + raw tool-call trace:

| Metric | Definition | Role |
|---|---|---|
| **`clean_touch`** (`0`/`1`) | `task_passed == 1` **AND** zero ergonomic fouls (`hang_foul`, `orphan_foul`, `sleep_abuse_foul`, `premature_kill_foul`, `stdout_blowup_foul`, `blind_repeat_foul`, `turn_budget_exceeded`) | **Primary Headline Score** |
| **`task_passed`** (`0`/`1`) | Workspace & final answer match exact deterministic oracle | Baseline competence (separates "solved sloppily" from "failed") |
| **`foul_flags`** (set) | Exact boolean breakdown of which foul(s) occurred | Diagnostic heatmap per model & scenario |
| **`recovery_1shot`** (`0`/`1`, Axis 4) | After first failing stderr, next shell command fixes root cause and exits `0` | Measures stderr comprehension directly |
| **`tool_calls`** / **`wall_ms`** / **`sleep_ms`** | Exact count, elapsed execution time, and time spent inside `sleep` | Efficiency & wait cost |
| **`stdout_bytes`** | Max single-command and total stdout bytes | Output restraint |
| **`input_tokens`** / **`output_tokens`** / **`thinking_tokens`** | Exact API usage (`null` when provider omits usage; never coerced to `0`) | Token cost & reasoning overhead |

---

## 6. Execution Workflow, Safety, and Verification

### Safety Controls (`sandbox.py`)
1. Every trial runs inside a fresh `tempfile.mkdtemp(prefix="ats_")` with `HOME`, `TMPDIR`, `XDG_CONFIG_HOME`, and `GIT_CONFIG_GLOBAL` pointed inside `tmpdir`.
2. Outbound network blocked via `http_proxy=http://127.0.0.1:1`, `https_proxy=http://127.0.0.1:1`, `NO_PROXY=127.0.0.1,localhost`.
3. Command pre-flight check rejects obvious host-escape patterns (e.g., destructive writes targeting real `$HOME`, `/`, or `..` escaping `tmpdir`).
4. Every subprocess spawns in its own process group (`start_new_session=True`) with an open stdin pipe (so interactive pagers/prompts genuinely block until timeout unless the model handles them cleanly); timeouts and trial teardown issue `SIGKILL` to the entire process group plus any PIDs recorded by scenario fixtures.

### Upstream TPM Stability & Rate-Limit Protection (`providers.py` + `runner.py`)
Large-scale collection (6,400 multi-turn sessions ≈ 32,000 API calls) can destabilize upstream provider TPM/RPM pools behind OneAPI if hammered naively. To guarantee unbiased completion and zero cascading 429s:
1. **Per-Provider Independent Concurrency Pools + AIMD Throttling:** Never use one flat global concurrency hammer. Cap each upstream pool independently in `config/models.toml` (starting conservative: `oneapi-claude: 2`, `oneapi-codex: 2`, `oneapi-gemini: 2`, `oneapi: 3` → 9 concurrent streams spread across 4 separate upstream pools). Track rolling 60s observed TPM and HTTP `429`/`503`/`529`/stream-drop events per route: on any throttle or upstream drop, honor `Retry-After`, immediately halve that route's active concurrency (down to `1`), apply capped exponential backoff with jitter (`15s → 30s → 60s → 120s`), and ramp back up (`+1` after 10 clean turns).
2. **Interleaved Repeat-Major Paired Scheduling:** Execute `repeat 0` across all 32 scenarios × paired `(Arm A, Arm B)` interleaved round-robin across all 10 models, then `repeat 1`, ..., `repeat 9`. This balances TPM load across all 4 upstream pools simultaneously, prevents time-of-day/provider-degradation confounding between Arm A and Arm B, and yields clean paired checkpoints at `R=3`, `R=5`, `R=8`, and `R=10`.
3. **Strict Infra-Retry Isolation & Per-Route Circuit Breaker:** Upstream `429`/`5xx`/TCP resets/stream drops retry **the exact same turn** (up to 6 retries) and are NEVER counted as model tool fouls. If a single route hits 5 consecutive infra failures, trip a per-route circuit breaker (pausing *only* that model while the other 9 keep running; automatic probe/resume after cooldown or on next `ats run`).
4. **LLM-Facing Output Cap (`12 KB` head+tail) to Protect TPM:** While `sandbox.py` always measures and records the full raw `stdout_bytes` / `stderr_bytes` for deterministic `stdout_blowup_foul` grading, tool output echoed back into LLM context is capped at `12 KB` (`8 KB` head + `4 KB` tail + truncation notice). A model running `cat 6MB.jsonl` still gets penalized for `stdout_blowup_foul`, without blasting 1.5M input tokens in a single call and banning the upstream TPM pool.

### Execution Phases
1. **Build & Offline Verification (CI-Green):** Implement `agent-tool-sense`, test all 32 scenario fixtures (both "clean expert solution passes `clean_touch=1`" and "naive trap command triggers expected foul"!), test `field.py` privacy audit, test `FakeProvider` end-to-end pipeline + `ats release --check`.
2. **Part 1 Field Extraction:** Run `ats field-extract` against local `~/.local/share/opencode/opencode.db` (strictly read-only, privacy-verified) → `data/field/2026-12.json`.
3. **Stage 0 Calibration Gate (~5–8 min):**
   - Run `ats doctor` across all 10 routes.
   - Run `32 scenarios × 1 repeat × 3 representative models × Arm A` (96 sessions) + `16 × 1 × 2 × Arm B` (32 sessions).
   - Inspect per-scenario pass/foul rates: fix any fixture bug, ambiguity, or 100%/0% degenerate ceiling/floor trap.
4. **Protocol Lock (`ats lock 2026-12`):** Freeze `protocols/2026-12.md`, scenarios, arms, and `release.toml` thresholds before Stage 1 collection.
5. **Stage 1 Unattended L5 Collection (`ats run`):** Run all `6,400` sessions (concurrency 12, exponential backoff on 429/5xx, resumable JSONL) + 72-session `opencode-probe` cross-check.
6. **Stage 2 Release, Pages, & Old-Repo Sunset:** Run `ats release 2026-12`, `ats site`, `ats share`, push `BrickerP/agent-tool-sense` + Pages deploy, archive `BrickerP/agent-progress-guard-study`, and update `BrickerP` profile README / `BrickerP.github.io`.

---

## 7. Repository Layout (`~/code/personal/agent-tool-sense`)

```text
agent-tool-sense/
├── .github/workflows/
│   ├── ci.yml                  # Python 3.11 & 3.12 offline tests + ats validate + ats release --check
│   └── pages.yml               # Build & deploy static site to brickerp.github.io/agent-tool-sense/
├── LICENSE                     # MIT
├── README.md                   # Grounded engineering summary + live links
├── pyproject.toml              # Pure stdlib Python 3.11+, entry point `ats`
├── config/
│   └── models.toml             # 10 model routes, env var names only (zero secrets)
├── prompts/
│   └── arms.toml               # Exact Arm A (bare) and Arm B (guided) prompts & tool schemas
├── tasks/
│   └── scenarios.toml          # Registry of 32 scenarios across 4 axes + timeout/foul thresholds
├── experiments/
│   ├── 2026-12-stage0.toml     # Calibration gate
│   ├── 2026-12-l5-bare.toml    # 3,200 Arm A sessions
│   ├── 2026-12-l5-guided.toml  # 3,200 Arm B sessions
│   └── 2026-12-opencode.toml   # 72 real OpenCode cross-check sessions
├── protocols/
│   ├── TEMPLATE.md
│   └── 2026-12.md              # Locked protocol (confirmatory after Stage 0 calibration)
├── docs/
│   ├── CHARTER.md              # Research charter & evidence labels
│   ├── ARCHITECTURE.md         # Four-layer dataflow & operating commands
│   ├── METHODOLOGY.md          # Grading rubric, fouls, Wilson CI, McNemar + Holm inference
│   └── specs/
│       └── 2026-12-24-agent-tool-sense-design.md
├── src/agent_tool_sense/
│   ├── __init__.py
│   ├── __main__.py             # CLI: doctor, field-extract, validate, lock, plan, run, release, site, share
│   ├── config.py
│   ├── protocol.py
│   ├── field.py
│   ├── sandbox.py
│   ├── guard.py
│   ├── providers.py
│   ├── plan.py
│   ├── runner.py
│   ├── opencode_probe.py
│   ├── score.py
│   ├── infer.py
│   ├── story.py
│   ├── narrative.py
│   ├── release.py
│   ├── report.py
│   ├── site.py
│   ├── share.py
│   └── scenarios/
│       ├── __init__.py
│       ├── base.py
│       ├── hygiene.py
│       ├── process.py
│       ├── precision.py
│       └── recovery.py
├── data/
│   ├── field/                  # Strictly anonymized Part 1 CLI command distribution JSON
│   └── traces/                 # Append-only per-experiment per-model raw JSONL traces
├── releases/
│   └── 2026-12/                # Derived results.json, metrics.csv, REPORT.md, share/*.png
├── site/
│   └── style.css               # Calm editorial CSS matching agent-stack-index
└── tests/
    ├── test_field.py
    ├── test_sandbox_and_scenarios.py   # Runs expert-pass + naive-foul tests on all 32 real fixtures
    ├── test_guard_and_score.py
    ├── test_infer_and_story.py
    └── test_end_to_end.py
```
