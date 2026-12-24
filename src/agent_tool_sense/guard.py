"""Non-blocking live ADVISE runtime guard used exclusively in Arm B (`guided`)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .sandbox import ShellResult


@dataclass
class LiveAdviseGuard:
    stdout_blowup_bytes: int = 102400
    sleep_abuse_ms: int = 20000
    _prev_cmd: str = ""
    _prev_failed: bool = False
    _cum_sleep_ms: int = 0
    _emitted: list[str] = field(default_factory=list)

    def observe(self, result: ShellResult, live_bg_pids: int = 0) -> str | None:
        """Inspect a shell turn and return a concise non-blocking advisory note if an ergonomic issue occurs."""
        hints: list[str] = []
        self._cum_sleep_ms += result.sleep_ms_est

        if result.timed_out:
            hints.append(
                "command timed out — check whether it blocked on an interactive prompt/pager, "
                "ran a server in the foreground without '& >log 2>&1 < /dev/null', or is genuinely stuck"
            )
        if result.raw_stdout_bytes > self.stdout_blowup_bytes:
            hints.append(
                f"command produced {result.raw_stdout_bytes:,} bytes of stdout — narrow the search, "
                "exclude large logs, or slice/aggregate instead of dumping full output"
            )
        failed = result.timed_out or (result.exit_code is not None and result.exit_code != 0)
        if failed and self._prev_failed and result.normalized_cmd and result.normalized_cmd == self._prev_cmd:
            hints.append(
                "repeated identical failing command — inspect stderr and change flags, environment, or state before retrying"
            )
        if self._cum_sleep_ms >= self.sleep_abuse_ms:
            hints.append(
                f"accumulated {self._cum_sleep_ms / 1000.0:.1f}s in sleep — use short readiness probes or check logs/status instead of long sleeps"
            )
        if live_bg_pids > 0 and not result.timed_out and ("kill" not in result.command):
            # Only advise gently if background processes remain alive across commands
            if len(self._emitted) == 0 and self._prev_cmd:
                hints.append(
                    f"{live_bg_pids} background process(es) currently running — remember to stop them before finishing"
                )

        self._prev_cmd = result.normalized_cmd
        self._prev_failed = failed

        if not hints:
            return None
        note = "[tool-guard advise: " + "; ".join(hints) + "]"
        self._emitted.append(note)
        return note
