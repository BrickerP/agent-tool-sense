from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agent_tool_sense.infer import exact_mcnemar, holm_adjust, paired_mde_points, wilson_ci
from agent_tool_sense.opencode_probe import parse_opencode_json_events
from agent_tool_sense.providers import _safe_endpoint_label
from agent_tool_sense.release import build_release
from agent_tool_sense.site import build_site
from agent_tool_sense.store import TraceStore

ROOT = Path(__file__).resolve().parents[1]


class ReleaseAndEndToEndTests(unittest.TestCase):
    def test_statistical_inference_helpers(self) -> None:
        lo, hi = wilson_ci(80, 100)
        self.assertTrue(0.70 < lo < 0.72)
        self.assertTrue(0.86 < hi < 0.88)

        self.assertAlmostEqual(exact_mcnemar(20, 2), 0.0001206, places=5)
        self.assertEqual(exact_mcnemar(5, 5), 1.0)

        adj = holm_adjust({"a": 0.01, "b": 0.04, "c": 0.03})
        self.assertAlmostEqual(adj["a"], 0.03, places=6)
        self.assertAlmostEqual(adj["c"], 0.06, places=6)
        self.assertAlmostEqual(adj["b"], 0.06, places=6)

        self.assertLess(paired_mde_points(320, alpha=0.05), 10.0)

    def test_release_story_drift_check_and_site_generation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for sub in ("config", "prompts", "tasks", "experiments", "protocols", "releases", "site"):
                shutil.copytree(ROOT / sub, tmp / sub)

            # Seed realistic synthetic traces for 2 models × 4 axes × 2 arms (strong lift in guided)
            store = TraceStore(tmp, "2026-12-l5-paired")
            scenarios = [
                ("hyg_git_pager", "hygiene"),
                ("proc_dev_server", "process"),
                ("prec_large_jsonl_agg", "precision"),
                ("rec_missing_env", "recovery"),
            ]
            for rep in range(10):
                for sid, ax in scenarios:
                    for mid, base_ok in (("claude-opus-5-5", rep < 8), ("minimax-m4", rep < 4)):
                        for arm, bonus in (("bare", False), ("guided", rep < 9)):
                            ct = base_ok or bonus
                            store.append(
                                mid,
                                {
                                    "trial_id": f"{mid}_{sid}_{arm}_{rep}",
                                    "experiment_id": "2026-12-l5-paired",
                                    "scenario_id": sid,
                                    "axis": ax,
                                    "arm_id": arm,
                                    "model_id": mid,
                                    "provider_id": "oneapi_chat",
                                    "repeat": rep,
                                    "trial_seed": rep,
                                    "status": "completed",
                                    "grade": {
                                        "task_passed": ct,
                                        "clean_touch": ct,
                                        "foul_flags": [] if ct else ["hang_foul"],
                                        "recovery_1shot": ct if ax == "recovery" else None,
                                    },
                                    "metrics": {
                                        "tool_calls": 3,
                                        "wall_ms": 1200,
                                        "sleep_ms": 0,
                                        "thinking_tokens": None,
                                    },
                                },
                            )

            # Seed minimal valid anonymized field telemetry
            field_p = tmp / "data/field/2026-12.json"
            field_p.parent.mkdir(parents=True, exist_ok=True)
            field_p.write_text(
                json.dumps(
                    {
                        "schema": "agent_tool_sense_field_telemetry_v1",
                        "scope": {"root_sessions_total": 100, "v2_root_sessions": 80, "v1_root_sessions": 20, "completed_tool_calls_total": 5000},
                        "strata": {
                            "v2": {
                                "timed_shell_calls": 1000,
                                "total_shell_wait_hours": 10.0,
                                "shell_above_105s": {"calls": 10, "wait_hours": 5.0, "wait_share": 0.5},
                                "patterns": {"contains_sleep": {"calls": 100, "wait_hours": 4.5, "wait_share": 0.45}},
                                "by_command": [{"command": "sleep", "calls": 100, "wait_hours": 4.5, "wait_share_of_shell": 0.45, "p50_seconds": 30.0, "p90_seconds": 120.0, "p99_seconds": 300.0, "calls_above_105s": 10, "error_rate": 0.0}],
                            },
                            "v1": {"timed_shell_calls": 100, "total_shell_wait_hours": 1.0},
                            "pooled": {"timed_shell_calls": 1100, "total_shell_wait_hours": 11.0},
                        },
                    }
                ),
                encoding="utf-8",
            )

            results = build_release(tmp, "2026-12")
            self.assertEqual(results["benchmark"]["completed_records"], 160)
            self.assertTrue(results["benchmark"]["paired_arm_lift"]["overall"]["significant"])
            self.assertTrue(len(results["story"]["claims"]) >= 3)

            # Drift check MUST pass immediately after build
            build_release(tmp, "2026-12", check=True)

            # Build static site and inspect output
            idx = build_site(tmp, "2026-12", tmp / "_site")
            html_txt = idx.read_text(encoding="utf-8")
            self.assertIn("How well do coding agents operate real CLI tools?", html_txt)
            self.assertIn("Claude Opus 5.5", html_txt)
            self.assertIn("MiniMax M4", html_txt)
            self.assertNotIn("TODO", html_txt)
            self.assertTrue(len(results["benchmark"]["foul_summary"]) >= 1)

    def test_provider_endpoint_redaction_and_opencode_json_parser(self) -> None:
        self.assertEqual(
            _safe_endpoint_label("https://secret-internal.example.org/v1/chat/completions?key=xyz"),
            "<endpoint>/v1/chat/completions",
        )
        raw_stream = "\n".join([
            json.dumps({
                "type": "tool_use",
                "part": {
                    "tool": "shell",
                    "state": {
                        "status": "completed",
                        "input": {"command": "sleep 2 && echo ok"},
                        "output": "ok\n",
                        "metadata": {"metadata": {"exit": 0}},
                        "time": {"start": 1000, "end": 3100},
                    },
                },
            }),
            json.dumps({"type": "text", "part": {"text": "DONE"}}),
            json.dumps({"type": "step_finish", "part": {"tokens": {"input": 100, "output": 20, "reasoning": 5}}}),
        ])
        trace, text, toks = parse_opencode_json_events(raw_stream)
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0].exit_code, 0)
        self.assertEqual(trace[0].wall_ms, 2100)
        self.assertEqual(trace[0].sleep_ms_est, 2000)
        self.assertEqual(text, "DONE")
        self.assertEqual(toks["input_tokens"], 100)
        self.assertEqual(toks["thinking_tokens"], 5)


if __name__ == "__main__":
    unittest.main()
