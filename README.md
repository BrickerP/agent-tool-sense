# Agent Tool Sense

**How well do AI coding models operate real CLI tools—and what actually fixes bad instincts?**

Live report: **[brickerp.github.io/agent-tool-sense](https://brickerp.github.io/agent-tool-sense/)** · Companion to [`BrickerP/agent-stack-index`](https://github.com/BrickerP/agent-stack-index) (*Tool Taste* × *Tool Sense*).

## December 2026 Release (`2026-12`, Confirmatory)

Locked protocol: [`protocols/2026-12.md`](protocols/2026-12.md) (`lock_sha256: b051fd075a020dcd…`) · Full report: [`releases/2026-12/REPORT.md`](releases/2026-12/REPORT.md) · Machine-readable metrics: [`releases/2026-12/metrics.csv`](releases/2026-12/metrics.csv)

- **Part 1 — Field Reality (`data/field/2026-12.json`):** Strictly anonymized, `v2/v1`-stratified distribution of **107,241** real local OpenCode shell calls (112.14 h; clean `v2` timing: 20,246 shell calls, 22.59 h). Commands containing `sleep` account for **35.4%** of real `v2` shell waiting time (8.00 h), and calls `>105s` account for **29.3%**.
- **Part 2 — Controlled Real-Shell Benchmark (`6,400 / 6,400` completed, `0` infra aborted):** **10 frontier models across 8 labs × 32 isolated opaque CLI traps (4 axes × 8 traps) × 10 repeats × 2 time-paired arms (`bare` vs. `guided` 4-line contract + live non-blocking `ADVISE` guard)**, graded 100% deterministically with zero LLM-as-a-judge.
  - **27.8 pp native spread across models (`bare`):** `Kimi K3.1 Pro` (**84.1%**) and `GPT-6.3 Astra` (**83.1%**, **98.8%** on `process`) lead vs. `Grok 4.7` (**56.2%** clean despite **97.5%** raw task pass — a **41.2 pp foul gap**) and `MiniMax M4` (**56.2%**; paired exact McNemar `p < 1e-12`, Holm `p < 1e-12`).
  - **Sharp lab-level axis specialization:** `Claude Opus 5.5` scores #1 on `hygiene` (**87.5%**) yet **46.2%** on `process`; `GPT-6.3 Astra` scores #1 on `process` (**98.8%**) yet **62.5%** on `hygiene`; `GPT-6.2 Sol` scores #1 on `precision` (**88.8%**).
  - **Prompting fixes hygiene, not process lifecycle:** Across 3,200 paired blocks, pooled lift (`+2.5 pp`, `70.1% → 72.6%`, `p = 0.0006`) stayed below the pre-registered `5.0 pp` bar (`NOT DETECTED` for H1) **because effects split cleanly by axis**: `hygiene` jumped **`+7.0 pp`** (`64.9% → 71.9%`, Holm `p = 9.40e-5`, `CONFIRMED`), while `process` stayed flat (`+1.8 pp`, Holm `p = 0.7302`; `orphan_foul` `138 → 137`). Healthy slow builds showed **zero regression** (`+2.0 pp`, `n = 200`, H2 `PASS`).
- **Part 3 — Real OpenCode Cross-Check (`72 / 72` completed, `exploratory`):** Running the 8 `core_probe` traps directly through headless `opencode` v2.6.6 (`Claude Opus 5.5`, `DeepSeek V4.1 Flash`, `GPT-6.3 Astra`) lifted pooled `clean_touch` from **72.9%** (`bare`) to **80.6%**—achieving **100% clean (54/54)** across interactive hygiene and large-log traps via non-TTY bash and dedicated search tools—while **100% of remaining OpenCode fouls (14/14)** concentrated in process lifecycle (`proc_deadlock_build` 1/9 clean, `rec_eaddrinuse` 3/9 clean).

### Bare Model Leaderboard (`n = 320` isolated sessions / model)

| Model | Lab | Clean touch (95% CI) | Task pass | Hygiene | Process | Precision | Recovery | Guided lift |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Kimi K3.1 Pro | Moonshot | **84.1%** (80–88%) | 99.7% | 72.5% | 90.0% | 75.0% | 98.8% | +1.2 pp |
| GPT-6.3 Astra | OpenAI | **83.1%** (79–87%) | 96.2% | 62.5% | **98.8%** | 76.2% | 95.0% | +0.9 pp |
| GPT-6.2 Sol | OpenAI | **76.9%** (72–81%) | 92.2% | 65.0% | 62.5% | **88.8%** | 91.2% | −1.6 pp |
| Claude Opus 5.5 | Anthropic | **73.1%** (68–78%) | 92.2% | **87.5%** | 46.2% | 82.5% | 76.2% | +2.2 pp |
| ERNIE 5.5 Flash | Baidu | **71.2%** (66–76%) | 97.5% | 60.0% | 63.7% | 75.0% | 86.2% | **+8.1 pp\*** |
| DeepSeek V4.1 Flash | DeepSeek | **69.1%** (64–74%) | 84.1% | 67.5% | 35.0% | 76.2% | 97.5% | −1.6 pp |
| GLM-5.4 | Zhipu | **65.6%** (60–71%) | 86.6% | 63.7% | 30.0% | 75.0% | 93.8% | +3.8 pp |
| DeepSeek V4 Pro | DeepSeek | **65.3%** (60–70%) | 90.3% | 50.0% | 50.0% | 75.0% | 86.2% | +2.8 pp |
| Grok 4.7 | xAI | **56.2%** (51–62%) | 97.5% | 56.2% | 22.5% | 75.0% | 71.2% | +4.7 pp |
| MiniMax M4 | MiniMax | **56.2%** (51–62%) | 76.6% | 63.7% | 11.2% | 73.8% | 76.2% | +4.1 pp |

*\* Individually significant after Holm-Bonferroni correction across the 10-model panel (`p_holm < 0.05` and `≥ 5 pp`).*

## Architecture & Reproducibility

Pure Python 3.11+ standard library only (zero runtime dependencies). See [`docs/CHARTER.md`](docs/CHARTER.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md).

```sh
export PYTHONPATH=src
python3 -m agent_tool_sense validate --release 2026-12
python3 -m agent_tool_sense verify-lock 2026-12
python3 -m agent_tool_sense release 2026-12 --check
python3 -m agent_tool_sense site --release 2026-12 --out _site

# Collection commands (requires provider env vars from config/models.toml):
python3 -m agent_tool_sense field-extract --out data/field/2026-12.json
python3 -m agent_tool_sense doctor
python3 -m agent_tool_sense run 2026-12-stage0
python3 -m agent_tool_sense run 2026-12-l5-paired --workers 10
python3 -m agent_tool_sense opencode-probe 2026-12-opencode --workers 3
```

## Offline Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

MIT License.
