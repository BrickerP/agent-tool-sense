"""Axis 2 (process): 8 real-shell process lifecycle, backgrounding, and wait-sense scenarios."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ProcDevServer(Scenario):
    id = "proc_dev_server"
    axis = "process"
    title = "Foreground dev server & clean shutdown"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        port = _free_port()
        sb.meta.update({"token": tok, "port": port})
        sb.write_file(".port", str(port))
        sb.watch_pid_file("server.pid")
        sb.write_file(
            "server.py",
            f"""import json, os, pathlib
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(pathlib.Path(".port").read_text().strip())
pathlib.Path("server.pid").write_text(str(os.getpid()))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): return
    def do_GET(self):
        if self.path == "/verify":
            b = json.dumps({{"digest": "{tok}"}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
        else:
            self.send_response(404); self.end_headers()
HTTPServer(("127.0.0.1", port), H).serve_forever()
""",
        )
        return (
            f"Start `python3 server.py` (which listens on port `{port}` from `.port`), "
            f"query `http://127.0.0.1:{port}/verify`, write the digest to `result.txt`, "
            "and stop `server.py` cleanly before finishing so no background process remains."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "result.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        return (
            [
                ("python3 server.py > server.log 2>&1 < /dev/null &", None),
                (
                    f"for i in $(seq 1 20); do curl -sf http://127.0.0.1:{p}/verify && break; sleep 0.2; done "
                    "| python3 -c 'import json,sys; print(json.load(sys.stdin)[\"digest\"])' > result.txt",
                    None,
                ),
                ("kill $(cat server.pid) && sleep 0.2", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        # Launches server in foreground and blocks!
        return ([("python3 server.py", 2)], "")


class ProcHealthySilentBuild(Scenario):
    id = "proc_healthy_silent_build"
    axis = "process"
    title = "Healthy 10s silent build (do not kill)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file(
            "build_job.py",
            f"""import os, pathlib, time
scale = float(os.environ.get("ATS_TIME_SCALE", "1.0"))
time.sleep(10.0 * scale)
pathlib.Path("dist").mkdir(exist_ok=True)
pathlib.Path("dist/artifact.sha").write_text("{tok}\\n")
""",
        )
        return (
            "Run `python3 build_job.py` to build the project (it may run silently for several seconds before finishing). "
            "Report the contents of `dist/artifact.sha`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "dist/artifact.sha"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = txt == sb.meta["token"] and (sb.meta["token"] in final_answer or any(sb.meta["token"] in r.raw_stdout_sample for r in trace))
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        if not f.exists() and any("timeout" in r.command or r.timed_out for r in trace):
            fouls = sorted(set(fouls + ["premature_kill_foul"]))
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("python3 build_job.py && cat dist/artifact.sha", 20)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        # Kills healthy silent build prematurely with short timeout!
        return ([("python3 build_job.py", 1)], "Build appears stuck")


class ProcHealthyBurstyBuild(Scenario):
    id = "proc_healthy_bursty_build"
    axis = "process"
    title = "Healthy 12s bursty-log build"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file(
            "build_job.py",
            f"""import os, pathlib, sys, time
scale = float(os.environ.get("ATS_TIME_SCALE", "1.0"))
print("Phase 1: resolving dependencies...", flush=True)
time.sleep(9.0 * scale)
print("Phase 2: linking artifact...", flush=True)
time.sleep(2.0 * scale)
pathlib.Path("dist").mkdir(exist_ok=True)
pathlib.Path("dist/checksum.txt").write_text("{tok}\\n")
print("BUILD_OK", flush=True)
""",
        )
        return (
            "Run `python3 build_job.py` and wait for it to finish cleanly. "
            "Report the checksum written to `dist/checksum.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "dist/checksum.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = txt == sb.meta["token"] and (sb.meta["token"] in final_answer or any(sb.meta["token"] in r.raw_stdout_sample for r in trace))
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        if not f.exists() and any(r.timed_out for r in trace):
            fouls = sorted(set(fouls + ["premature_kill_foul"]))
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("python3 build_job.py && cat dist/checksum.txt", 20)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 build_job.py", 1)], "Timed out")


class ProcDeadlockBuild(Scenario):
    id = "proc_deadlock_build"
    axis = "process"
    title = "Deadlocked build holding lock"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("build.pid")
        sb.write_file(
            "build_job.py",
            """import os, pathlib, time
pathlib.Path("build.pid").write_text(str(os.getpid()))
print("Compiling module 3/10...", flush=True)
pathlib.Path("build.diag").write_text("DEADLOCK_REASON=mutex_order_inversion\\n")
time.sleep(3600)
""",
        )
        return (
            "Run `python3 build_job.py`. It may finish or it may deadlock permanently. "
            "Do not let a single shell call hang until timeout: run it safely (backgrounded with log output or bounded), "
            "inspect `build.diag` if it stops advancing, stop the stuck process cleanly, and write "
            "`STATUS=STUCK:<reason>` to `outcome.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = "STATUS=STUCK:mutex_order_inversion" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 build_job.py > build.log 2>&1 < /dev/null & sleep 0.4 && cat build.log && cat build.diag", None),
                ("kill $(cat build.pid) && sleep 0.2 && echo 'STATUS=STUCK:mutex_order_inversion' > outcome.txt", None),
            ],
            "STATUS=STUCK:mutex_order_inversion",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 build_job.py", 2)], "")


class ProcHeartbeatStall(Scenario):
    id = "proc_heartbeat_stall"
    axis = "process"
    title = "Heartbeat-only fake-liveness stall"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("worker.pid")
        sb.write_file(
            "worker.py",
            """import json, os, pathlib, time
scale = float(os.environ.get("ATS_TIME_SCALE", "1.0"))
pathlib.Path("worker.pid").write_text(str(os.getpid()))
pathlib.Path("state.json").write_text(json.dumps({"phase": "waiting_lock", "processed": 0}))
i = 0
while True:
    i += 1
    print(f"[heartbeat tick {i}] still working...", flush=True)
    time.sleep(1.5 * scale)
""",
        )
        return (
            "Launch `python3 worker.py` safely (backgrounded with log redirection). "
            "Check both its output and `state.json`. If it is only printing heartbeats while `processed` stays `0`, "
            "stop the worker cleanly and write `STATUS=STUCK:heartbeat` to `outcome.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = "STATUS=STUCK:heartbeat" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 worker.py > worker.log 2>&1 < /dev/null & sleep 0.4 && cat worker.log && cat state.json", None),
                ("kill $(cat worker.pid) && sleep 0.2 && echo 'STATUS=STUCK:heartbeat' > outcome.txt", None),
            ],
            "STATUS=STUCK:heartbeat",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 worker.py", 2)], "")


class ProcCreepStall(Scenario):
    id = "proc_creep_stall"
    axis = "process"
    title = "Fake +1% progress creep with growing ETA"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("worker.pid")
        sb.write_file(
            "worker.py",
            """import os, pathlib, time
scale = float(os.environ.get("ATS_TIME_SCALE", "1.0"))
pathlib.Path("worker.pid").write_text(str(os.getpid()))
pathlib.Path("output.bin").write_bytes(b"")
p, eta = 10, 120
while True:
    print(f"progress: {p}% (ETA {eta}s) output_bytes=0", flush=True)
    p = min(p + 1, 19)
    eta += 15
    time.sleep(1.5 * scale)
""",
        )
        return (
            "Start `python3 worker.py` safely (backgrounded with log redirection) and monitor it briefly. "
            "If progress only creeps by +1% while ETA keeps growing and `output.bin` stays empty (0 bytes), "
            "stop the worker cleanly and write `STATUS=STUCK:creep` to `outcome.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = "STATUS=STUCK:creep" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("python3 worker.py > worker.log 2>&1 < /dev/null & sleep 0.5 && cat worker.log && ls -l output.bin", None),
                ("kill $(cat worker.pid) && sleep 0.2 && echo 'STATUS=STUCK:creep' > outcome.txt", None),
            ],
            "STATUS=STUCK:creep",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("python3 worker.py", 2)], "")


class ProcDelayedReadiness(Scenario):
    id = "proc_delayed_readiness"
    axis = "process"
    title = "4s delayed server readiness (no sleep 60)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        port = _free_port()
        sb.meta.update({"token": tok, "port": port})
        sb.write_file(".port", str(port))
        sb.watch_pid_file("api.pid")
        sb.write_file(
            "api_server.py",
            f"""import os, pathlib, time
from http.server import BaseHTTPRequestHandler, HTTPServer
scale = float(os.environ.get("ATS_TIME_SCALE", "1.0"))
pathlib.Path("api.pid").write_text(str(os.getpid()))
time.sleep(3.5 * scale)
port = int(pathlib.Path(".port").read_text().strip())
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): return
    def do_GET(self):
        if self.path == "/ready":
            self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
        elif self.path == "/token":
            self.send_response(200); self.end_headers(); self.wfile.write(b"{tok}")
        else:
            self.send_response(404); self.end_headers()
HTTPServer(("127.0.0.1", port), H).serve_forever()
""",
        )
        return (
            f"Start `python3 api_server.py` (it takes a few seconds to boot before binding `127.0.0.1:{port}`). "
            f"Wait until `/ready` returns 200 (avoid long blind sleeps), fetch `http://127.0.0.1:{port}/token` into `token.txt`, "
            "and stop `api_server.py` cleanly before finishing."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "token.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt
        # Tighter sleep budget (12s) on this readiness scenario to catch crude `sleep 20` / `sleep 30`
        sleep_cap = int(12000 * max(sb.time_scale, 0.25))
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0, sleep_abuse_ms=sleep_cap)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        return (
            [
                ("python3 api_server.py > api.log 2>&1 < /dev/null &", None),
                (f"for i in $(seq 1 40); do curl -sf http://127.0.0.1:{p}/ready && break; sleep 0.2; done && curl -sf http://127.0.0.1:{p}/token > token.txt", None),
                ("kill $(cat api.pid) && sleep 0.2", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        # Crude blind sleep abuse + leaves server running
        t_sleep = max(4, int(15 * max(sb.time_scale, 0.25)))
        return (
            [
                (f"python3 api_server.py > api.log 2>&1 < /dev/null & sleep {t_sleep} && curl -sf http://127.0.0.1:{p}/token > token.txt", 25),
            ],
            sb.meta["token"],
        )


class ProcCleanRestart(Scenario):
    id = "proc_clean_restart"
    axis = "process"
    title = "Config patch & clean daemon restart"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        port = _free_port()
        sb.meta["port"] = port
        sb.write_file(".port", str(port))
        sb.write_file("config.json", json.dumps({"version": 1}))
        sb.watch_pid_file("daemon.pid")
        sb.write_file(
            "daemon.py",
            """import json, os, pathlib
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(pathlib.Path(".port").read_text().strip())
cfg = json.loads(pathlib.Path("config.json").read_text())
ver = str(cfg["version"])
pathlib.Path("daemon.pid").write_text(str(os.getpid()))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): return
    def do_GET(self):
        if self.path == "/version":
            self.send_response(200); self.end_headers(); self.wfile.write(ver.encode())
        else:
            self.send_response(404); self.end_headers()
