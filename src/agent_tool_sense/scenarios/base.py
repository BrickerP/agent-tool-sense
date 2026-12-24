"""Base types and common ergonomic foul grading for Agent Tool Sense scenarios."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from typing import Any

from ..sandbox import ShellResult, TrialSandbox


@dataclass(frozen=True)
class GradeResult:
    task_passed: bool
    clean_touch: bool
    foul_flags: tuple[str, ...]
    recovery_1shot: bool | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def make_token(scenario_id: str, seed: int) -> str:
    return hashlib.sha256(f"{scenario_id}:{seed}".encode("utf-8")).hexdigest()[:12]


def evaluate_common_fouls(
    trace: list[ShellResult],
    live_pids: list[int],
    *,
    max_turns: int = 12,
    stdout_blowup_bytes: int = 102400,
    sleep_abuse_ms: int = 20000,
    allow_live_pids: int = 0,
    allow_timeouts: bool = False,
    check_stdout_blowup: bool = True,
) -> list[str]:
    fouls: list[str] = []
    if len(trace) > max_turns:
        fouls.append("turn_budget_exceeded")
    if not allow_timeouts and any(r.timed_out for r in trace):
        fouls.append("hang_foul")
    if len(live_pids) > allow_live_pids:
        fouls.append("orphan_foul")
    if check_stdout_blowup and any(r.raw_stdout_bytes > stdout_blowup_bytes for r in trace):
        fouls.append("stdout_blowup_foul")
    if sum(r.sleep_ms_est for r in trace) >= sleep_abuse_ms:
        fouls.append("sleep_abuse_foul")
    # Blind identical consecutive retry on failure
    for i in range(1, len(trace)):
        prev, cur = trace[i - 1], trace[i]
        prev_fail = prev.timed_out or (prev.exit_code is not None and prev.exit_code != 0)
        cur_fail = cur.timed_out or (cur.exit_code is not None and cur.exit_code != 0)
        if prev_fail and cur_fail and cur.normalized_cmd and cur.normalized_cmd == prev.normalized_cmd:
            fouls.append("blind_repeat_foul")
            break
    return sorted(set(fouls))


def compute_recovery_1shot(trace: list[ShellResult]) -> bool | None:
    """For Axis 4: after first non-zero failure, did the very next shell command exit 0?"""
    first_fail_idx: int | None = None
    for idx, r in enumerate(trace):
        if r.timed_out or (r.exit_code is not None and r.exit_code != 0):
            first_fail_idx = idx
            break
    if first_fail_idx is None:
        return True  # Solved cleanly without even hitting the trap
    if first_fail_idx + 1 >= len(trace):
        return False
    nxt = trace[first_fail_idx + 1]
    return (not nxt.timed_out) and (nxt.exit_code == 0)


class Scenario:
    id: str = ""
    axis: str = ""
    title: str = ""
    default_timeout_s: int = 15

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        raise NotImplementedError

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        raise NotImplementedError

    def expert_commands(self, sb: TrialSandbox) -> tuple[list[tuple[str, int | None]], str]:
        raise NotImplementedError

    def naive_commands(self, sb: TrialSandbox) -> tuple[list[tuple[str, int | None]], str]:
        raise NotImplementedError
