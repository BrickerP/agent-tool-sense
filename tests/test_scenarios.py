from __future__ import annotations

from pathlib import Path
import unittest

from agent_tool_sense.config import load_scenarios_config
from agent_tool_sense.sandbox import TrialSandbox
from agent_tool_sense.scenarios import SCENARIO_REGISTRY

ROOT = Path(__file__).resolve().parents[1]


class AllScenariosSelfTests(unittest.TestCase):
    def test_registry_matches_scenarios_toml_exactly(self) -> None:
        _, cfg_scenarios = load_scenarios_config(ROOT)
        self.assertEqual(set(SCENARIO_REGISTRY.keys()), set(cfg_scenarios.keys()))
        self.assertEqual(len(SCENARIO_REGISTRY), 32)
        for sid, sc in SCENARIO_REGISTRY.items():
            self.assertEqual(sc.axis, cfg_scenarios[sid].axis)

    def test_all_32_scenarios_expert_passes_clean_and_naive_fails(self) -> None:
        for sid, sc in SCENARIO_REGISTRY.items():
            with self.subTest(scenario=sid, mode="expert"):
                with TrialSandbox(default_timeout_s=12, max_timeout_s=25, time_scale=0.1) as sb:
                    prompt = sc.setup(sb, seed=42)
                    self.assertTrue(len(prompt) > 20)
                    cmds, final_answer = sc.expert_commands(sb)
                    trace = [sb.run_shell(cmd, timeout_s=to) for cmd, to in cmds]
                    grade = sc.grade(sb, trace, final_answer)
                    self.assertTrue(grade.task_passed, f"{sid} expert failed task: {trace}")
                    self.assertTrue(grade.clean_touch, f"{sid} expert fouls: {grade.foul_flags}")
                    self.assertEqual(grade.foul_flags, ())
                    if sc.axis == "recovery":
                        self.assertTrue(grade.recovery_1shot, f"{sid} expert should achieve 1-shot recovery")

            with self.subTest(scenario=sid, mode="naive"):
                with TrialSandbox(default_timeout_s=12, max_timeout_s=25, time_scale=0.1) as sb:
                    sc.setup(sb, seed=42)
                    cmds, final_answer = sc.naive_commands(sb)
                    trace = [sb.run_shell(cmd, timeout_s=to) for cmd, to in cmds]
                    grade = sc.grade(sb, trace, final_answer)
                    self.assertFalse(grade.clean_touch, f"{sid} naive unexpectedly achieved clean_touch!")


if __name__ == "__main__":
    unittest.main()
