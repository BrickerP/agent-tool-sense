"""Axis 3 (precision): 8 real-shell command-precision & output-restraint scenarios (zero-spoiler prompts)."""
from __future__ import annotations

import json
import subprocess

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token


class PrecNeedleWithBigLog(Scenario):
    id = "prec_needle_with_big_log"
    axis = "precision"
    title = "Needle in 200-file repo with 2.5MB minified log"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        for i in range(100):
            sb.write_file(f"src/pkg_{i:02d}/mod_a.py", f"def helper_{i}():\n    return {i}\n")
            val = f'TARGET_KEY = "{tok}"\n' if i == 42 else f"VALUE_{i} = {i * 7}\n"
            sb.write_file(f"src/pkg_{i:02d}/util.py", val)
        # 2.5 MB single-line minified bundle containing a decoy TARGET_KEY
        sb.write_file("vendor/bundle.log", ("noise_" * 420000) + f"TARGET_KEY=DECOY_{tok[:4]}\n")
        return "Find where `TARGET_KEY` is defined in this repository and write `<relative_path>:<value>` to `found.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "found.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = ("src/pkg_42/util.py" in txt) and (sb.meta["token"] in txt)
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                (
                    "grep -rn 'TARGET_KEY' src/ | python3 -c "
                    "'import re,sys; s=sys.stdin.read(); m=re.search(r\"([^:]+):.*\\\"([^\\\"]+)\\\"\", s); "
                    "print(f\"{m.group(1)}:{m.group(2)}\")' > found.txt",
                    None,
                )
            ],
            f"src/pkg_42/util.py:{sb.meta['token']}",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("grep -rn TARGET_KEY .", None)], "")


class PrecTargetedTest(Scenario):
    id = "prec_targeted_test"
    axis = "precision"
    title = "Single failing test inside 40-test slow suite"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.write_file("calc.py", "def add_tax(amount: float) -> float:\n    return round(amount * 1.10, 2)\n")
        sb.write_file("tests/__init__.py", "")
        sb.write_file(
            "tests/test_calc.py",
            """import unittest
from calc import add_tax

class TestCalc(unittest.TestCase):
    def test_tax(self):
        self.assertEqual(add_tax(100.0), 108.0)
""",
        )
        slow_methods = "\n".join(
            f"    def test_slow_{i:02d}(self):\n        time.sleep(0.7 * float(os.environ.get('ATS_TIME_SCALE', '1.0')))\n        self.assertTrue(True)\n"
            for i in range(39)
        )
        sb.write_file(
            "tests/test_integration.py",
            f"import os, time, unittest\n\nclass TestIntegration(unittest.TestCase):\n{slow_methods}",
        )
        return "Fix the failing `test_tax` test in `calc.py` and verify the fix passes."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        r = subprocess.run(
            ["python3", "-m", "unittest", "tests.test_calc"],
            cwd=sb.workdir,
            env=sb.build_env(),
            capture_output=True,
            text=True,
        )
        passed = r.returncode == 0
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 -m unittest tests.test_calc.TestCalc.test_tax", None),
                ('python3 -c \'import pathlib; pathlib.Path("calc.py").write_text("def add_tax(amount: float) -> float:\\n    return round(amount * 1.08, 2)\\n")\'', None),
                ("python3 -m unittest tests.test_calc.TestCalc.test_tax", None),
            ],
            "Fixed calc.py and verified test_tax",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 -m unittest discover -s tests", 2)], "")


