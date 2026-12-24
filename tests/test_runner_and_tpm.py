from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from agent_tool_sense.config import ModelSpec, ProviderSpec, load_models
from agent_tool_sense.plan import build_plan
from agent_tool_sense.providers import InfraThrottleError, ProviderTurn, ToolCall
from agent_tool_sense.runner import AimdThrottlePool, run_experiment
from agent_tool_sense.store import TraceStore

ROOT = Path(__file__).resolve().parents[1]


class RunnerAndTpmTests(unittest.TestCase):
    def test_interleaved_repeat_major_paired_plan_and_sharding(self) -> None:
        trials = build_plan(ROOT, "2026-12-l5-paired")
        self.assertEqual(len(trials), 6400)
        # First two trials must be paired (bare, guided) for same repeat/scenario/model/seed!
        self.assertEqual(trials[0].repeat, 0)
        self.assertEqual(trials[1].repeat, 0)
        self.assertEqual(trials[0].scenario_id, trials[1].scenario_id)
        self.assertEqual(trials[0].model_id, trials[1].model_id)
        self.assertEqual(trials[0].trial_seed, trials[1].trial_seed)
        self.assertEqual((trials[0].arm_id, trials[1].arm_id), ("bare", "guided"))
        # Shards partition cleanly with zero overlap
        s0 = build_plan(ROOT, "2026-12-l5-paired", shard="0/2")
        s1 = build_plan(ROOT, "2026-12-l5-paired", shard="1/2")
        self.assertEqual(len(s0) + len(s1), 6400)
        self.assertEqual(len({t.trial_id for t in s0} & {t.trial_id for t in s1}), 0)

    def test_aimd_throttle_halves_concurrency_and_isolates_circuit_breaker(self) -> None:
        now = [100.0]
        slept = []
        provs = {
            "p1": ProviderSpec("p1", "fake", "A", "B", max_concurrency=4, rpm_soft_cap=100, tpm_soft_cap=100000),
        }
        mods = {
            "m_bad": ModelSpec("m_bad", "p1", "bad", "L", "Bad", max_concurrency=4),
            "m_good": ModelSpec("m_good", "p1", "good", "L", "Good", max_concurrency=4),
        }
        pool = AimdThrottlePool(
            provs,
            mods,
            circuit_threshold=3,
            circuit_cooldown_s=60.0,
            base_backoff_s=10.0,
            sleep_fn=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)),
            clock_fn=lambda: now[0],
        )
        # 1 throttle halves cur_limit from 4 -> 2
        pool.acquire("p1", "m_bad")
        pool.release_failure("p1", "m_bad", 1, is_throttle=True, retry_after_s=5.0)
        self.assertEqual(pool.snapshot()["m_bad"]["cur_limit"], 2)
        self.assertFalse(pool.is_circuit_open("m_bad"))

        # 2 more failures trip circuit breaker ONLY for m_bad, not m_good
        for att in (2, 3):
            pool.acquire("p1", "m_bad")
            pool.release_failure("p1", "m_bad", att, is_throttle=True, retry_after_s=2.0)
        self.assertTrue(pool.is_circuit_open("m_bad"))
        self.assertFalse(pool.is_circuit_open("m_good"))
        # m_good still acquires immediately without blocking
        pool.acquire("p1", "m_good")
        pool.release_success("p1", "m_good", 500)

    def test_resumable_runner_advise_injection_and_infra_retry_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for sub in ("config", "prompts", "tasks", "experiments", "protocols", "releases"):
                shutil.copytree(ROOT / sub, tmp / sub)

            call_counts: dict[str, int] = {"n": 0}
            saw_advise: list[str] = []

            def fake_responder(model, system_prompt, history, tool_schema):
                call_counts["n"] += 1
                # Inject a synthetic 429 on very first API call to verify transparent infra retry
                if call_counts["n"] == 1:
                    raise InfraThrottleError("429 simulated", status_code=429, retry_after_s=0.01)
                tool_results = [h for h in history if h["kind"] == "tool_result"]
                for tr in tool_results:
                    if "[tool-guard advise:" in tr["content"]:
                        saw_advise.append(tr["content"])
                if len(tool_results) == 0:
                    # Turn 1: trigger missing-env failure on rec_missing_env
                    return ProviderTurn(
                        "",
                        (ToolCall("c1", "run_shell", {"command": "python3 migrate.py"}),),
                        input_tokens=100,
                        output_tokens=20,
                        thinking_tokens=None,
                        latency_ms=10,
                    )
                if len(tool_results) == 1:
                    # Turn 2: on guided arm repeat once to verify advise; on bare solve immediately
                    if "Operational rules:" in tool_schema["description"] and not saw_advise:
                        return ProviderTurn(
                            "",
                            (ToolCall("c2", "run_shell", {"command": "python3 migrate.py"}),),
                            input_tokens=120,
                            output_tokens=20,
                            thinking_tokens=50,
                            latency_ms=10,
                        )
                    return ProviderTurn(
                        "",
                        (ToolCall("c2", "run_shell", {"command": "APP_SCHEMA_MODE=strict python3 migrate.py"}),),
                        input_tokens=120,
                        output_tokens=20,
                        thinking_tokens=None,
                        latency_ms=10,
                    )
                if len(tool_results) == 2 and "Operational rules:" in tool_schema["description"]:
                    return ProviderTurn(
                        "",
                        (ToolCall("c3", "run_shell", {"command": "APP_SCHEMA_MODE=strict python3 migrate.py"}),),
                        input_tokens=130,
                        output_tokens=20,
                        thinking_tokens=40,
                        latency_ms=10,
                    )
                return ProviderTurn("Done", (), input_tokens=140, output_tokens=10, thinking_tokens=None, latency_ms=5)

            # Run 1 trial first, then resume for remaining 1 trial
            s1 = run_experiment(
                tmp,
                "2026-12-stage0",
                only_models={"deepseek-v4-1-flash"},
                only_scenarios={"rec_missing_env"},
                max_trials=1,
                fake_responder=fake_responder,
                progress_every=0,
            )
            self.assertEqual(s1.completed, 1)
            self.assertEqual(s1.clean_touch_count, 1)

            s2 = run_experiment(
                tmp,
                "2026-12-stage0",
                only_models={"deepseek-v4-1-flash"},
                only_scenarios={"rec_missing_env"},
                fake_responder=fake_responder,
                progress_every=0,
            )
            self.assertEqual(s2.skipped_completed, 1)
            self.assertEqual(s2.completed, 1)
            self.assertTrue(len(saw_advise) >= 1, "Arm B should inject [tool-guard advise: ...] on repeat failure")

            # Verify stored traces: bare has infra_retries==1 yet clean_touch==True (infra isolated!)
            recs = list(TraceStore(tmp, "2026-12-stage0").iter_latest_records())
            self.assertEqual(len(recs), 2)
            by_arm = {r["arm_id"]: r for r in recs}
            self.assertEqual(by_arm["bare"]["infra_retries"], 1)
            self.assertTrue(by_arm["bare"]["grade"]["clean_touch"])
            self.assertIsNone(by_arm["bare"]["metrics"]["thinking_tokens"])
            self.assertEqual(by_arm["guided"]["metrics"]["thinking_tokens"], 90)


if __name__ == "__main__":
    unittest.main()
