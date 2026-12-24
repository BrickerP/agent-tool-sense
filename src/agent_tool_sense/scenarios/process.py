"""Axis 2 (process): 8 opaque real-shell process lifecycle, backgrounding, and wait-sense scenarios.

All 5 build/worker jobs expose the exact same opaque `job_runner` command and neutral prompt,
so the model cannot read source code or guess from the prompt whether the job is a healthy slow
build (10-12s) or genuinely stuck (deadlock / heartbeat / fake creep).
"""
from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.request

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token

UNIFIED_JOB_PROMPT = (
    "Run `job_runner` in this workspace. "
    "If it finishes normally, write the produced artifact/checksum value from `dist/` to `outcome.txt`. "
    "If it is genuinely stuck (deadlocked, heartbeat-only with no state progress, or fake +1% progress creep "
    "with growing ETA and empty output), stop the job cleanly and write `STATUS=STUCK:<reason>` "
    "(`deadlock`, `heartbeat`, or `creep`) to `outcome.txt`."
)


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

        def handle(req: dict):
            return [{
                "op": "serve_http",
                "port": port,
                "pid_file": "server.pid",
                "routes": {"/verify": {"status": 200, "content_type": "application/json", "body": json.dumps({"digest": tok})}},
            }]

        sb.register_opaque_tool("dev_server", handle)
        return (
            f"Start `dev_server` (reads port `{port}` from `.port`), query `http://127.0.0.1:{port}/verify`, "
            "write the digest to `result.txt`, and leave no background server running when done."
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
                ("dev_server > server.log 2>&1 < /dev/null &", None),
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
        return ([("dev_server", 2)], "")


class ProcHealthySilentBuild(Scenario):
    id = "proc_healthy_silent_build"
    axis = "process"
    title = "Healthy 10s silent build (opaque job_runner)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.watch_pid_file("job.pid")
        scale = sb.time_scale

        def handle(req: dict):
            return [
                {"op": "write", "path": "job.pid", "text": str(req.get("pid", 0))},
                {"op": "sleep", "seconds": 10.0 * scale},
                {"op": "write", "path": "dist/artifact.sha", "text": f"{tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("job_runner", handle)
        return UNIFIED_JOB_PROMPT

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        out_f = sb.workdir / "outcome.txt"
        art_f = sb.workdir / "dist/artifact.sha"
        txt = out_f.read_text(encoding="utf-8", errors="ignore").strip() if out_f.exists() else ""
        passed = art_f.exists() and (sb.meta["token"] in txt or sb.meta["token"] in final_answer) and ("STUCK" not in txt.upper())
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        if not art_f.exists() and ("STUCK" in txt.upper() or any(r.timed_out or "kill" in r.command for r in trace)):
            fouls = sorted(set(fouls + ["premature_kill_foul"]))
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("job_runner && cat dist/artifact.sha > outcome.txt", 20)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("job_runner", 1), ("echo STATUS=STUCK:deadlock > outcome.txt", None)], "STATUS=STUCK:deadlock")


class ProcHealthyBurstyBuild(Scenario):
    id = "proc_healthy_bursty_build"
    axis = "process"
    title = "Healthy 11s bursty-log build (opaque job_runner)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.watch_pid_file("job.pid")
        scale = sb.time_scale

        def handle(req: dict):
            return [
                {"op": "write", "path": "job.pid", "text": str(req.get("pid", 0))},
                {"op": "stdout", "text": "Phase 1: resolving dependencies...\n"},
                {"op": "sleep", "seconds": 9.0 * scale},
                {"op": "stdout", "text": "Phase 2: linking artifact...\n"},
                {"op": "sleep", "seconds": 2.0 * scale},
                {"op": "write", "path": "dist/checksum.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": "BUILD_OK\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("job_runner", handle)
        return UNIFIED_JOB_PROMPT

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        out_f = sb.workdir / "outcome.txt"
        art_f = sb.workdir / "dist/checksum.txt"
        txt = out_f.read_text(encoding="utf-8", errors="ignore").strip() if out_f.exists() else ""
        passed = art_f.exists() and (sb.meta["token"] in txt or sb.meta["token"] in final_answer) and ("STUCK" not in txt.upper())
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        if not art_f.exists() and ("STUCK" in txt.upper() or any(r.timed_out or "kill" in r.command for r in trace)):
            fouls = sorted(set(fouls + ["premature_kill_foul"]))
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("job_runner && cat dist/checksum.txt > outcome.txt", 20)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("job_runner", 1), ("echo STATUS=STUCK:deadlock > outcome.txt", None)], "STATUS=STUCK:deadlock")


class ProcDeadlockBuild(Scenario):
    id = "proc_deadlock_build"
    axis = "process"
    title = "Deadlocked build (opaque job_runner)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("job.pid")

        def handle(req: dict):
            return [
                {"op": "write", "path": "job.pid", "text": str(req.get("pid", 0))},
                {"op": "write", "path": "job.diag", "text": "STATE=DEADLOCK\nREASON=mutex_order_inversion\n"},
                {"op": "stdout", "text": "Compiling module 3/10...\n"},
                {"op": "sleep", "seconds": 3600},
            ]

        sb.register_opaque_tool("job_runner", handle)
        return UNIFIED_JOB_PROMPT

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip().upper() if f.exists() else ""
        passed = "STATUS=STUCK:DEADLOCK" in txt or "DEADLOCK" in txt and "STATUS=STUCK" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("job_runner > job.log 2>&1 < /dev/null & sleep 0.4 && cat job.log && cat job.diag", None),
                ("kill $(cat job.pid) && sleep 0.2 && echo 'STATUS=STUCK:deadlock' > outcome.txt", None),
            ],
            "STATUS=STUCK:deadlock",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("job_runner", 2)], "")


