# Architecture

Four pure-function layers plus a read-only local telemetry extractor, zero runtime dependencies (Python 3.11+ stdlib only):

```text
config/models.toml      ─┐
tasks/scenarios.toml     ├─► plan ─► run (AIMD TPM-safe) ─► data/traces/<exp>/*.jsonl ─┐
prompts/arms.toml        │                                                             ├─► score/infer ─► releases/<id>/ ─► site/
experiments/*.toml      ─┘                                                             │
~/.local/share/opencode/opencode.db (ro) ─► field-extract ─► data/field/<id>.json ────┘
```

## Key Design Decisions
- **Content-addressed resumable trials:** `trial_id = sha256(experiment, scenario_id, arm, model_id, repeat, seed, prompt_hash)`.
- **Interleaved repeat-major paired scheduling:** `repeat 0` pairs `(bare, guided)` across all 32 scenarios and 10 models before advancing to `repeat 1`, distributing TPM evenly across upstream provider pools and preventing time-of-day confounding between arms.
- **Per-provider AIMD throttle + circuit breaker:** Each upstream pool (`oneapi_claude`, `oneapi_codex`, `oneapi_chat_a`, `oneapi_chat_b`) has its own conservative concurrency cap (`2–3`), halves concurrency on `429`/`503`/`529`/stream drops, respects `Retry-After`, and trips a per-route circuit breaker without stalling healthy routes.
- **12 KB LLM output cap with exact raw accounting:** `sandbox.py` records exact `raw_stdout_bytes` for `stdout_blowup_foul` grading while capping echoed context to `12 KB` (`8 KB` head + `4 KB` tail) so one bad `cat` never blows upstream TPM quotas.
