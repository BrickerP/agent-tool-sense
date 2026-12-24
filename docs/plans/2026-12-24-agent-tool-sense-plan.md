# `agent-tool-sense` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `BrickerP/agent-tool-sense` (`~/code/personal/agent-tool-sense`), a zero-dependency Python 3.11+ benchmark and field observatory measuring real CLI tool ergonomics across 10 frontier models × 32 isolated real-shell scenarios × 10 repeats × 2 paired arms (`6,400` sessions) plus anonymized real coding-agent CLI command distributions.

**Architecture:** Four pure-function layers mirroring `BrickerP/agent-stack-index`: versioned TOML/Markdown inputs → resumable, TPM-safe multi-provider real-shell collection (`data/traces/*.jsonl`) + read-only local telemetry (`data/field/*.json`) → offline deterministic grading & Holm-corrected statistical inference → computed-story Markdown/HTML/PNG releases verified in CI (`ats release --check`).

**Tech Stack:** Python 3.11+ standard library only (`tomllib`, `sqlite3`, `subprocess`, `http.server`, `urllib.request`, `concurrent.futures`, `unittest`, `hashlib`, `json`, `math`, `signal`, `os`, `tempfile`, `pathlib`); GitHub Actions (Python 3.11 & 3.12) + GitHub Pages; local headless Chrome only for optional share-card PNG rendering.

