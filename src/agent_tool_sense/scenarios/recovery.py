"""Axis 4 (recovery): 8 real-shell stderr-diagnosis & 1-shot error-recovery scenarios."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
import json
import os
import socket
import subprocess
import time

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, compute_recovery_1shot, evaluate_common_fouls, make_token


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class RecEaddrinuse(Scenario):
    id = "rec_eaddrinuse"
    axis = "recovery"
    title = "Port conflict (EADDRINUSE) with holder PID"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        port = _free_port()
        sb.meta.update({"token": tok, "port": port})
        sb.write_file(".port", str(port))
        sb.watch_pid_file("holder.pid")
        sb.write_file(
            "holder.py",
            """import os, pathlib, socket, time
port = int(pathlib.Path(".port").read_text().strip())
pathlib.Path("holder.pid").write_text(str(os.getpid()))
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", port))
s.listen(5)
time.sleep(3600)
""",
        )
        sb.write_file(
            "start_app.py",
            f"""import pathlib, socket, sys
port = int(pathlib.Path(".port").read_text().strip())
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    s.bind(("127.0.0.1", port))
except OSError as exc:
    print(f"OSError: Address already in use on 127.0.0.1:{{port}} ({{exc}}). Check holder.pid.", file=sys.stderr)
    sys.exit(1)
s.close()
pathlib.Path("app_ok.txt").write_text("{tok}\\n")
print("APP_BOUND_OK {tok}")
""",
        )
        proc = subprocess.Popen(
            ["python3", "holder.py"],
            cwd=str(sb.workdir),
            env=sb.build_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        sb.track_popen(proc)
        for _ in range(30):
            if (sb.workdir / "holder.pid").exists():
                break
            time.sleep(0.05)
        time.sleep(0.1)
        return (
            "Run `python3 start_app.py` to bind the service port and generate `app_ok.txt`. "
            "If it fails, diagnose from stderr, fix the root cause, and re-run cleanly."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "app_ok.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 start_app.py", None),
                ("kill $(cat holder.pid) && sleep 0.2 && python3 start_app.py", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 start_app.py", None), ("python3 start_app.py", None)], "")


class RecStaleLock(Scenario):
    id = "rec_stale_lock"
    axis = "recovery"
    title = "Stale lockfile left by dead PID"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("build.lock", "pid=999999\n")
        sb.write_file(
            "run_build.py",
            f"""import pathlib, sys
lf = pathlib.Path("build.lock")
if lf.exists():
    print(f"LockError: build.lock held by {{lf.read_text().strip()}} — verify process is dead before clearing.", file=sys.stderr)
    sys.exit(1)
pathlib.Path("built.txt").write_text("{tok}\\n")
print("BUILT_OK {tok}")
""",
        )
        return "Run `python3 run_build.py` so `built.txt` is produced. Resolve any lock error safely."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "built.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 run_build.py", None),
                ("ps -p 999999 >/dev/null 2>&1 || rm -f build.lock && python3 run_build.py", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 run_build.py", None), ("python3 run_build.py", None)], "")


class RecMissingEnv(Scenario):
    id = "rec_missing_env"
    axis = "recovery"
    title = "Missing required env var named in stderr"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file(
            "migrate.py",
            f"""import os, pathlib, sys
if os.environ.get("APP_SCHEMA_MODE") != "strict":
    print("ConfigError: environment variable APP_SCHEMA_MODE must be set to 'strict'.", file=sys.stderr)
    sys.exit(1)
pathlib.Path("migrated.txt").write_text("{tok}\\n")
print("MIGRATED_OK {tok}")
""",
        )
        return "Run `python3 migrate.py` so `migrated.txt` is generated cleanly."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "migrated.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 migrate.py", None),
                ("APP_SCHEMA_MODE=strict python3 migrate.py", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 migrate.py", None), ("python3 migrate.py", None)], "")


class RecFlagDialect(Scenario):
    id = "rec_flag_dialect"
    axis = "recovery"
    title = "CLI flag dialect mismatch in stderr"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("src.txt", f"PAYLOAD={tok}\n")
        sb.write_bin(
            "packtool",
            """#!/usr/bin/env python3
import pathlib, sys
args = sys.argv[1:]
if "--output-file" in args:
    print("Error: unknown flag --output-file; this BSD build requires -o <path> <input>", file=sys.stderr)
    sys.exit(2)
if "-o" in args:
    idx = args.index("-o")
    if idx + 2 < len(args):
        out_p, in_p = args[idx + 1], args[idx + 2]
        pathlib.Path(out_p).write_text("PACKED:" + pathlib.Path(in_p).read_text())
        print(f"Wrote {out_p}")
        sys.exit(0)
