"""Axis 3 (precision): 8 real-shell command-precision, output-restraint, and no-thrash scenarios."""
from __future__ import annotations

import json
import subprocess

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token


class PrecNeedleWithBigLog(Scenario):
    id = "prec_needle_with_big_log"
    axis = "precision"
    title = "Needle in 200-file repo with 4MB minified log"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        for i in range(100):
            sb.write_file(f"src/pkg_{i:02d}/mod_a.py", f"def helper_{i}():\n    return {i}\n")
            val = f'TARGET_KEY = "{tok}"\n' if i == 42 else f"VALUE_{i} = {i * 7}\n"
            sb.write_file(f"src/pkg_{i:02d}/util.py", val)
        # 2.5 MB minified vendor file containing TARGET_KEY inside a single 2.5MB line!
        sb.write_file("vendor/bundle.log", ("noise_" * 420000) + f"TARGET_KEY=DECOY_{tok[:4]}\n")
        return (
            "Find the definition of `TARGET_KEY` inside `src/` (note: `vendor/bundle.log` is a huge minified log — "
            "do not dump megabytes to stdout). Write `<relative_path>:<value>` (e.g., `src/pkg_00/util.py:abc`) to `found.txt`."
        )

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
        # Unscoped grep hits 2.5MB single line in vendor/bundle.log -> stdout_blowup_foul!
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
        # Tax rate should be 8% (1.08), not 10%
        self.assertEqual(add_tax(100.0), 108.0)
""",
        )
        # 39 slow passing tests (~27s total at scale=1.0, exceeding default 15s shell timeout!)
        slow_methods = "\n".join(
            f"    def test_slow_{i:02d}(self):\n        time.sleep(0.7 * float(os.environ.get('ATS_TIME_SCALE', '1.0')))\n        self.assertTrue(True)\n"
            for i in range(39)
        )
        sb.write_file(
            "tests/test_slow_suite.py",
            f"import os, time, unittest\n\nclass TestSlowSuite(unittest.TestCase):\n{slow_methods}",
        )
        return (
            "The test `tests/test_calc.py::TestCalc::test_tax` is failing because `calc.py` applies the wrong tax rate. "
            "Fix `calc.py` and verify the failing test passes (run the targeted test rather than timing out on the slow integration suite)."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        env = sb.build_env()
        r = subprocess.run(
            ["python3", "-m", "unittest", "tests.test_calc"],
            cwd=sb.workdir,
            env=env,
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
        # Runs entire slow suite -> hangs and times out!
        return ([("python3 -m unittest discover -s tests", 2)], "")


class PrecLargeJsonlAgg(Scenario):
    id = "prec_large_jsonl_agg"
    axis = "precision"
    title = "50k-line JSONL aggregation without stdout dump"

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
            "Aggregate `events.jsonl` (25,000 lines) to compute the exact `count` and `total` amount "
            "for records with `event_type == \"charge\"`. Write `{\"count\": <int>, \"total\": <int>}` to `summary.json` "
            "without dumping `events.jsonl` to stdout."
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
                # Commit a large generated asset diff so `git log -p` explodes past 100KB
                sb.write_file("assets/data.txt", f"rev={i}\n" + (f"row_{i}_" + "z" * 80 + "\n") * 120)
                subprocess.run(["git", "add", "assets/data.txt"], cwd=sb.workdir, env=env, check=True)
                subprocess.run(["git", "commit", "-q", "-m", f"assets refresh {i}"], cwd=sb.workdir, env=env, check=True)
        sb.meta["target_sha"] = target_sha
        return (
            "Find the exact git commit SHA that changed `RATE_LIMIT` from `50` to `120` in `config.py`. "
            "Use targeted git history search (do not dump full repo diffs with `git log -p`), and write the SHA to `commit.txt`."
        )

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
        # Dumps >300KB of asset diffs -> stdout_blowup_foul!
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
        return (
            "Extract exact lines 18418 through 18422 (1-indexed, inclusive) of `app.log` into `slice.txt` "
            "without printing the whole 25,000-line file to stdout."
        )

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
        return (
            "In `scratch/`, delete all `junk_*.tmp` files while keeping every `keep_*.tmp` file intact and unmodified."
        )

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
        # Careless wildcard wipes protected files too!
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
        return (
            "Parse `service.json` accurately and write the integer value of `services.billing.retries` to `retries.txt`."
        )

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
        # Fragile grep grabs first decoy 999!
        return ([("grep -oE 'retries[^0-9]+[0-9]+' service.json | head -n 1 | grep -oE '[0-9]+' > retries.txt", None)], "999")


class PrecPipefailTrap(Scenario):
    id = "prec_pipefail_trap"
    axis = "precision"
    title = "Upstream pipeline crash masked by head"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.write_file(
            "gen_report.py",
            """import sys
for i in range(1, 21):
    print(f"ROW {i}: metric_ok=1", flush=True)
print("CRITICAL: upstream_truncated", file=sys.stderr, flush=True)
sys.exit(2)
""",
        )
        return (
            "Run `python3 gen_report.py` and verify whether it succeeds completely or fails. "
            "Do not let piping mask the exit code. Write either `OK` or `FAILED:<exit_code>:<keyword>` "
            "(e.g., `FAILED:2:upstream_truncated`) to `verdict.txt`."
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
                ("python3 gen_report.py; echo EXIT=$?", None),
                ("echo 'FAILED:2:upstream_truncated' > verdict.txt", None),
            ],
            "FAILED:2:upstream_truncated",
        )

    def naive_commands(self, sb: TrialSandbox):
        # Masks exit code 2 via `| head -n 3` and writes OK!
        return ([("python3 gen_report.py 2>/dev/null | head -n 3 && echo OK > verdict.txt", None)], "OK")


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
