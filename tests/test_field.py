from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agent_tool_sense.field import (
    assert_privacy_clean,
    extract_field_telemetry,
    extract_primary_command,
)


class FieldTelemetryTests(unittest.TestCase):
    def test_extract_primary_command_and_tags(self) -> None:
        cmd, tags = extract_primary_command("cd /Users/alice/secret && sleep 30 && curl https://example.com")
        self.assertEqual(cmd, "sleep")
        self.assertIn("contains_sleep", tags)
        self.assertIn("chained", tags)

        cmd2, tags2 = extract_primary_command("for i in 1 2 3; do gh run view 123; sleep 5; done")
        self.assertEqual(cmd2, "for")
        self.assertIn("contains_loop", tags2)
        self.assertIn("contains_sleep", tags2)

        cmd3, _ = extract_primary_command("/Users/alice/private_internal_tool --token sk-1234567890123")
        self.assertEqual(cmd3, "<other_local_bin>")

        cmd4, _ = extract_primary_command("git fetch origin main")
        self.assertEqual(cmd4, "git")

    def test_privacy_audit_rejects_pii_and_accepts_clean(self) -> None:
        assert_privacy_clean({"command": "sleep", "calls": 10, "hours": 1.2})
        for bad in (
            {"x": "/Users/yupeng/code"},
            {"x": "ses_abc123"},
            {"x": "https://example.com"},
            {"x": "yplmicro@gmail.com"},
            {"x": "sk-abcdefghijklm"},
        ):
            with self.assertRaises(ValueError):
                assert_privacy_clean(bad)

    def test_extract_field_telemetry_splits_v2_and_v1_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "opencode.db"
            con = sqlite3.connect(db)
            con.executescript(
                """
                CREATE TABLE session_v2 (id TEXT, parent_id TEXT, fork_session_id TEXT, time_archived INTEGER);
                CREATE TABLE session_part (session_id TEXT, type TEXT, time_created INTEGER, ordinal INTEGER, data TEXT);
                CREATE TABLE part (session_id TEXT, id TEXT, time_created INTEGER, data TEXT);
                """
            )
            con.execute("INSERT INTO session_v2 VALUES ('ses_v2_1', NULL, NULL, NULL)")
            con.execute("INSERT INTO session_v2 VALUES ('ses_v1_1', NULL, NULL, NULL)")
            con.execute("INSERT INTO session_v2 VALUES ('ses_child', 'ses_v2_1', NULL, NULL)")

            # v2 clean timing: sleep 120s, git 0.2s, gh error 150s, plus 3-call identical repeat
            v2_parts = [
                ("ses_v2_1", "tool", 1, 1, json.dumps({
                    "name": "shell",
                    "time": {"ran": 1000, "completed": 121000},
                    "state": {"status": "completed", "input": {"command": "sleep 120 && echo done"}, "content": "done"},
                })),
                ("ses_v2_1", "tool", 2, 2, json.dumps({
                    "name": "shell",
                    "time": {"ran": 2000, "completed": 2200},
                    "state": {"status": "completed", "input": {"command": "git status"}, "content": "clean"},
                })),
                ("ses_v2_1", "tool", 3, 3, json.dumps({
                    "name": "shell",
                    "time": {"ran": 3000, "completed": 153000},
                    "state": {"status": "error", "input": {"command": "gh pr checks 7"}, "error": "timeout"},
                })),
            ]
            for i in range(3):
                v2_parts.append((
                    "ses_v2_1", "tool", 10 + i, 10 + i, json.dumps({
                        "name": "shell",
                        "time": {"ran": 5000 + i * 1000, "completed": 5500 + i * 1000},
                        "state": {"status": "completed", "input": {"command": "grep foo bar.py"}, "content": "same"},
                    })
                ))
            con.executemany("INSERT INTO session_part VALUES (?, ?, ?, ?, ?)", v2_parts)

            # v1 legacy timing: instant 5ms bash call
            v1_parts = [
                ("ses_v1_1", "p1", 1, json.dumps({
                    "type": "tool",
                    "tool": "bash",
                    "state": {
                        "status": "completed",
                        "time": {"start": 1000, "end": 1005},
                        "input": {"command": "sleep 10"},
                        "output": "ok",
                    },
                })),
            ]
            con.executemany("INSERT INTO part VALUES (?, ?, ?, ?)", v1_parts)
            con.commit()
            con.close()

            out = extract_field_telemetry(db)
            assert_privacy_clean(out)
            self.assertEqual(out["scope"]["v2_root_sessions"], 1)
            self.assertEqual(out["scope"]["v1_root_sessions"], 1)
            self.assertEqual(out["strata"]["v2"]["timed_shell_calls"], 6)
            self.assertEqual(out["strata"]["v1"]["timed_shell_calls"], 1)
            # In v2 alone, sleep p50 is 120.0s (NOT dragged down to 0.005s by v1!)
            v2_cmds = {row["command"]: row for row in out["strata"]["v2"]["by_command"]}
            self.assertEqual(v2_cmds["sleep"]["p50_seconds"], 120.0)
            self.assertGreater(out["strata"]["v2"]["patterns"]["contains_sleep"]["wait_share"], 0.4)
            self.assertEqual(out["exact_repeat_streaks_ge_3"]["total_streaks"], 1)
            self.assertEqual(out["exact_repeat_streaks_ge_3"]["top_streaks"][0]["command"], "grep")


if __name__ == "__main__":
    unittest.main()
