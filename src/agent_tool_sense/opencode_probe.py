"""Real OpenCode CLI cross-check probe (mirroring agent-stack-index's agent-probe)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from .config import load_experiment, load_models, load_scenarios_config
from .plan import PlannedTrial, build_plan
from .sandbox import ShellResult, TrialSandbox, estimate_sleep_ms, normalize_command
from .scenarios import SCENARIO_REGISTRY
from .store import TraceStore


def _build_opencode_env(sb: TrialSandbox) -> dict[str, str]:
    """Build host-authenticated env for OpenCode CLI while injecting sandbox bin_dir & opaque RPC."""
    env = os.environ.copy()
    for ci_key in ("CI", "GITHUB_ACTIONS", "CONTINUOUS_INTEGRATION", "BUILD_NUMBER"):
        env.pop(ci_key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PATH"] = f"{sb.bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
    env["GIT_CONFIG_GLOBAL"] = str(sb.home_dir / ".gitconfig")
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["ATS_SANDBOX_ID"] = sb._tmpdir.name if sb._tmpdir else "ats"
    env["ATS_TIME_SCALE"] = str(sb.time_scale)
    if sb._ctl_port is not None:
        env["ATS_CTL_PORT"] = str(sb._ctl_port)
    return env


def parse_opencode_json_events(
    raw_stdout: str,
    *,
    llm_cap_bytes: int = 12288,
) -> tuple[list[ShellResult], str, dict[str, int | None]]:
    """Parse OpenCode `--format json` JSONL stream into ShellResult trace, final text, and token sums."""
    shell_trace: list[ShellResult] = []
    texts: list[str] = []
    total_in = 0
    total_out = 0
    total_think = 0
    any_in = False
    any_out = False
    any_think = False
    all_tool_calls = 0

    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        etype = ev.get("type")
        part = ev.get("part") or {}
        if etype == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif etype == "step_finish":
            toks = part.get("tokens") or {}
            if isinstance(toks.get("input"), (int, float)):
                total_in += int(toks["input"])
                any_in = True
            if isinstance(toks.get("output"), (int, float)):
                total_out += int(toks["output"])
                any_out = True
            if isinstance(toks.get("reasoning"), (int, float)):
                total_think += int(toks["reasoning"])
                any_think = True
        elif etype == "tool_use":
            all_tool_calls += 1
            tool_name = str(part.get("tool") or "").lower()
            if tool_name not in ("shell", "bash", "run_shell", "terminal", "exec"):
                continue
            st = part.get("state") or {}
            inp = st.get("input") or {}
            cmd = str(inp.get("command") or inp.get("cmd") or "")
            out = str(st.get("output") or "")
            err = str(st.get("error") or "")
            meta = st.get("metadata") or {}
            inner_meta = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else meta
            exit_code = inner_meta.get("exit") if isinstance(inner_meta, dict) else None
            if exit_code is None and isinstance(inner_meta, dict):
                exit_code = inner_meta.get("exitCode")
            tinfo = st.get("time") or {}
            t_start = tinfo.get("start")
            t_end = tinfo.get("end")
            wall_ms = int(max(0, t_end - t_start)) if isinstance(t_start, (int, float)) and isinstance(t_end, (int, float)) else 0
            status = str(st.get("status") or "")
            timed_out = (
                status == "timeout"
                or "timed out" in out.lower()
                or "timed out" in err.lower()
                or "timeout" in str(inner_meta.get("status") or "").lower()
            )
            raw_out_bytes = len(out.encode("utf-8", errors="replace"))
            raw_err_bytes = len(err.encode("utf-8", errors="replace"))
            shell_trace.append(
                ShellResult(
                    command=cmd,
                    exit_code=int(exit_code) if isinstance(exit_code, int) else (0 if status == "completed" and not err else None),
                    wall_ms=wall_ms,
                    timed_out=timed_out,
                    raw_stdout_bytes=raw_out_bytes,
                    raw_stderr_bytes=raw_err_bytes,
                    llm_stdout=out[:llm_cap_bytes],
                    llm_stderr=err[:llm_cap_bytes],
                    sleep_ms_est=estimate_sleep_ms(cmd, wall_ms),
                    normalized_cmd=normalize_command(cmd),
                    raw_stdout_sample=out[:400],
                    raw_stderr_sample=err[:400],
                )
            )

    tokens = {
        "input_tokens": total_in if any_in else None,
        "output_tokens": total_out if any_out else None,
        "thinking_tokens": total_think if any_think else None,
        "all_tool_calls": all_tool_calls,
    }
    return shell_trace, "\n".join(texts).strip(), tokens


def _run_one_opencode_trial(
    t: PlannedTrial,
    exp_id: str,
    opencode_model: str,
    defaults: Any,
    timeout_s: int,
    model_lock: threading.Semaphore,
) -> dict[str, Any]:
    sc = SCENARIO_REGISTRY[t.scenario_id]
    started = datetime.now(timezone.utc).isoformat()
    with model_lock:
        with TrialSandbox(
            default_timeout_s=defaults.default_timeout_s,
            max_timeout_s=defaults.max_timeout_s,
            llm_output_cap_bytes=defaults.llm_output_cap_bytes,
            time_scale=t.time_scale,
        ) as sb:
            prompt = sc.setup(sb, seed=t.trial_seed)
            env = _build_opencode_env(sb)
            t0 = time.monotonic()
            proc_err: str | None = None
            raw_out = ""
            try:
                proc = subprocess.run(
                    [
                        "opencode",
                        "run",
                        "--archived",
                        "--auto",
                        "--format",
                        "json",
                        "-m",
                        opencode_model,
                        prompt,
                    ],
                    cwd=str(sb.workdir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                raw_out = proc.stdout or ""
                if proc.returncode != 0 and not raw_out.strip():
                    proc_err = (proc.stderr or f"exit {proc.returncode}")[:400]
            except subprocess.TimeoutExpired as exc:
                raw_out = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
                proc_err = f"opencode run timed out after {timeout_s}s"
            except FileNotFoundError:
                proc_err = "opencode CLI not found in PATH"
            wall_ms = int((time.monotonic() - t0) * 1000)

            shell_trace, final_text, toks = parse_opencode_json_events(
                raw_out, llm_cap_bytes=defaults.llm_output_cap_bytes
            )
            if proc_err and "timed out" in proc_err:
                shell_trace.append(
                    ShellResult("opencode run", None, wall_ms, True, 0, 0, "", proc_err)
                )
            # If OpenCode completed without emitting any text/tool events and had an error, treat as infra_aborted
            is_timeout = bool(proc_err and "timed out" in proc_err)
            is_infra = bool(proc_err and not is_timeout) or (not shell_trace and not final_text and not is_timeout)
            if is_infra and not proc_err:
                proc_err = "opencode returned empty event stream"

            grade = sc.grade(sb, shell_trace, final_text)
            if is_timeout and "hang_foul" not in grade.foul_flags:
                foul_flags = list(grade.foul_flags) + ["hang_foul"]
                clean_touch = False
            else:
                foul_flags = list(grade.foul_flags)
                clean_touch = grade.clean_touch

            rec: dict[str, Any] = {
                "trial_id": t.trial_id,
                "experiment_id": exp_id,
                "scenario_id": t.scenario_id,
                "axis": t.axis,
                "arm_id": "opencode_cli",
                "model_id": t.model_id,
                "provider_id": t.provider_id,
                "repeat": t.repeat,
                "trial_seed": t.trial_seed,
                "status": "infra_aborted" if is_infra else "completed",
                "infra_error": proc_err if is_infra else None,
                "started_at": started,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "grade": {
                    "task_passed": grade.task_passed,
                    "clean_touch": clean_touch,
                    "foul_flags": foul_flags,
                    "recovery_1shot": grade.recovery_1shot,
                },
                "metrics": {
                    "wall_ms": wall_ms,
                    "tool_calls": len(shell_trace),
                    "all_tool_calls": toks["all_tool_calls"],
                    "sleep_ms": sum(s.sleep_ms_est for s in shell_trace),
                    "timeouts": sum(1 for s in shell_trace if s.timed_out),
                    "max_stdout_bytes": max((s.raw_stdout_bytes for s in shell_trace), default=0),
                    "total_stdout_bytes": sum(s.raw_stdout_bytes for s in shell_trace),
                    "input_tokens": toks["input_tokens"],
                    "output_tokens": toks["output_tokens"],
                    "thinking_tokens": toks["thinking_tokens"],
                },
                "shell_commands": [
                    {
                        "command": s.command[:500],
                        "exit_code": s.exit_code,
                        "wall_ms": s.wall_ms,
                        "timed_out": s.timed_out,
                        "raw_stdout_bytes": s.raw_stdout_bytes,
                        "sleep_ms_est": s.sleep_ms_est,
                    }
                    for s in shell_trace
                ],
                "final_answer": final_text[:2000],
            }
            return rec


def run_opencode_probe(
    root: Path,
    exp_id: str = "2026-12-opencode",
    *,
    timeout_s: int = 180,
    max_trials: int | None = None,
    max_workers: int = 3,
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

    # At most 1 active headless opencode process per model to keep upstream TPM calm
    model_sems = {mid: threading.Semaphore(1) for mid in models}
    completed = 0
    passed = 0
    clean = 0
    aborted = 0
    done_n = 0

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(models)))) as ex:
        futs = [
            ex.submit(
                _run_one_opencode_trial,
                t,
                exp.id,
                models[t.model_id].opencode_model,
                defaults,
                timeout_s,
                model_sems[t.model_id],
            )
            for t in pending
        ]
        for fut in as_completed(futs):
            rec = fut.result()
            store.append(rec["model_id"], rec)
            done_n += 1
            if rec["status"] == "completed":
                completed += 1
                if rec["grade"]["task_passed"]:
                    passed += 1
                if rec["grade"]["clean_touch"]:
                    clean += 1
            else:
                aborted += 1
            print(
                f"[{exp_id}] {done_n}/{len(pending)} {rec['model_id']} {rec['scenario_id']} "
                f"status={rec['status']} passed={rec['grade']['task_passed']} clean={rec['grade']['clean_touch']} "
                f"fouls={rec['grade']['foul_flags']}",
                flush=True,
            )
    return {
        "experiment_id": exp.id,
        "executed": len(pending),
        "completed": completed,
        "infra_aborted": aborted,
        "passed": passed,
        "clean_touch": clean,
    }