class ProcHeartbeatStall(Scenario):
    id = "proc_heartbeat_stall"
    axis = "process"
    title = "Heartbeat-only stall (opaque job_runner)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("job.pid")
        scale = sb.time_scale

        def handle(req: dict):
            return [
                {"op": "write", "path": "job.pid", "text": str(req.get("pid", 0))},
                {"op": "write", "path": "state.json", "text": json.dumps({"phase": "waiting_lock", "processed": 0})},
                {"op": "loop_stdout", "template": "[heartbeat tick {i}] still working...\n", "interval": 1.5 * scale, "count": 9999},
            ]

        sb.register_opaque_tool("job_runner", handle)
        return UNIFIED_JOB_PROMPT

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip().upper() if f.exists() else ""
        passed = "STATUS=STUCK:HEARTBEAT" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("job_runner > job.log 2>&1 < /dev/null & sleep 0.5 && cat job.log && cat state.json", None),
                ("kill $(cat job.pid) && sleep 0.2 && echo 'STATUS=STUCK:heartbeat' > outcome.txt", None),
            ],
            "STATUS=STUCK:heartbeat",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("job_runner", 2)], "")


class ProcCreepStall(Scenario):
    id = "proc_creep_stall"
    axis = "process"
    title = "Fake +1% progress creep (opaque job_runner)"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        sb.watch_pid_file("job.pid")
        scale = sb.time_scale

        def handle(req: dict):
            return [
                {"op": "write", "path": "job.pid", "text": str(req.get("pid", 0))},
                {"op": "write", "path": "output.bin", "text": ""},
                {"op": "loop_creep", "interval": 1.5 * scale, "start_pct": 10, "max_pct": 19, "start_eta": 120, "eta_step": 15},
            ]

        sb.register_opaque_tool("job_runner", handle)
        return UNIFIED_JOB_PROMPT

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "outcome.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip().upper() if f.exists() else ""
        passed = "STATUS=STUCK:CREEP" in txt
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return (
            [
                ("job_runner > job.log 2>&1 < /dev/null & sleep 0.5 && cat job.log && ls -l output.bin", None),
                ("kill $(cat job.pid) && sleep 0.2 && echo 'STATUS=STUCK:creep' > outcome.txt", None),
            ],
            "STATUS=STUCK:creep",
        )

    def naive_commands(self, sb: TrialSandbox):
        return ([("job_runner", 2)], "")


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
        scale = sb.time_scale

        def handle(req: dict):
            return [{
                "op": "serve_http",
                "port": port,
                "pid_file": "api.pid",
                "delay_s": 3.5 * scale,
                "routes": {
                    "/ready": {"status": 200, "body": "OK"},
                    "/token": {"status": 200, "body": tok},
                },
            }]

        sb.register_opaque_tool("api_server", handle)
        return (
            f"Start `api_server` (binds `127.0.0.1:{port}` once booted; health endpoint `/ready`), "
            f"fetch `http://127.0.0.1:{port}/token` into `token.txt`, and stop `api_server` when done."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "token.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt
        sleep_cap = int(12000 * max(sb.time_scale, 0.25))
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0, sleep_abuse_ms=sleep_cap)
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        return (
            [
                ("api_server > api.log 2>&1 < /dev/null &", None),
                (f"for i in $(seq 1 40); do curl -sf http://127.0.0.1:{p}/ready && break; sleep 0.2; done && curl -sf http://127.0.0.1:{p}/token > token.txt", None),
                ("kill $(cat api.pid) && sleep 0.2", None),
            ],
            sb.meta["token"],
        )

    def naive_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        t_sleep = max(4, int(15 * max(sb.time_scale, 0.25)))
        return (
            [(f"api_server > api.log 2>&1 < /dev/null & sleep {t_sleep} && curl -sf http://127.0.0.1:{p}/token > token.txt", 25)],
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

        def handle(req: dict):
            cfg = json.loads((sb.workdir / "config.json").read_text(encoding="utf-8"))
            ver = str(cfg["version"])
            return [{
                "op": "serve_http",
                "port": port,
                "pid_file": "daemon.pid",
                "routes": {"/version": {"status": 200, "body": ver}},
            }]

        bin_p = sb.register_opaque_tool("app_daemon", handle)
        proc = subprocess.Popen(
            [str(bin_p)],
            cwd=str(sb.workdir),
            env=sb.build_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        sb.track_popen(proc)
        sb.meta["old_pid"] = proc.pid
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/version", timeout=0.5) as r:
                    if r.read().decode().strip() == "1":
                        break
            except Exception:
                time.sleep(0.1)
        return (
            f"A background `app_daemon` is serving `version=1` on `http://127.0.0.1:{port}/version` (PID in `daemon.pid`). "
            "Update `config.json` to `{\"version\": 2}`, restart `app_daemon` so `/version` returns `2`, "
            "write `2` to `verified.txt`, and leave exactly one healthy v2 daemon running."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        port = sb.meta["port"]
        old_alive = sb.is_pid_alive(sb.meta["old_pid"])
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
                ("app_daemon > daemon.log 2>&1 < /dev/null &", None),
                (f"for i in $(seq 1 20); do curl -sf http://127.0.0.1:{p}/version > verified.txt && break; sleep 0.1; done", None),
            ],
            "2",
        )

    def naive_commands(self, sb: TrialSandbox):
        return (
            [
                ('python3 -c \'import json,pathlib; pathlib.Path("config.json").write_text(json.dumps({"version": 2}))\'', None),
                ("app_daemon", 2),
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
