# Research Charter

`agent-tool-sense` is the second series in our **agent experience (AX) engineering** program, paired with [`agent-stack-index`](https://github.com/BrickerP/agent-stack-index):
- **`agent-stack-index`** measures **Tool Taste**: which libraries and services coding agents pick.
- **`agent-tool-sense`** measures **Tool Sense**: how cleanly coding agents operate real CLI tools, where they hang or thrash, and whether live harness interventions actually help.

## Rules
1. **Real tools, real processes, deterministic grading.** Every scenario executes real commands inside an isolated sandbox and grades workspace/process outcomes deterministically with zero LLM-as-a-judge.
2. **Collection is separate from interpretation.** Raw traces are append-only JSONL and never edited; re-scoring and release generation are deterministic offline functions checked by CI.
3. **Control what you can, disclose what you cannot.** One unified minimal `run_shell` tool schema across all models; infra retries are isolated from model fouls; missing token usage stays `null`, never `0`.
4. **Lock confirmatory protocols before collection.** `ats lock <release>` freezes protocol text (above `## Deviations`), scenario specs, arm prompts, and analysis thresholds. Post-lock changes go under `## Deviations`.
5. **Claims follow statistical tests.** Wording is generated from `infer.py` (Wilson CIs, exact paired McNemar, Holm correction, MDE). Shifts below statistical resolution are reported as `NOT DETECTED`, never as "no effect" or overclaimed.
6. **Zero PII in field data.** Local telemetry aggregates emit only public CLI command families and numeric quantiles, gated by `assert_privacy_clean()`.
