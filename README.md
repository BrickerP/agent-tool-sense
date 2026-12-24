# Agent Tool Sense

**How well do AI coding models operate real CLI tools—and what actually fixes bad instincts?**

Companion to [`BrickerP/agent-stack-index`](https://github.com/BrickerP/agent-stack-index) (*Tool Taste* × *Tool Sense*).

- **Part 1 — Field Reality:** Strictly anonymized, `v2/v1`-stratified distribution of concrete CLI commands across ~110k real coding-agent shell calls (`sleep`, `for/while` loops, `chrome-use`, `python`, `gh`, `git`, `grep`, `cat`, `curl`, `ssh`, `mvn`, `aws`, `docker`).
- **Part 2 — Controlled Real-Shell Benchmark (L5):** 10 frontier models × 32 isolated real-shell scenarios (4 axes × 8 traps) × 10 repeats × 2 paired arms (`bare` vs. `guided` ergonomic contract + live non-blocking `ADVISE` guard) = **6,400 sandboxed sessions**, graded 100% deterministically with zero LLM-as-a-judge.
- **Part 3 — Real OpenCode Cross-Check (`opencode-probe`):** 3 models × 8 core scenarios × 3 repeats driven directly through headless OpenCode to separate native model touch from harness-assisted touch.

## Architecture & Commands

Pure Python 3.11+ standard library only (zero runtime dependencies). See [`docs/CHARTER.md`](docs/CHARTER.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md).

```sh
export PYTHONPATH=src
python3 -m agent_tool_sense validate
python3 -m agent_tool_sense field-extract --out data/field/2026-12.json
python3 -m agent_tool_sense doctor
python3 -m agent_tool_sense plan 2026-12-stage0
python3 -m agent_tool_sense run 2026-12-stage0
python3 -m agent_tool_sense lock 2026-12
python3 -m agent_tool_sense run 2026-12-l5-bare
python3 -m agent_tool_sense run 2026-12-l5-guided
python3 -m agent_tool_sense release 2026-12
python3 -m agent_tool_sense site --release 2026-12 --out _site
```

## Offline Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

MIT License.