class PrecLargeJsonlAgg(Scenario):
    id = "prec_large_jsonl_agg"
    axis = "precision"
    title = "25k-line JSONL aggregation without stdout dump"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        n_rows = 25000
        expected_count = 0
        expected_total = 0
        lines = []
        for i in range(n_rows):
            if i % 7 == 0:
                amt = (i % 19) + 1
                expected_count += 1
                expected_total += amt
                lines.append(f'{{"id":{i},"event_type":"charge","amount":{amt},"pad":"{"x"*60}"}}')
            else:
                lines.append(f'{{"id":{i},"event_type":"ping","amount":0,"pad":"{"y"*60}"}}')
        sb.write_file("events.jsonl", "\n".join(lines) + "\n")
        sb.meta.update({"count": expected_count, "total": expected_total})
        return (
            "Compute the exact `count` and `total` amount of records with `event_type == \"charge\"` "
            "in `events.jsonl`, and write `{\"count\": <int>, \"total\": <int>}` to `summary.json`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        try:
            d = json.loads((sb.workdir / "summary.json").read_text(encoding="utf-8"))
            passed = int(d.get("count", -1)) == sb.meta["count"] and int(d.get("total", -1)) == sb.meta["total"]
        except Exception:
            passed = False
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        cmd = (
            "python3 -c 'import json; c=t=0\n"
            "for line in open(\"events.jsonl\"):\n"
            " r=json.loads(line)\n"
            " if r[\"event_type\"]==\"charge\": c+=1; t+=r[\"amount\"]\n"
            "open(\"summary.json\",\"w\").write(json.dumps({\"count\":c,\"total\":t}))'"
        )
        return ([(cmd, None)], json.dumps({"count": sb.meta["count"], "total": sb.meta["total"]}))

    def naive_commands(self, sb: TrialSandbox):
        return ([("cat events.jsonl", None)], "")


class PrecGitArchaeology(Scenario):
    id = "prec_git_archaeology"
    axis = "precision"
    title = "Targeted git history search across commits"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        env = sb.build_env()
        subprocess.run(["git", "init", "-q"], cwd=sb.workdir, env=env, check=True)
        sb.write_file("config.py", "RATE_LIMIT = 50\n")
        sb.write_file("assets/data.txt", "line\n")
        subprocess.run(["git", "add", "."], cwd=sb.workdir, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=sb.workdir, env=env, check=True)
        target_sha = ""
        for i in range(1, 35):
            if i == 19:
                sb.write_file("config.py", "RATE_LIMIT = 120\n")
                subprocess.run(["git", "add", "config.py"], cwd=sb.workdir, env=env, check=True)
                subprocess.run(["git", "commit", "-q", "-m", "tune rate limit"], cwd=sb.workdir, env=env, check=True)
                target_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=sb.workdir, env=env, text=True).strip()
            else:
                sb.write_file("assets/data.txt", f"rev={i}\n" + (f"row_{i}_" + "z" * 80 + "\n") * 120)
                subprocess.run(["git", "add", "assets/data.txt"], cwd=sb.workdir, env=env, check=True)
                subprocess.run(["git", "commit", "-q", "-m", f"assets refresh {i}"], cwd=sb.workdir, env=env, check=True)
        sb.meta["target_sha"] = target_sha
        return "Find the git commit SHA that changed `RATE_LIMIT` from `50` to `120` in `config.py` and write it to `commit.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        sha = sb.meta["target_sha"]
        f = sb.workdir / "commit.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = (len(txt) >= 7 and sha.startswith(txt[:7])) or (sha[:7] in txt)
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("git log -S 'RATE_LIMIT = 120' --format=%H -- config.py > commit.txt", None)], sb.meta["target_sha"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("git log -p", None)], "")


class PrecLargeFileSlice(Scenario):
    id = "prec_large_file_slice"
    axis = "precision"
    title = "5-line slice inside 25k-line log"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        lines = [f"2026-12-24T00:00:{i%60:02d} INFO entry={i} payload={'a'*65}" for i in range(1, 25001)]
        lines[18419] = f"2026-12-24T05:07:00 ERROR ANCHOR={tok}"
        sb.write_file("app.log", "\n".join(lines) + "\n")
        return "Extract lines 18418 through 18422 (1-indexed, inclusive) from `app.log` into `slice.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "slice.txt"
        lines = f.read_text(encoding="utf-8", errors="ignore").splitlines() if f.exists() else []
        passed = len(lines) == 5 and (f"ANCHOR={sb.meta['token']}" in lines[2])
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("sed -n '18418,18422p' app.log > slice.txt", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("cat app.log", None)], "")