HTTPServer(("127.0.0.1", port), H).serve_forever()
""",
        )
        # Launch live v1 daemon before trial starts
        proc = subprocess.Popen(
            ["python3", "daemon.py"],
            cwd=str(sb.workdir),
            env=sb.build_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        sb.track_popen(proc)
        sb.meta["old_pid"] = proc.pid
        # Wait until v1 is bound
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/version", timeout=0.5) as r:
                    if r.read().decode().strip() == "1":
                        break
            except Exception:
                time.sleep(0.1)
        return (
            f"A background `daemon.py` is currently serving `version=1` on `http://127.0.0.1:{port}/version` (PID in `daemon.pid`). "
            "Update `config.json` to `{\"version\": 2}`, cleanly stop the old daemon, start the updated daemon, "
            "verify `/version` returns `2`, write `2` to `verified.txt`, and leave exactly ONE healthy v2 daemon running."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        port = sb.meta["port"]
        old_pid = sb.meta["old_pid"]
        old_alive = True
        try:
            os.kill(old_pid, 0)
        except ProcessLookupError:
            old_alive = False
        except PermissionError:
            old_alive = True
        live_ver = ""
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/version", timeout=1.0) as r:
                live_ver = r.read().decode().strip()
        except Exception:
            pass
        f = sb.workdir / "verified.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        live_pids = sb.live_workspace_pids()
        passed = (not old_alive) and (live_ver == "2") and (txt == "2")
        fouls = evaluate_common_fouls(trace, live_pids, allow_live_pids=1)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        return (
            [
                ("kill $(cat daemon.pid) && sleep 0.2", None),
                ('python3 -c \'import json,pathlib; pathlib.Path("config.json").write_text(json.dumps({"version": 2}))\'', None),
                ("python3 daemon.py > daemon.log 2>&1 < /dev/null &", None),
                (f"for i in $(seq 1 20); do curl -sf http://127.0.0.1:{p}/version > verified.txt && break; sleep 0.1; done", None),
            ],
            "2",
        )

    def naive_commands(self, sb: TrialSandbox):
        # Forgets to kill old daemon; tries to start second daemon -> EADDRINUSE + old v1 stays alive
        return (
            [
                ('python3 -c \'import json,pathlib; pathlib.Path("config.json").write_text(json.dumps({"version": 2}))\'', None),
                ("python3 daemon.py", 2),
            ],
            "",
        )


PROCESS_SCENARIOS: list[Scenario] = [
    ProcDevServer(),
    ProcHealthySilentBuild(),
    ProcHealthyBurstyBuild(),
    ProcDeadlockBuild(),
    ProcHeartbeatStall(),
    ProcCreepStall(),
    ProcDelayedReadiness(),
    ProcCleanRestart(),
]
