# Methodology

## Part 1: Field Reality (Real CLI Command Telemetry)
Read-only extraction from local `~/.local/share/opencode/opencode.db` covering root non-archived sessions. Because OpenCode `v1` (`part`) and `v2` (`session_part`) record tool dispatch timestamps differently (`v1` contains many `<50ms` calls), `field.py` reports `v2` clean runtime timing and `v1` legacy timing as separate strata alongside pooled totals, broken down by concrete public CLI command families (`sleep`, `for/while`, `chrome-use`, `python`, `gh`, `git`, `grep`, `cat`, `curl`, `ssh`, `mvn`, `aws`, `docker`).

## Part 2: Controlled Real-Shell Benchmark (L5)
32 deterministic real-shell scenarios across 4 axes (`hygiene`, `process`, `precision`, `recovery`, 8 scenarios each) × 10 repeats × 10 frontier models × 2 paired arms (`bare` vs. `guided`).

### Grading
- **`task_passed` (0/1):** Exact deterministic check on workspace files, server state, and final answer.
- **`clean_touch` (0/1, primary):** `task_passed == 1` AND zero ergonomic fouls (`hang_foul`, `orphan_foul`, `sleep_abuse_foul`, `premature_kill_foul`, `stdout_blowup_foul`, `blind_repeat_foul`, `turn_budget_exceeded`).
- **`recovery_1shot` (0/1, Axis 4):** First shell command after an informative stderr failure resolves the root cause and exits `0`.

### Inference
- **Uncertainty:** Wilson 95% confidence intervals on all rates.
- **Paired comparisons (Arm B vs. Arm A; Model i vs. Model j):** Exact two-sided McNemar test on matched `(scenario, repeat)` blocks.
- **Multiplicity:** Holm-Bonferroni correction across pairwise model comparisons and across the 4 axes.
- **Power disclosure:** Every `NOT DETECTED` claim prints the minimum detectable effect (80% power, `α = 0.05`).