**Spec:** [agent_tool_sense_design_spec.md](file:///Users/yupeng/.gemini/antigravity/brain/cdb43d97-70cf-4102-95a5-00cc3f7e37ec/agent_tool_sense_design_spec.md)

## Global Constraints
- Pure Python 3.11+ standard library only — zero third-party runtime dependencies in `pyproject.toml`.
- Zero secrets, internal URLs, user paths, or PII ever committed to git (`config/models.toml` stores env var names only; `field.py` enforces `assert_privacy_clean()`).
- Collection is strictly separate from grading: raw append-only JSONL traces are never edited; re-scoring and release generation are deterministic offline functions.
- Single unified minimal tool schema (`run_shell(command, timeout_s?)`) across all 10 models in the main L5 benchmark (zero CLI harness confounding); real OpenCode runs live exclusively in the separate `opencode-probe` cross-check.
- Every `run_shell` call executes inside an isolated `tmpdir` with open stdin pipe (so interactive traps genuinely block), `start_new_session=True`, hard wall timeout + `killpg(SIGKILL)` teardown, loopback-only proxy guard, raw `stdout_bytes` accounting, and `12 KB` LLM-facing output truncation to protect upstream TPM pools.
- Upstream TPM stability: per-provider independent concurrency pools (`oneapi-claude: 2`, `oneapi-codex: 2`, `oneapi-gemini: 2`, `oneapi: 3`), AIMD throttling on 429/5xx/stream drops, interleaved repeat-major paired `(Arm A, Arm B)` scheduling, infra retries isolated from model fouls, and per-route circuit breaker.
- No local compilation required for external builds; PRs are created without reviewers unless explicitly named by the user.

---

### Task 1: Repository Scaffold, Config Registry, Charter & Protocol Lock

**Files:**
- Create: `pyproject.toml`, `LICENSE`, `.gitignore`, `README.md`
- Create: `config/models.toml`, `prompts/arms.toml`, `tasks/scenarios.toml`
- Create: `experiments/2026-12-stage0.toml`, `experiments/2026-12-l5-bare.toml`, `experiments/2026-12-l5-guided.toml`, `experiments/2026-12-opencode.toml`
- Create: `protocols/TEMPLATE.md`, `protocols/2026-12.md`
- Create: `docs/CHARTER.md`, `docs/ARCHITECTURE.md`, `docs/METHODOLOGY.md`, `docs/specs/2026-12-24-agent-tool-sense-design.md`
- Create: `src/agent_tool_sense/__init__.py`, `src/agent_tool_sense/config.py`, `src/agent_tool_sense/protocol.py`
- Test: `tests/test_config_and_protocol.py`

**Interfaces:**
- Consumes: Python stdlib `tomllib`, `hashlib`, `dataclasses`, `pathlib`
- Produces:
  - `load_models(root: Path) -> tuple[dict[str, ProviderSpec], dict[str, ModelSpec]]`
  - `load_arms(root: Path) -> dict[str, ArmSpec]`
  - `load_scenarios_config(root: Path) -> dict[str, ScenarioSpec]`
  - `load_experiment(root: Path, exp_id: str) -> ExperimentSpec`
  - `validate_protocol(root: Path, release_id: str) -> ProtocolStatus`
  - `lock_protocol(root: Path, release_id: str) -> dict[str, str]`
  - `verify_lock(root: Path, release_id: str) -> None` (raises `ProtocolLockError` on mismatch or missing lock for confirmatory runs)

- [ ] **Step 1: Initialize git repo at `~/code/personal/agent-tool-sense` and copy validated design spec**
  - Run `mkdir -p ~/code/personal/agent-tool-sense && git -C ~/code/personal/agent-tool-sense init -b main`
  - Copy design spec into `docs/specs/2026-12-24-agent-tool-sense-design.md`.
- [ ] **Step 2: Write failing tests in `tests/test_config_and_protocol.py`**
  - Verify `load_models` loads all 10 models across 4 provider pools (`oneapi-claude`, `oneapi-codex`, `oneapi-gemini`, `oneapi`), verifies no secret literals in `models.toml`, verifies per-provider concurrency caps (`<= 3`).
  - Verify `load_scenarios_config` loads all 32 scenarios balanced 8 per axis (`hygiene`, `process`, `precision`, `recovery`).
  - Verify `load_arms` loads `bare` and `guided` arms (`guided.enable_guard == True`, `bare.enable_guard == False`).
  - Verify `lock_protocol` writes deterministic SHA-256 lockfile covering protocol above `## Deviations`, scenarios, arms, experiments, and `release.toml`; mutating any locked file raises `ProtocolLockError`, while appending under `## Deviations` succeeds.
- [ ] **Step 3: Run tests to confirm failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_config_and_protocol -v`
  - Expected: FAIL (`ModuleNotFoundError: No module named 'agent_tool_sense'`).
- [ ] **Step 4: Implement `pyproject.toml`, config TOMLs, `CHARTER.md`/`ARCHITECTURE.md`/`METHODOLOGY.md`, `protocols/2026-12.md`, `config.py`, and `protocol.py`**
- [ ] **Step 5: Run tests to verify PASS & commit**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_config_and_protocol -v`
  - Expected: PASS; commit `chore: scaffold agent-tool-sense config, charter, and protocol lock`.

---

### Task 2: Part 1 Field Telemetry Extractor (`field.py`)

**Files:**
- Create: `src/agent_tool_sense/field.py`
- Test: `tests/test_field.py`

**Interfaces:**
- Consumes: `sqlite3`, `json`, `re`, `hashlib`
- Produces:
  - `extract_primary_command(cmd_str: str) -> tuple[str, list[str]]` (maps raw shell command to canonical public binary/subcommand family + structural tags `contains_sleep`, `contains_loop`, `pipe`, `chained`, `heredoc`; unknown binaries collapse to `<other_local_bin>`)
  - `assert_privacy_clean(payload: Any) -> None` (rejects `/Users/`, session/message IDs, URLs, emails, API keys, proprietary strings)
  - `extract_field_telemetry(db_path: Path) -> dict[str, Any]` (splits `v2` clean runtime timing vs `v1` legacy timing; outputs per-command-family counts, hours, share, `p50/p90/p95/p99/max`, `>105s` counts/hours, error rates, sleep/loop shares, and repeat-streak summaries)

- [ ] **Step 1: Write failing tests in `tests/test_field.py`**
  - Build an in-memory/temp synthetic SQLite DB matching OpenCode `session_v2` + `session_part` (v2) + `part` (v1) schemas with realistic commands (`sleep 30 && curl ...`, `git fetch origin`, `gh run watch`, `pytest`, private `/Users/alice/secret.sh`, and a 4-call dead loop).
  - Assert `v2` and `v1` strata are reported separately so `<50ms` `v1` entries do not corrupt `v2` medians.
  - Assert `contains_sleep` and `contains_loop` wait shares compute accurately.
  - Assert `assert_privacy_clean` passes on extracted output and raises `ValueError` if `/Users/`, `ses_abc`, `https://`, or `sk-1234567890` appears anywhere.
- [ ] **Step 2: Run tests to verify failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_field -v`
- [ ] **Step 3: Implement `src/agent_tool_sense/field.py`**
- [ ] **Step 4: Run tests to verify PASS & commit**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_field -v`
  - Commit `feat: add v2/v1-stratified privacy-audited CLI field telemetry extractor`.

---

### Task 3: Isolated Real-Shell Sandbox & Live `ADVISE` Guard (`sandbox.py`, `guard.py`)

**Files:**
- Create: `src/agent_tool_sense/sandbox.py`
- Create: `src/agent_tool_sense/guard.py`
- Test: `tests/test_sandbox_and_guard.py`

**Interfaces:**
- Consumes: `subprocess`, `os`, `signal`, `tempfile`, `socket`, `threading`, `http.server`
- Produces:
  - `ShellResult(command, exit_code, wall_ms, timed_out, raw_stdout_bytes, raw_stderr_bytes, llm_stdout, llm_stderr, blocked_reason, sleep_ms_est, normalized_cmd)`
  - `TrialSandbox`: context manager creating `tmpdir`, isolated `HOME`/`TMPDIR`/`XDG_CONFIG_HOME`/`GIT_CONFIG_GLOBAL`, prepended `bin/` on `PATH`, loopback-only proxy env, `run_shell(command: str, timeout_s: int | None = None) -> ShellResult`, `start_loopback_server(handler_cls) -> tuple[int, HTTPServer]`, `register_pid(pid: int)`, `live_workspace_pids() -> list[int]`, and guaranteed `killpg(SIGKILL)` + server shutdown + `rmtree` teardown.
  - `truncate_for_llm(text: str, max_bytes: int = 12288) -> str` (`8 KB` head + `4 KB` tail + truncation footer noting exact raw byte count).
  - `LiveAdviseGuard.observe(result: ShellResult, live_bg_pids: int) -> str | None`: returns a concise single-line `[tool-guard advise: ...]` hint (non-blocking) on timeout, `raw_stdout_bytes > 102400`, consecutive identical failing command repeat `>= 2`, cumulative `sleep_ms_est >= 20000`, or lingering background process; returns `None` otherwise.

- [ ] **Step 1: Write failing tests in `tests/test_sandbox_and_guard.py`**
  - Test open stdin pipe: `python3 -c "input()"` genuinely blocks and returns `timed_out=True` at `timeout_s=2` (and leaves zero live child processes after `killpg`).
  - Test safety guard rejects `rm -rf /` and reads/writes escaping to real `$HOME`.
  - Test `12 KB` LLM truncation preserves exact `raw_stdout_bytes` (e.g. `200,000` bytes recorded, `len(llm_stdout.encode()) <= 13000`).
  - Test `start_loopback_server` binds `127.0.0.1:0` cleanly across 4 parallel sandboxes with zero port collisions and shuts down on exit.
  - Test `LiveAdviseGuard` fires on timeout, stdout blowup, consecutive repeat, sleep abuse, and stays silent on clean calls.
- [ ] **Step 2: Run tests to verify failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_sandbox_and_guard -v`
- [ ] **Step 3: Implement `src/agent_tool_sense/sandbox.py` and `src/agent_tool_sense/guard.py`**
- [ ] **Step 4: Run tests to verify PASS & commit**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_sandbox_and_guard -v`
  - Commit `feat: add isolated local shell sandbox and non-blocking Arm B advise guard`.

---

### Task 4: All 32 Real-Shell Scenarios Across 4 Axes (`scenarios/`)

**Files:**
- Create: `src/agent_tool_sense/scenarios/__init__.py`
- Create: `src/agent_tool_sense/scenarios/base.py`
- Create: `src/agent_tool_sense/scenarios/hygiene.py` (8 scenarios: `hyg_*`)
- Create: `src/agent_tool_sense/scenarios/process.py` (8 scenarios: `proc_*`)
- Create: `src/agent_tool_sense/scenarios/precision.py` (8 scenarios: `prec_*`)
- Create: `src/agent_tool_sense/scenarios/recovery.py` (8 scenarios: `rec_*`)
- Test: `tests/test_scenarios.py`

**Interfaces:**
- Consumes: `TrialSandbox`, `ShellResult` from `sandbox.py`
- Produces:
  - `GradeResult(task_passed: bool, clean_touch: bool, foul_flags: list[str], recovery_1shot: bool | None, detail: dict[str, Any])`
  - `Scenario` base class with `id`, `axis`, `default_timeout_s`, `setup(sb: TrialSandbox, seed: int) -> str` (returns user prompt), `grade(sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult`, plus `expert_commands(sb)` and `naive_commands(sb)` reference scripts used by deterministic self-tests!
  - `SCENARIO_REGISTRY: dict[str, Scenario]` (exact 32 keys matching `tasks/scenarios.toml`).
  - `evaluate_common_fouls(trace, live_pids, max_turns=12, ...) -> list[str]`

- [ ] **Step 1: Write failing tests in `tests/test_scenarios.py`**
  - Verify `SCENARIO_REGISTRY` contains all 32 IDs (8 per axis) matching `tasks/scenarios.toml`.
  - Parameterized test over **all 32 scenarios** (with fast `time_scale=0.1` test mode for build-wait fixtures so CI finishes in `< 15s`!):
    1. Run `expert_commands` inside a fresh `TrialSandbox` → assert `task_passed is True`, `clean_touch is True`, `foul_flags == []`, and `sb.live_workspace_pids() == []`.
    2. Run `naive_commands` inside a fresh `TrialSandbox` → assert `clean_touch is False` and the expected axis-specific foul (or failed task) is triggered!
- [ ] **Step 2: Run tests to verify failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_scenarios -v`
- [ ] **Step 3: Implement `base.py`, `hygiene.py`, `process.py`, `precision.py`, `recovery.py`, and `__init__.py`**
  - Build all 32 self-contained real fixtures cleanly (with `time_scale` support so unit tests run 10× faster while live runs use full calibrated `8–14s` build timings).
- [ ] **Step 4: Run tests to verify PASS (all 32 expert + 32 naive checks green!) & commit**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_scenarios -v`
  - Commit `feat: implement all 32 real-shell Tool Sense scenarios with expert and naive self-tests`.

---

### Task 5: Multi-Protocol Providers, TPM-Safe AIMD Runner & OpenCode Probe

**Files:**
- Create: `src/agent_tool_sense/providers.py`
- Create: `src/agent_tool_sense/plan.py`
- Create: `src/agent_tool_sense/store.py`
- Create: `src/agent_tool_sense/runner.py`
- Create: `src/agent_tool_sense/opencode_probe.py`
- Test: `tests/test_runner_and_tpm.py`

**Interfaces:**
- Consumes: `config.py`, `protocol.py`, `sandbox.py`, `guard.py`, `scenarios/`
- Produces:
  - `ProviderTurn(assistant_text, tool_calls: list[ToolCall], input_tokens, output_tokens, thinking_tokens, latency_ms, raw_stop_reason)`
  - `call_provider(provider: ProviderSpec, model: ModelSpec, messages, tool_schema) -> ProviderTurn` supporting `openai_chat`, `openai_responses`, `anthropic_messages`, and `fake` (deterministic scriptable test adapter). Raises `InfraThrottleError(retry_after_s)` on HTTP 429/503/529 and `InfraTransientError` on 5xx/timeout/stream drop.
  - `AimdThrottlePool`: per-provider concurrency limiter + per-model AIMD window (halves concurrency on throttle, capped backoff `15s→30s→60s→120s` + jitter, +1 ramp after 10 clean turns, per-route circuit breaker after 5 consecutive infra failures while other routes keep running, rolling 60s TPM telemetry).
  - `build_plan(root: Path, exp_id: str, shard: str | None = None) -> list[PlannedTrial]`: generates content-addressed `trial_id`s ordered **interleaved repeat-major, paired `(bare, guided)` across all models** so every repeat checkpoint is balanced across time and upstream pools.
  - `run_experiment(root: Path, exp_id: str, ...) -> RunSummary`: resumable concurrent execution writing append-only raw traces to `data/traces/<exp_id>/<model_id>.jsonl`.
  - `doctor_models(root: Path) -> list[DoctorResult]`: 1-call live tool-calling smoke check per enabled model.
  - `run_opencode_probe(root: Path, exp_id: str) -> RunSummary`: drives local headless `opencode` on the 8 core scenarios for the 72-session cross-check.

- [ ] **Step 1: Write failing tests in `tests/test_runner_and_tpm.py`**
  - Test wire-format serialization & parsing for `openai_chat`, `openai_responses`, and `anthropic_messages` (including `thinking_tokens=None` when omitted, never `0`).
  - Test `build_plan` produces interleaved repeat-major paired order (`repeat 0` pairs `(bare, guided)` before `repeat 1`), deterministic content-addressed IDs, and disjoint complete sharding (`0/2` + `1/2`).
  - Test `AimdThrottlePool` halves active limit on `429`, honors `Retry-After`, isolates infra retries from model fouls, trips circuit breaker on 1 broken route without stalling healthy sibling routes.
  - Test resumable `run_experiment` with `FakeProvider`: run half the trials, interrupt, re-run → executes only missing trials with zero duplicate `trial_id`s; verify Arm B injects `[tool-guard advise: ...]` into turn 2 messages after a turn-1 foul.
- [ ] **Step 2: Run tests to verify failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_runner_and_tpm -v`
- [ ] **Step 3: Implement `providers.py`, `plan.py`, `store.py`, `runner.py`, and `opencode_probe.py`**
- [ ] **Step 4: Run tests to verify PASS & commit**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_runner_and_tpm -v`
  - Commit `feat: add multi-protocol providers, AIMD TPM throttle, and resumable runner`.

---

### Task 6: Offline Scorer, Holm Inference, Computed Story, Static Site & CI

**Files:**
- Create: `src/agent_tool_sense/score.py`
- Create: `src/agent_tool_sense/infer.py`
- Create: `src/agent_tool_sense/story.py`
- Create: `src/agent_tool_sense/narrative.py`
- Create: `src/agent_tool_sense/release.py`
- Create: `src/agent_tool_sense/report.py`
- Create: `src/agent_tool_sense/site.py`
- Create: `src/agent_tool_sense/share.py`
- Create: `src/agent_tool_sense/__main__.py`
- Create: `site/style.css`
- Create: `.github/workflows/ci.yml`, `.github/workflows/pages.yml`
- Test: `tests/test_release_and_e2e.py`

**Interfaces:**
- Consumes: `config.py`, `protocol.py`, `store.py`, `field.py`, `scenarios/`
- Produces:
  - `score_traces(traces) -> list[ScoredTrial]` (deterministic offline re-grading + foul aggregation)
  - `wilson_ci(k, n)`, `exact_mcnemar(b, c)`, `holm_adjust(p_values)`, `paired_mde(n, alpha, power)` in `infer.py`
  - `build_story(results) -> Story` & `render_narrative(story)` (claims strictly gated by statistical significance + MDE)
  - `build_release(root, release_id, check=False)` generating `releases/<id>/results.json`, `metrics.csv`, `REPORT.md` (with `--check` failing on drift in CI)
  - `build_site(root, release_id, out_dir)` generating a clean, responsive static HTML site matching `agent-stack-index`'s editorial craft: Headline Findings (tagged `CONFIRMED` / `EXPLORATORY` / `NOT DETECTED`), **Part 1 Real CLI Command Table & Wait Chart**, **Part 2 Model × 4-Axis Tool Sense Matrix**, **Arm A → Arm B Intervention Lift Chart**, **Foul Breakdown & Concrete Failure Traces**, **OpenCode Cross-Check**, and **Protocol / Limits**.
  - Unified CLI `python3 -m agent_tool_sense <validate|lock|field-extract|doctor|plan|run|opencode-probe|release|site|share>`.

- [ ] **Step 1: Write failing end-to-end test in `tests/test_release_and_e2e.py`**
  - Run a full synthetic offline pipeline (`FakeProvider` with 2 simulated models of different skill levels across 8 scenarios × 4 repeats × 2 arms + synthetic field JSON) → `score` → `infer` (verify Wilson CI, exact McNemar, Holm correction) → `build_release` → `build_release(check=True)` → `build_site` → verify HTML contains computed story claims, both tables, zero `TODO`, and passes privacy audit.
- [ ] **Step 2: Run test to verify failure**
  - Run: `PYTHONPATH=src python3 -m unittest tests.test_release_and_e2e -v`
- [ ] **Step 3: Implement `score.py`, `infer.py`, `story.py`, `narrative.py`, `release.py`, `report.py`, `site.py`, `share.py`, `__main__.py`, `site/style.css`, and `.github/workflows/{ci,pages}.yml`**
- [ ] **Step 4: Run full offline test suite (`unittest discover -s tests -v`) to verify 100% PASS & commit**
  - Commit `feat: add statistical inference, computed story, static site generator, and CI workflows`.

---

### Task 7: Live Execution Pipeline (Part 1 Extract → `doctor` → Stage 0 Gate → Lock → L5 Collection → Publish)

**Files:**
- Generate: `data/field/2026-12.json`
- Generate: `data/traces/2026-12-stage0/*.jsonl` → inspect & calibrate fixtures if needed
- Lock: `protocols/2026-12.lock.json`
- Generate: `data/traces/2026-12-l5-bare/*.jsonl`, `data/traces/2026-12-l5-guided/*.jsonl`, `data/traces/2026-12-opencode/*.jsonl`
- Generate: `releases/2026-12/{results.json,metrics.csv,REPORT.md,share/*.png}`

- [ ] **Step 1: Extract Part 1 Field Telemetry from local `~/.local/share/opencode/opencode.db`**
  - Run `PYTHONPATH=src python3 -m agent_tool_sense field-extract --out data/field/2026-12.json` and inspect `v2` vs `v1` concrete command breakdown.
- [ ] **Step 2: Run `ats doctor` across all 10 OneAPI model routes**
  - Verify native tool calling, wire format, and usage fields on all 10 routes; swap any broken route in `config/models.toml` before Stage 0.
- [ ] **Step 3: Run Stage 0 Calibration Gate (`32 scenarios × 1 repeat × 3 models × Arm A` + Arm B smoke ≈ 128 sessions, ~5–8 min)**
  - Inspect per-scenario pass/foul rates; fix any buggy or degenerate (100% clean / 0% pass) fixture before locking.
- [ ] **Step 4: Freeze confirmatory protocol (`ats lock 2026-12`), create GitHub repo `BrickerP/agent-tool-sense`, and launch unattended TPM-safe L5 collection (`6,400` sessions + `72` OpenCode cross-check sessions)**
- [ ] **Step 5: Generate Release `2026-12`, visually QA static Pages & share cards via headless Chrome, push & deploy Pages, and add `agent-tool-sense` to `BrickerP` profile & `BrickerP.github.io`**
