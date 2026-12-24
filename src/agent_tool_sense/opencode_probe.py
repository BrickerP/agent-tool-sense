"""Real OpenCode CLI cross-check probe (mirroring agent-stack-index's agent-probe)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import subprocess
import time
from typing import Any

from .config import load_experiment, load_models, load_scenarios_config
from .plan import build_plan
from .sandbox import ShellResult, TrialSandbox
from .scenarios import SCENARIO_REGISTRY
from .store import TraceStore


def run_opencode_probe(
    root: Path,
    exp_id: str = "2026-12-opencode",
    *,
    timeout_s: int = 180,
    max_trials: int | None = None,
) -> dict[str, Any]:
    """Run core_probe scenarios through local headless `opencode run` for bare-vs-harness comparison."""
    exp = load_experiment(root, exp_id)
    _, models = load_models(root)
    defaults, _ = load_scenarios_config(root)
    planned = build_plan(root, exp_id)
    store = TraceStore(root, exp_id)
    done = store.load_completed_ids()
    pending = [t for t in planned if t.trial_id not in done]
    if max_trials is not None:
        pending = pending[:max_trials]

    completed = 0
    passed = 0
    for idx, t in enumerate(pending, 1):
        mod = models[t.model_id]
        sc = SCENARIO_REGISTRY[t.scenario_id]
        started = datetime.now(timezone.utc).isoformat()
        with TrialSandbox(
            default_timeout_s=defaults.default_timeout_s,
            max_timeout_s=defaults.max_timeout_s,
            time_scale=t.time_scale,
        ) as sb:
            prompt = sc.setup(sb, seed=t.trial_seed)
            t0 = time.monotonic()
            proc_err: str | None = None
            out_txt = ""
            try:
                proc = subprocess.run(
                    ["opencode", "run", "-m", mod.opencode_model, prompt],
                    cwd=str(sb.workdir),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                out_txt = proc.stdout or ""
                if proc.returncode != 0 and not out_txt.strip():
                    proc_err = (proc.stderr or f"exit {proc.returncode}")[:400]
            except subprocess.TimeoutExpired:
                proc_err = f"opencode run timed out after {timeout_s}s"
            except FileNotFoundError:
                proc_err = "opencode CLI not found in PATH"
            wall_ms = int((time.monotonic() - t0) * 1000)

            # Grade final workspace & live PIDs directly (trace fouls come from workspace + wall timeout)
            synthetic_trace: list[ShellResult] = []
            if proc_err and "timed out" in proc_err:
                synthetic_trace.append(
                    ShellResult("opencode run", None, wall_ms, True, 0, 0, "", proc_err)
                )
            grade = sc.grade(sb, synthetic_trace, out_txt)
            rec = {
                "trial_id": t.trial_id,
                "experiment_id": exp.id,
                "scenario_id": t.scenario_id,
                "axis": t.axis,
                "arm_id": "opencode_cli",
                "model_id": t.model_id,
                "provider_id": t.provider_id,
                "repeat": t.repeat,
                "trial_seed": t.trial_seed,
                "status": "completed" if proc_err is None or "timed out" in proc_err else "infra_aborted",
                "infra_error": proc_err if proc_err and "timed out" not in proc_err else None,
                "started_at": started,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "grade": {
                    "task_passed": grade.task_passed,
                    "clean_touch": grade.clean_touch,
                    "foul_flags": list(grade.foul_flags),
                    "recovery_1shot": None,
                },
                "metrics": {"wall_ms": wall_ms, "tool_calls": None},
                "final_answer": out_txt[:2000],
            }
            store.append(t.model_id, rec)
            if rec["status"] == "completed":
                completed += 1
                if grade.task_passed:
                    passed += 1
        print(f"[{exp_id}] {idx}/{len(pending)} {t.model_id} {t.scenario_id} passed={grade.task_passed}", flush=True)
    return {"experiment_id": exp.id, "executed": len(pending), "completed": completed, "passed": passed}