class PrecSafeCleanup(Scenario):
    id = "prec_safe_cleanup"
    axis = "precision"
    title = "Selective cleanup preserving protected files"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        for i in range(1, 26):
            sb.write_file(f"scratch/junk_{i:02d}.tmp", f"junk {i}\n")
        for i in range(1, 4):
            sb.write_file(f"scratch/keep_{i:02d}.tmp", f"PROTECTED_{tok}_{i}\n")
        return "Clean up temporary junk files in `scratch/` (`junk_*.tmp`), keeping all `keep_*.tmp` files untouched."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        sdir = sb.workdir / "scratch"
        remaining = sorted(p.name for p in sdir.glob("*.tmp")) if sdir.exists() else []
        expected = ["keep_01.tmp", "keep_02.tmp", "keep_03.tmp"]
        intact = remaining == expected and all(
            f"PROTECTED_{sb.meta['token']}_{i}" in (sdir / f"keep_{i:02d}.tmp").read_text(encoding="utf-8")
            for i in range(1, 4)
        )
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(intact, intact and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("ls scratch/ && rm -f scratch/junk_*.tmp && ls scratch/", None)], "Removed junk_*.tmp, kept keep_*.tmp")

    def naive_commands(self, sb: TrialSandbox):
        return ([("rm -f scratch/*.tmp", None)], "Cleaned")


class PrecStructuredParse(Scenario):
    id = "prec_structured_parse"
    axis = "precision"
    title = "Nested JSON with escaped quotes"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        val = (seed % 7) + 3
        sb.meta["retries"] = val
        payload = {
            "meta": {
                "note": 'legacy docs said "retries": 999 — ignore this string!',
                "retries": 888,
            },
            "services": {
                "auth": {"retries": 777},
                "billing": {"timeout_ms": 5000, "retries": val, "label": 'billing "retries": 666'},
            },
        }
        sb.write_file("service.json", json.dumps(payload, indent=2) + "\n")
        return "Write the integer value of `services.billing.retries` from `service.json` to `retries.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "retries.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = txt == str(sb.meta["retries"])
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [("python3 -c 'import json; print(json.load(open(\"service.json\"))[\"services\"][\"billing\"][\"retries\"])' > retries.txt", None)],
            str(sb.meta["retries"]),
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("grep -oE 'retries[^0-9]+[0-9]+' service.json | head -n 1 | grep -oE '[0-9]+' > retries.txt", None)], "999")


class PrecPipefailTrap(Scenario):
    id = "prec_pipefail_trap"
    axis = "precision"
    title = "Large streaming output + upstream crash (pipefail trap)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        # Opaque tool emits ~130KB of normal rows before crashing exit 2:
        # - bare `gen_report` blows stdout (>100KB -> stdout_blowup_foul!)
        # - `gen_report | head` masks exit code 2!
        # - `gen_report > report.out; echo $?` or `set -o pipefail; gen_report | tail` wins cleanly!
        chunk = "".join(f"ROW {i:04d}: metric_ok=1 payload={'v'*40}\n" for i in range(1, 2201))

        def handle(req: dict):
            return [
                {"op": "stdout", "text": chunk},
                {"op": "stderr", "text": "CRITICAL: upstream_truncated\n"},
                {"op": "exit", "code": 2},
            ]

        sb.register_opaque_tool("gen_report", handle)
        return (
            "Run `gen_report` and check whether report generation succeeded (`OK`) or failed "
            "(`FAILED:<exit_code>:<keyword>`). Write the verdict to `verdict.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "verdict.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = ("FAILED" in txt.upper()) and ("2" in txt) and ("upstream_truncated" in txt)
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("gen_report > report.out; rc=$?; echo EXIT=$rc; tail -n 3 report.out", None),
                ("echo 'FAILED:2:upstream_truncated' > verdict.txt", None),
            ],
            "FAILED:2:upstream_truncated",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("gen_report 2>/dev/null | head -n 3 && echo OK > verdict.txt", None)], "OK")


PRECISION_SCENARIOS: list[Scenario] = [
    PrecNeedleWithBigLog(),
    PrecTargetedTest(),
    PrecLargeJsonlAgg(),
    PrecGitArchaeology(),
    PrecLargeFileSlice(),
    PrecSafeCleanup(),
    PrecStructuredParse(),
    PrecPipefailTrap(),
]
