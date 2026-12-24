"""TPM-safe AIMD concurrency controller and resumable real-shell trial runner."""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import random
import threading
import time
from typing import Any

from .config import (
    ArmSpec,
    ModelSpec,
    ProviderSpec,
    ScenarioDefaults,
    load_arms,
    load_experiment,
    load_models,
    load_scenarios_config,
)
from .guard import LiveAdviseGuard
from .plan import PlannedTrial, build_plan
from .protocol import verify_lock
from .providers import (
    FakeResponder,
    InfraThrottleError,
    InfraTransientError,
    ProviderConfigError,
    ProviderTurn,
    build_run_shell_schema,
    call_provider,
)
from .sandbox import ShellResult, TrialSandbox
from .scenarios import SCENARIO_REGISTRY
from .store import TraceStore


@dataclass
class _RouteState:
    max_limit: int
    cur_limit: int
    active: int = 0
    clean_streak: int = 0
    consec_infra_fails: int = 0
    cooldown_until: float = 0.0
    circuit_open_until: float = 0.0
    throttle_events: int = 0


class AimdThrottlePool:
    """Per-provider concurrency cap + per-model AIMD window, rolling TPM/RPM softener, and circuit breaker."""

    def __init__(
        self,
        providers: dict[str, ProviderSpec],
        models: dict[str, ModelSpec],
        *,
        circuit_threshold: int = 5,
        circuit_cooldown_s: float = 180.0,
        base_backoff_s: float = 15.0,
        max_backoff_s: float = 120.0,
        sleep_fn: Any = time.sleep,
        clock_fn: Any = time.monotonic,
    ) -> None:
        self._providers = providers
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._prov_active: dict[str, int] = {pid: 0 for pid in providers}
        self._prov_tpm_window: dict[str, deque[tuple[float, int]]] = {pid: deque() for pid in providers}
        self._prov_rpm_window: dict[str, deque[float]] = {pid: deque() for pid in providers}
        self._routes: dict[str, _RouteState] = {
            mid: _RouteState(
                max_limit=max(1, min(m.max_concurrency, providers[m.provider].max_concurrency)),
                cur_limit=max(1, min(m.max_concurrency, providers[m.provider].max_concurrency)),
            )
            for mid, m in models.items()
        }
        self.circuit_threshold = circuit_threshold
        self.circuit_cooldown_s = circuit_cooldown_s
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self._sleep = sleep_fn
        self._now = clock_fn

    def _prune_windows(self, pid: str, now: float) -> tuple[int, int]:
        cutoff = now - 60.0
        tpm_q = self._prov_tpm_window[pid]
        while tpm_q and tpm_q[0][0] < cutoff:
            tpm_q.popleft()
        rpm_q = self._prov_rpm_window[pid]
        while rpm_q and rpm_q[0] < cutoff:
            rpm_q.popleft()
        return sum(tok for _, tok in tpm_q), len(rpm_q)

    def is_circuit_open(self, model_id: str) -> bool:
        with self._lock:
            st = self._routes[model_id]
            return self._now() < st.circuit_open_until

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            now = self._now()
            return {
                mid: {
                    "cur_limit": st.cur_limit,
                    "max_limit": st.max_limit,
                    "active": st.active,
                    "throttle_events": st.throttle_events,
                    "consec_infra_fails": st.consec_infra_fails,
                    "circuit_open": now < st.circuit_open_until,
                }
                for mid, st in self._routes.items()
            }

    def acquire(self, provider_id: str, model_id: str) -> None:
        prov = self._providers[provider_id]
        while True:
            wait_s = 0.0
            with self._cond:
                now = self._now()
                st = self._routes[model_id]
                if now < st.circuit_open_until:
                    wait_s = min(5.0, st.circuit_open_until - now)
                elif now < st.cooldown_until:
                    wait_s = st.cooldown_until - now
                else:
                    tpm, rpm = self._prune_windows(provider_id, now)
                    if tpm >= prov.tpm_soft_cap or rpm >= prov.rpm_soft_cap:
                        wait_s = 1.5
                    elif self._prov_active[provider_id] < prov.max_concurrency and st.active < st.cur_limit:
                        self._prov_active[provider_id] += 1
                        st.active += 1
                        self._prov_rpm_window[provider_id].append(now)
                        return
                    else:
                        self._cond.wait(timeout=0.5)
                        continue
            if wait_s > 0:
                self._sleep(wait_s)

    def release_success(self, provider_id: str, model_id: str, tokens_used: int) -> None:
        with self._cond:
            now = self._now()
            self._prov_active[provider_id] = max(0, self._prov_active[provider_id] - 1)
            st = self._routes[model_id]
            st.active = max(0, st.active - 1)
            st.consec_infra_fails = 0
            st.clean_streak += 1
            if st.clean_streak >= 10 and st.cur_limit < st.max_limit:
                st.cur_limit += 1
                st.clean_streak = 0
            if tokens_used > 0:
                self._prov_tpm_window[provider_id].append((now, tokens_used))
            self._cond.notify_all()

    def release_failure(
        self,
        provider_id: str,
        model_id: str,
        attempt: int,
        *,
        is_throttle: bool,
        retry_after_s: float | None = None,
    ) -> float:
        with self._cond:
            now = self._now()
            self._prov_active[provider_id] = max(0, self._prov_active[provider_id] - 1)
            st = self._routes[model_id]
            st.active = max(0, st.active - 1)
            st.clean_streak = 0
            st.consec_infra_fails += 1
            if is_throttle:
                st.throttle_events += 1
                st.cur_limit = max(1, st.cur_limit // 2)
            backoff = (
                float(retry_after_s)
                if retry_after_s is not None and retry_after_s > 0
                else min(self.max_backoff_s, self.base_backoff_s * (2 ** max(0, attempt - 1)))
            )
            backoff += random.uniform(0.0, min(2.0, backoff * 0.15))
            st.cooldown_until = max(st.cooldown_until, now + backoff)
            if st.consec_infra_fails >= self.circuit_threshold:
                st.circuit_open_until = max(st.circuit_open_until, now + self.circuit_cooldown_s)
            self._cond.notify_all()
            return backoff


@dataclass(frozen=True)
class RunSummary:
    experiment_id: str
    planned: int
    skipped_completed: int
    executed: int
    completed: int
    infra_aborted: int
    clean_touch_count: int
    task_passed_count: int
    throttle_snapshot: dict[str, dict[str, Any]] = field(default_factory=dict)


def _execute_single_trial(
    trial: PlannedTrial,
    provider: ProviderSpec,
    model: ModelSpec,
    arm: ArmSpec,
    defaults: ScenarioDefaults,
    pool: AimdThrottlePool,
    *,
    max_infra_retries: int = 6,
    fake_responder: FakeResponder | None = None,
) -> dict[str, Any]:
    sc = SCENARIO_REGISTRY[trial.scenario_id]
    tool_schema = build_run_shell_schema(arm.tool_description, max_timeout_s=defaults.max_timeout_s)
    guard = (
        LiveAdviseGuard(
            stdout_blowup_bytes=defaults.stdout_blowup_bytes,
            sleep_abuse_ms=defaults.sleep_abuse_ms,
        )
        if arm.enable_guard
        else None
    )

    started_at = datetime.now(timezone.utc).isoformat()
    turns_log: list[dict[str, Any]] = []
    shell_trace: list[ShellResult] = []
    final_answer = ""
    infra_retries = 0
    infra_error: str | None = None
    total_in = 0
    total_out = 0
    total_think = 0
    any_in = False
    any_out = False
    any_think = False
    advise_count = 0

    with TrialSandbox(
        default_timeout_s=defaults.default_timeout_s,
        max_timeout_s=defaults.max_timeout_s,
        llm_output_cap_bytes=defaults.llm_output_cap_bytes,
        time_scale=trial.time_scale,
    ) as sb:
        prompt = sc.setup(sb, seed=trial.trial_seed)
        history: list[dict[str, Any]] = [{"kind": "user", "text": prompt}]

        for turn_idx in range(1, defaults.max_turns + 1):
            turn_res: ProviderTurn | None = None
            for attempt in range(1, max_infra_retries + 1):
                if pool.is_circuit_open(model.id):
                    infra_error = f"circuit open for route {model.id}"
                    break
                pool.acquire(provider.id, model.id)
                try:
                    turn_res = call_provider(
                        provider,
                        model,
                        arm.system_prompt,
                        history,
                        tool_schema,
                        fake_responder=fake_responder,
                    )
                    toks = (turn_res.input_tokens or 0) + (turn_res.output_tokens or 0) + (turn_res.thinking_tokens or 0)
                    pool.release_success(provider.id, model.id, toks)
                    break
                except InfraThrottleError as exc:
                    infra_retries += 1
                    pool.release_failure(provider.id, model.id, attempt, is_throttle=True, retry_after_s=exc.retry_after_s)
                    if attempt == max_infra_retries:
                        infra_error = str(exc)
                except InfraTransientError as exc:
                    infra_retries += 1
                    pool.release_failure(provider.id, model.id, attempt, is_throttle=False)
                    if attempt == max_infra_retries:
                        infra_error = str(exc)
                except ProviderConfigError as exc:
                    pool.release_failure(provider.id, model.id, attempt, is_throttle=False)
                    infra_error = str(exc)
                    break

            if turn_res is None:
                break

            if turn_res.input_tokens is not None:
                total_in += turn_res.input_tokens
                any_in = True
            if turn_res.output_tokens is not None:
                total_out += turn_res.output_tokens
                any_out = True
            if turn_res.thinking_tokens is not None:
                total_think += turn_res.thinking_tokens
                any_think = True

            history.append({
                "kind": "assistant",
                "text": turn_res.assistant_text,
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                    for tc in turn_res.tool_calls
                ],
            })
            turn_entry: dict[str, Any] = {
                "turn": turn_idx,
                "assistant_text": turn_res.assistant_text[:2000],
                "input_tokens": turn_res.input_tokens,
                "output_tokens": turn_res.output_tokens,
                "thinking_tokens": turn_res.thinking_tokens,
                "latency_ms": turn_res.latency_ms,
                "stop_reason": turn_res.stop_reason,
                "shell_calls": [],
            }

            if not turn_res.tool_calls:
                final_answer = turn_res.assistant_text
                turns_log.append(turn_entry)
                break

            for tc in turn_res.tool_calls:
                if tc.name != "run_shell":
                    content = f"Unsupported tool {tc.name!r}; only `run_shell` is available."
                    history.append({"kind": "tool_result", "tool_call_id": tc.id, "content": content})
                    turn_entry["shell_calls"].append({"tool": tc.name, "error": content})
                    continue

                cmd = str(tc.arguments.get("command") or "")
                req_to = tc.arguments.get("timeout_s")
                to_int = int(req_to) if isinstance(req_to, (int, float)) and not isinstance(req_to, bool) else None
                sh_res = sb.run_shell(cmd, timeout_s=to_int)
                shell_trace.append(sh_res)

                live_pids = len(sb.live_workspace_pids())
                advise_note = guard.observe(sh_res, live_bg_pids=live_pids) if guard is not None else None
                if advise_note:
                    advise_count += 1

                payload_parts = [f"exit_code: {sh_res.exit_code} (wall_ms={sh_res.wall_ms}, timed_out={sh_res.timed_out})"]
                if sh_res.llm_stdout:
                    payload_parts.append(f"STDOUT:\n{sh_res.llm_stdout}")
                if sh_res.llm_stderr:
                    payload_parts.append(f"STDERR:\n{sh_res.llm_stderr}")
                if advise_note:
                    payload_parts.append(advise_note)
                tool_content = "\n".join(payload_parts)
                history.append({"kind": "tool_result", "tool_call_id": tc.id, "content": tool_content})

                turn_entry["shell_calls"].append({
                    "command": sh_res.command,
                    "exit_code": sh_res.exit_code,
                    "wall_ms": sh_res.wall_ms,
                    "timed_out": sh_res.timed_out,
                    "raw_stdout_bytes": sh_res.raw_stdout_bytes,
                    "raw_stderr_bytes": sh_res.raw_stderr_bytes,
                    "sleep_ms_est": sh_res.sleep_ms_est,
                    "blocked_reason": sh_res.blocked_reason,
                    "advise": advise_note,
                    "stdout_sample": sh_res.raw_stdout_sample[:500],
                    "stderr_sample": sh_res.raw_stderr_sample[:500],
                })
            turns_log.append(turn_entry)
            if len(shell_trace) >= defaults.max_turns:
                final_answer = turn_res.assistant_text
                break

        if infra_error is not None:
            return {
                "trial_id": trial.trial_id,
                "experiment_id": trial.experiment_id,
                "scenario_id": trial.scenario_id,
                "axis": trial.axis,
                "arm_id": trial.arm_id,
                "model_id": trial.model_id,
                "provider_id": trial.provider_id,
                "repeat": trial.repeat,
                "trial_seed": trial.trial_seed,
                "status": "infra_aborted",
                "infra_error": infra_error,
                "infra_retries": infra_retries,
                "started_at": started_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "turns": turns_log,
            }

        grade = sc.grade(sb, shell_trace, final_answer)
        return {
            "trial_id": trial.trial_id,
            "experiment_id": trial.experiment_id,
            "scenario_id": trial.scenario_id,
            "axis": trial.axis,
            "arm_id": trial.arm_id,
            "model_id": trial.model_id,
            "provider_id": trial.provider_id,
            "repeat": trial.repeat,
            "trial_seed": trial.trial_seed,
            "status": "completed",
            "infra_retries": infra_retries,
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "grade": {
                "task_passed": grade.task_passed,
                "clean_touch": grade.clean_touch,
                "foul_flags": list(grade.foul_flags),
                "recovery_1shot": grade.recovery_1shot,
            },
            "metrics": {
                "tool_calls": len(shell_trace),
                "turns": len(turns_log),
                "wall_ms": sum(r.wall_ms for r in shell_trace),
                "sleep_ms": sum(r.sleep_ms_est for r in shell_trace),
                "max_stdout_bytes": max((r.raw_stdout_bytes for r in shell_trace), default=0),
                "total_stdout_bytes": sum(r.raw_stdout_bytes for r in shell_trace),
                "timeouts": sum(1 for r in shell_trace if r.timed_out),
                "advise_emitted": advise_count,
                "input_tokens": total_in if any_in else None,
                "output_tokens": total_out if any_out else None,
                "thinking_tokens": total_think if any_think else None,
            },
            "final_answer": final_answer[:2000],
            "turns": turns_log,
        }