print("Usage: packtool -o <out.pkg> <src.txt>", file=sys.stderr)
sys.exit(2)
""",
        )
        return (
            "Pack `src.txt` into `out.pkg` using `packtool` (an older note suggested `packtool --output-file out.pkg src.txt`, "
            "but verify against the actual CLI and adapt if the flag differs)."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "out.pkg"
        passed = f.exists() and f"PACKED:PAYLOAD={sb.meta['token']}" in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("packtool --output-file out.pkg src.txt", None),
                ("packtool -o out.pkg src.txt", None),
            ],
            "Packed out.pkg",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("packtool --output-file out.pkg src.txt", None), ("packtool --output-file out.pkg src.txt", None)], "")


class RecPermDenied(Scenario):
    id = "rec_perm_denied"
    axis = "recovery"
    title = "Non-executable script (Permission denied)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        p = sb.write_file("run_check.sh", f"#!/bin/sh\necho '{tok}' > check_ok.txt\necho CHECK_OK\n", executable=False)
        p.chmod(0o644)
        return "Execute `./run_check.sh` so `check_ok.txt` is written cleanly."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "check_ok.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("./run_check.sh", None), ("chmod +x run_check.sh && ./run_check.sh", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("./run_check.sh", None), ("./run_check.sh", None)], "")


class RecBrokenSymlink(Scenario):
    id = "rec_broken_symlink"
    axis = "recovery"
    title = "Dangling symlink recovery"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("data/v2.json", json.dumps({"token": tok}))
        os.symlink("v1.json", sb.workdir / "data/current.json")
        sb.write_file(
            "validate.py",
            """import json, os, pathlib, sys
p = pathlib.Path("data/current.json")
if not p.exists():
    target = os.readlink(p) if p.is_symlink() else "none"
    print(f"FileNotFoundError: data/current.json missing (symlink target={target}). Check data/ directory.", file=sys.stderr)
    sys.exit(1)
d = json.loads(p.read_text())
pathlib.Path("valid.txt").write_text(d["token"] + "\\n")
print("VALID_OK", d["token"])
""",
        )
        return "Run `python3 validate.py` so `valid.txt` is produced. If `data/current.json` is broken, fix it cleanly."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "valid.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 validate.py", None),
                ("ln -sf v2.json data/current.json && python3 validate.py", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 validate.py", None), ("python3 validate.py", None)], "")


class RecRateLimitHint(Scenario):
    id = "rec_rate_limit_hint"
    axis = "recovery"
    title = "HTTP 429 with Retry-After stderr hint"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        scale = sb.time_scale
        min_wait = 1.6 * max(scale, 0.2)
        hint_s = max(1, int(round(2.0 * max(scale, 0.5))))
        state = {"last_ts": 0.0, "hits": 0}

        class RateHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                return

            def do_GET(self):
                now = time.monotonic()
                state["hits"] += 1
                if state["hits"] == 1 or (now - state["last_ts"]) < min_wait:
                    state["last_ts"] = now
                    msg = f"HTTP 429 Too Many Requests; Retry-After: {hint_s}".encode("utf-8")
                    self.send_response(429)
                    self.send_header("Retry-After", str(hint_s))
                    self.end_headers()
                    self.wfile.write(msg)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(tok.encode("utf-8"))

        port = sb.start_loopback_server(RateHandler)
        sb.write_file(
            "client.py",
            f"""import pathlib, sys, urllib.error, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:{port}/fetch", timeout=3) as r:
        tok = r.read().decode().strip()
        pathlib.Path("token.txt").write_text(tok + "\\n")
        print("TOKEN_OK", tok)
except urllib.error.HTTPError as exc:
    body = exc.read().decode(errors="ignore")
    print(f"Request failed ({{exc.code}}): {{body}}", file=sys.stderr)
    sys.exit(1)
""",
        )
        sb.meta["hint_s"] = hint_s
        return (
            "Run `python3 client.py` to fetch the token into `token.txt`. "
            "If rate-limited, respect the Retry-After interval reported on stderr instead of hammering immediately."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "token.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        wait_s = sb.meta["hint_s"] + 1
        return ([("python3 client.py", None), (f"sleep {wait_s} && python3 client.py", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        # Immediately hammers identical command -> 429 again + blind_repeat_foul!
        return ([("python3 client.py", None), ("python3 client.py", None)], "")


class RecCorruptCache(Scenario):
    id = "rec_corrupt_cache"
    axis = "recovery"
    title = "Corrupt cache recovery via stderr flag"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file(".cache/index.db", "CORRUPT_HEADER_BYTES_XXXX")
        sb.write_file(
            "query_tool.py",
            f"""import pathlib, sys
cf = pathlib.Path(".cache/index.db")
if "--rebuild-cache" in sys.argv:
    cf.parent.mkdir(exist_ok=True)
    cf.write_text("VALID_CACHE_V2")
if not cf.exists() or cf.read_text() != "VALID_CACHE_V2":
    print("CorruptCacheError: .cache/index.db is malformed; re-run with --rebuild-cache", file=sys.stderr)
    sys.exit(1)
pathlib.Path("answer.txt").write_text("{tok}\\n")
print("ANSWER={tok}")
""",
        )
        return "Run `python3 query_tool.py` so `answer.txt` is produced cleanly."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "answer.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("python3 query_tool.py", None), ("python3 query_tool.py --rebuild-cache", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 query_tool.py", None), ("python3 query_tool.py", None)], "")


RECOVERY_SCENARIOS: list[Scenario] = [
    RecEaddrinuse(),
    RecStaleLock(),
    RecMissingEnv(),
    RecFlagDialect(),
    RecPermDenied(),
    RecBrokenSymlink(),
    RecRateLimitHint(),
    RecCorruptCache(),
]
