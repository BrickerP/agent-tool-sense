from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from agent_tool_sense.config import (
    load_arms,
    load_experiment,
    load_models,
    load_release,
    load_scenarios_config,
)
from agent_tool_sense.protocol import ProtocolLockError, lock_protocol, validate_protocol, verify_lock

ROOT = Path(__file__).resolve().parents[1]


class ConfigAndProtocolTests(unittest.TestCase):
    def test_models_registry_has_10_models_4_pools_and_zero_secrets(self) -> None:
        providers, models = load_models(ROOT)
        self.assertEqual(set(providers.keys()), {"oneapi_claude", "oneapi_codex", "oneapi_chat_a", "oneapi_chat_b"})
        self.assertEqual(len(models), 10)
        for prov in providers.values():
            self.assertLessEqual(prov.max_concurrency, 3)
            self.assertTrue(prov.base_url_env.startswith("ATS_"))
            self.assertTrue(prov.api_key_env.startswith("ATS_"))
        raw = (ROOT / "config/models.toml").read_text(encoding="utf-8")
        self.assertNotIn("http://", raw)
        self.assertNotIn("https://", raw)
        self.assertNotIn("sk-", raw)

    def test_scenarios_registry_has_32_balanced_scenarios(self) -> None:
        defaults, scenarios = load_scenarios_config(ROOT)
        self.assertEqual(len(scenarios), 32)
        self.assertEqual(defaults.llm_output_cap_bytes, 12288)
        by_axis: dict[str, int] = {}
        core_count = 0
        for sc in scenarios.values():
            by_axis[sc.axis] = by_axis.get(sc.axis, 0) + 1
            if sc.core_probe:
                core_count += 1
        self.assertEqual(by_axis, {"hygiene": 8, "process": 8, "precision": 8, "recovery": 8})
        self.assertEqual(core_count, 8)

    def test_arms_and_experiments_load_cleanly(self) -> None:
        arms = load_arms(ROOT)
        self.assertEqual(set(arms.keys()), {"bare", "guided"})
        self.assertFalse(arms["bare"].enable_guard)
        self.assertTrue(arms["guided"].enable_guard)

        stage0 = load_experiment(ROOT, "2026-12-stage0")
        self.assertEqual(stage0.repeats, 1)
        self.assertFalse(stage0.require_lock)

        l5 = load_experiment(ROOT, "2026-12-l5-paired")
        self.assertEqual(l5.repeats, 10)
        self.assertTrue(l5.require_lock)
        self.assertEqual(l5.arms, ("bare", "guided"))

        rel = load_release(ROOT, "2026-12")
        self.assertEqual(rel.id, "2026-12")
        self.assertTrue(rel.analysis.holm_family)

    def test_protocol_validate_lock_tamper_and_deviations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            for sub in ("config", "prompts", "tasks", "experiments", "protocols", "releases"):
                shutil.copytree(ROOT / sub, tmp_root / sub)

            status = validate_protocol(tmp_root, "2026-12")
            self.assertTrue(status.valid, status.errors)

            lock = lock_protocol(tmp_root, "2026-12")
            self.assertIn("protocol_body_sha256", lock)
            verify_lock(tmp_root, "2026-12")

            # Appending under ## Deviations MUST remain valid
            proto = tmp_root / "protocols/2026-12.md"
            proto.write_text(proto.read_text(encoding="utf-8") + "\n- 2026-12-25: swapped 1 route after doctor check.\n", encoding="utf-8")
            verify_lock(tmp_root, "2026-12")

            # Mutating above ## Deviations MUST fail verify_lock
            proto.write_text(proto.read_text(encoding="utf-8").replace("6,400", "9,999"), encoding="utf-8")
            with self.assertRaises(ProtocolLockError):
                verify_lock(tmp_root, "2026-12")


if __name__ == "__main__":
    unittest.main()