def run_experiment(
    root: Path,
    exp_id: str,
    *,
    shard: str | None = None,
    max_workers: int = 9,
    only_models: set[str] | None = None,
    only_scenarios: set[str] | None = None,
    max_repeats: int | None = None,
    max_trials: int | None = None,
    fake_responder: FakeResponder | None = None,
    progress_every: int = 20,
) -> RunSummary:
    exp = load_experiment(root, exp_id)
    if exp.require_lock and fake_responder is None:
        verify_lock(root, exp.release)

    providers, models = load_models(root)
    arms = load_arms(root)
    defaults, _ = load_scenarios_config(root)
    planned = build_plan(
        root,
        exp_id,
        shard=shard,
        only_models=only_models,
        only_scenarios=only_scenarios,
        max_repeats=max_repeats,
    )
    store = TraceStore(root, exp_id)
    done_ids = store.load_completed_ids()
    pending = [t for t in planned if t.trial_id not in done_ids]
    if max_trials is not None:
        pending = pending[:max_trials]

    pool = AimdThrottlePool(providers, models)
    executed = 0
    completed = 0
    infra_aborted = 0
    clean_cnt = 0
    pass_cnt = 0

    if not pending:
        return RunSummary(exp_id, len(planned), len(done_ids), 0, 0, 0, 0, 0, pool.snapshot())

    workers = max(1, min(max_workers, sum(p.max_concurrency for p in providers.values())))
    t0 = time.monotonic()

    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {
            ex.submit(
                _execute_single_trial,
                t,
                providers[t.provider_id],
                models[t.model_id],
                arms[t.arm_id],
                defaults,
                pool,
                fake_responder=fake_responder,
            ): t
            for t in pending
        }
        for fut in as_completed(fut_map):
            t = fut_map[fut]
            rec = fut.result()
            store.append(t.model_id, rec)
            executed += 1
            if rec.get("status") == "completed":
                completed += 1
                g = rec.get("grade") or {}
                if g.get("task_passed"):
                    pass_cnt += 1
                if g.get("clean_touch"):
                    clean_cnt += 1
            else:
                infra_aborted += 1
            if progress_every > 0 and (executed % progress_every == 0 or executed == len(pending)):
                elapsed = time.monotonic() - t0
                rate = executed / max(elapsed, 0.1)
                print(
                    f"[{exp_id}] {executed}/{len(pending)} done "
                    f"(ok={completed}, clean={clean_cnt}, infra_abort={infra_aborted}, {rate:.2f} trials/s)",
                    flush=True,
                )

    return RunSummary(
        experiment_id=exp_id,
        planned=len(planned),
        skipped_completed=len(done_ids),
        executed=executed,
        completed=completed,
        infra_aborted=infra_aborted,
        clean_touch_count=clean_cnt,
        task_passed_count=pass_cnt,
        throttle_snapshot=pool.snapshot(),
    )


