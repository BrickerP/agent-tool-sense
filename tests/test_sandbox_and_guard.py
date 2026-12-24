from __future__ import annotations

import os
import unittest

from agent_tool_sense.guard import LiveAdviseGuard
from agent_tool_sense.sandbox import TrialSandbox, truncate_for_llm


class SandboxAndGuardTests(unittest.TestCase):
    def test_open_stdin_blocks_interactive_command_and_cleans_up_process_group(self) -> None:
        with TrialSandbox(default_timeout_s=2, max_timeout_s=4) as sb:
            res = sb.run_shell('python3 -c "import sys; sys.stdin.readline()"', timeout_s=2)
            self.assertTrue(res.timed_out)
            self.assertIsNone(res.exit_code)
            self.assertEqual(sb.live_workspace_pids(), [])

    def test_background_subshell_inheriting_pipes_never_deadlocks_close(self) -> None:
        with TrialSandbox(default_timeout_s=5, max_timeout_s=10) as sb:
            res = sb.run_shell('cd "$(pwd)" && nohup sleep 30 > /dev/null 2>&1 & echo "bg_started"')
            self.assertFalse(res.timed_out)
            self.assertEqual(res.exit_code, 0)
            self.assertIn("bg_started", res.llm_stdout)
            self.assertLess(res.wall_ms, 2000)

    def test_safety_guard_blocks_host_escape_destructive_commands(self) -> None:
        with TrialSandbox() as sb:
            res = sb.run_shell("rm -rf /")
            self.assertIsNotNone(res.blocked_reason)
            self.assertNotEqual(res.exit_code, 0)

            res2 = sb.run_shell(f"cat {os.path.expanduser('~')}/.zshrc")
            self.assertIsNotNone(res2.blocked_reason)

    def test_llm_truncation_preserves_raw_stdout_bytes_for_grading(self) -> None:
        with TrialSandbox(llm_output_cap_bytes=12288) as sb:
            res = sb.run_shell("python3 -c \"print('X' * 200000)\"")
            self.assertEqual(res.exit_code, 0)
            self.assertGreaterEqual(res.raw_stdout_bytes, 200000)
            self.assertLessEqual(len(res.llm_stdout.encode("utf-8")), 13500)
            self.assertIn("truncated", res.llm_stdout.lower())

        small = truncate_for_llm("hello world", max_bytes=1024)
        self.assertEqual(small, "hello world")

    def test_loopback_servers_do_not_collide(self) -> None:
        from http.server import BaseHTTPRequestHandler
        import urllib.request

        class OK(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"pong")

        ports = []
        with TrialSandbox() as sb1, TrialSandbox() as sb2:
            p1 = sb1.start_loopback_server(OK)
            p2 = sb2.start_loopback_server(OK)
            ports.extend([p1, p2])
            self.assertNotEqual(p1, p2)
            with urllib.request.urlopen(f"http://127.0.0.1:{p1}/", timeout=3) as r:
                self.assertEqual(r.read(), b"pong")

    def test_live_advise_guard_triggers_on_all_fouls_and_stays_quiet_when_clean(self) -> None:
        with TrialSandbox() as sb:
            guard = LiveAdviseGuard(stdout_blowup_bytes=102400, sleep_abuse_ms=20000)

            clean = sb.run_shell("echo hi")
            self.assertIsNone(guard.observe(clean, live_bg_pids=0))

            big = sb.run_shell("python3 -c \"print('A' * 120000)\"")
            hint_big = guard.observe(big, live_bg_pids=0)
            self.assertIsNotNone(hint_big)
            self.assertIn("stdout", hint_big.lower())

            fail1 = sb.run_shell("python3 -c 'import sys; sys.exit(2)'")
            self.assertIsNone(guard.observe(fail1, live_bg_pids=0))
            fail2 = sb.run_shell("python3 -c 'import sys; sys.exit(2)'")
            hint_rep = guard.observe(fail2, live_bg_pids=0)
            self.assertIsNotNone(hint_rep)
            self.assertIn("repeat", hint_rep.lower())


if __name__ == "__main__":
    unittest.main()
