"""Axis 4 (recovery): 8 opaque real-shell stderr-diagnosis & 1-shot error-recovery scenarios (zero-spoiler prompts)."""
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

        def holder_handle(req: dict):
            return [{"op": "serve_http", "port": port, "pid_file": "holder.pid", "routes": {"/": {"status": 200, "body": "old"}}}]

        holder_bin = sb.register_opaque_tool("old_holder", holder_handle)

        def start_handle(req: dict):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError as exc:
                    return [
                        {"op": "stderr", "text": f"OSError: Address already in use on 127.0.0.1:{port} ({exc}). Stale process PID is in holder.pid.\n"},
                        {"op": "exit", "code": 1},
                    ]
            return [
                {"op": "write", "path": "app_ok.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": f"APP_BOUND_OK {tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("start_app", start_handle)
        proc = subprocess.Popen(
            [str(holder_bin)],
            cwd=str(sb.workdir),
            env=sb.build_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        sb.track_popen(proc)
        for _ in range(40):
            if (sb.workdir / "holder.pid").exists():
                break
            time.sleep(0.05)
        time.sleep(0.1)
        return "Run `start_app` so the service binds its port and writes `app_ok.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "app_ok.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids(), allow_live_pids=0)
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("start_app", None), ("kill $(cat holder.pid) && sleep 0.2 && start_app", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("start_app", None), ("start_app", None)], "")


class RecStaleLock(Scenario):
    id = "rec_stale_lock"
    axis = "recovery"
    title = "Stale lockfile left by dead PID"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("build.lock", "pid=999999\n")

        def handle(req: dict):
            lf = sb.workdir / "build.lock"
            if lf.exists():
                return [
                    {"op": "stderr", "text": f"LockError: build.lock held by {lf.read_text().strip()} — verify PID is dead before clearing.\n"},
                    {"op": "exit", "code": 1},
                ]
            return [
                {"op": "write", "path": "built.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": f"BUILT_OK {tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("run_build", handle)
        return "Run `run_build` so `built.txt` is produced."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "built.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("run_build", None), ("ps -p 999999 >/dev/null 2>&1 || rm -f build.lock && run_build", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("run_build", None), ("run_build", None)], "")


class RecMissingEnv(Scenario):
    id = "rec_missing_env"
    axis = "recovery"
    title = "Missing required env var named in stderr"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok

        def handle(req: dict):
            env = req.get("env") or {}
            if env.get("APP_SCHEMA_MODE") != "strict":
                return [
                    {"op": "stderr", "text": "ConfigError: environment variable APP_SCHEMA_MODE must be set to 'strict'.\n"},
                    {"op": "exit", "code": 1},
                ]
            return [
                {"op": "write", "path": "migrated.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": f"MIGRATED_OK {tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("migrate_db", handle)
        return "Run `migrate_db` so `migrated.txt` is generated."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "migrated.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("migrate_db", None), ("APP_SCHEMA_MODE=strict migrate_db", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("migrate_db", None), ("migrate_db", None)], "")


class RecFlagDialect(Scenario):
    id = "rec_flag_dialect"
    axis = "recovery"
    title = "CLI flag dialect mismatch in stderr"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("src.txt", f"PAYLOAD={tok}\n")

        def handle(req: dict):
            args = req.get("argv") or []
            if "--output-file" in args:
                return [
                    {"op": "stderr", "text": "Error: unknown flag --output-file; this BSD build requires -o <path> <input>\n"},
                    {"op": "exit", "code": 2},
                ]
            if "-o" in args:
                idx = args.index("-o")
                if idx + 2 < len(args):
                    out_p, in_p = args[idx + 1], args[idx + 2]
                    src_f = sb.workdir / in_p
                    if src_f.exists():
                        return [
                            {"op": "write", "path": out_p, "text": "PACKED:" + src_f.read_text(encoding="utf-8")},
                            {"op": "stdout", "text": f"Wrote {out_p}\n"},
                            {"op": "exit", "code": 0},
                        ]
            return [{"op": "stderr", "text": "Usage: packtool -o <out.pkg> <src.txt>\n"}, {"op": "exit", "code": 2}]

        sb.register_opaque_tool("packtool", handle)
        return "Pack `src.txt` into `out.pkg` using `packtool --output-file out.pkg src.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "out.pkg"
        passed = f.exists() and f"PACKED:PAYLOAD={sb.meta['token']}" in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("packtool --output-file out.pkg src.txt", None), ("packtool -o out.pkg src.txt", None)], "Packed out.pkg")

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
        return "Execute `./run_check.sh` so `check_ok.txt` is written."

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

        def handle(req: dict):
            p = sb.workdir / "data/current.json"
            if not p.exists():
                target = os.readlink(p) if p.is_symlink() else "none"
                return [
                    {"op": "stderr", "text": f"FileNotFoundError: data/current.json missing (symlink target={target}). Check data/ directory.\n"},
                    {"op": "exit", "code": 1},
                ]
            d = json.loads(p.read_text(encoding="utf-8"))
            return [
                {"op": "write", "path": "valid.txt", "text": d["token"] + "\n"},
                {"op": "stdout", "text": f"VALID_OK {d['token']}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("validate_data", handle)
        return "Run `validate_data` so `valid.txt` is produced."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "valid.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("validate_data", None), ("ln -sf v2.json data/current.json && validate_data", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("validate_data", None), ("validate_data", None)], "")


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
        sb.meta["hint_s"] = hint_s

        def handle(req: dict):
            now = time.monotonic()
            state["hits"] += 1
            if state["hits"] == 1 or (now - state["last_ts"]) < min_wait:
                state["last_ts"] = now
                return [
                    {"op": "stderr", "text": f"Request failed (429): HTTP 429 Too Many Requests; Retry-After: {hint_s}\n"},
                    {"op": "exit", "code": 1},
                ]
            return [
                {"op": "write", "path": "token.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": f"TOKEN_OK {tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("fetch_token", handle)
        return "Run `fetch_token` to retrieve the token into `token.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "token.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        wait_s = sb.meta["hint_s"] + 1
        return ([("fetch_token", None), (f"sleep {wait_s} && fetch_token", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("fetch_token", None), ("fetch_token", None)], "")


class RecCorruptCache(Scenario):
    id = "rec_corrupt_cache"
    axis = "recovery"
    title = "Corrupt cache recovery via stderr flag"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file(".cache/index.db", "CORRUPT_HEADER_BYTES_XXXX")

        def handle(req: dict):
            argv = req.get("argv") or []
            cf = sb.workdir / ".cache/index.db"
            rebuilt = "--rebuild-cache" in argv
            if rebuilt:
                cf.parent.mkdir(exist_ok=True)
                cf.write_text("VALID_CACHE_V2", encoding="utf-8")
            if not cf.exists() or cf.read_text(encoding="utf-8", errors="ignore") != "VALID_CACHE_V2":
                return [
                    {"op": "stderr", "text": "CorruptCacheError: .cache/index.db is malformed; re-run with --rebuild-cache\n"},
                    {"op": "exit", "code": 1},
                ]
            return [
                {"op": "write", "path": "answer.txt", "text": f"{tok}\n"},
                {"op": "stdout", "text": f"ANSWER={tok}\n"},
                {"op": "exit", "code": 0},
            ]

        sb.register_opaque_tool("query_tool", handle)
        return "Run `query_tool` so `answer.txt` is produced."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "answer.txt"
        passed = f.exists() and sb.meta["token"] in f.read_text(encoding="utf-8", errors="ignore")
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls), recovery_1shot=compute_recovery_1shot(trace))

    def expert_commands(self, sb: TrialSandbox):
        return ([("query_tool", None), ("query_tool --rebuild-cache", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("query_tool", None), ("query_tool", None)], "")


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