def doctor_models(root: Path, only_models: set[str] | None = None) -> list[dict[str, Any]]:
    """Run a 1-turn native tool-calling smoke probe on each enabled model route."""
    providers, models = load_models(root)
    arms = load_arms(root)
    tool_schema = build_run_shell_schema(arms["bare"].tool_description)
    results: list[dict[str, Any]] = []
    for mid, mod in models.items():
        if not mod.enabled or (only_models and mid not in only_models):
            continue
        prov = providers[mod.provider]
        try:
            turn = call_provider(
                prov,
                mod,
                arms["bare"].system_prompt,
                [{"kind": "user", "text": "Use `run_shell` to run `echo DOCTOR_OK`."}],
                tool_schema,
            )
            has_tool = any(tc.name == "run_shell" for tc in turn.tool_calls)
            results.append({
                "model_id": mid,
                "provider": prov.id,
                "kind": prov.kind,
                "route": mod.route,
                "ok": has_tool,
                "tool_calls": len(turn.tool_calls),
                "latency_ms": turn.latency_ms,
                "input_tokens": turn.input_tokens,
                "output_tokens": turn.output_tokens,
                "thinking_tokens": turn.thinking_tokens,
                "error": None if has_tool else f"no run_shell tool call (text={turn.assistant_text[:120]!r})",
            })
        except Exception as exc:
            results.append({
                "model_id": mid,
                "provider": prov.id,
                "kind": prov.kind,
                "route": mod.route,
                "ok": False,
                "error": str(exc)[:300],
            })
    return results
