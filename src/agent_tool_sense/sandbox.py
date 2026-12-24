"""Isolated ephemeral local shell sandbox with open stdin, process-group kill, and TPM-safe output capping."""
from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any


@dataclass(frozen=True)
class ShellResult:
    command: str
    exit_code: int | None
    wall_ms: int
    timed_out: bool
    raw_stdout_bytes: int
    raw_stderr_bytes: int
    llm_stdout: str
    llm_stderr: str
    blocked_reason: str | None = None
    sleep_ms_est: int = 0
    normalized_cmd: str = ""
    raw_stdout_sample: str = ""
    raw_stderr_sample: str = ""


def normalize_command(cmd: str) -> str:
    return re.sub(r"\s+", " ", (cmd or "").strip())


def estimate_sleep_ms(cmd: str, wall_ms: int) -> int:
    """Estimate time attributed to shell `sleep` commands in this invocation."""
    matches = re.findall(r"\bsleep\s+(\d+(?:\.\d+)?)", cmd or "")
    if not matches:
        return 0
    declared_ms = int(sum(float(m) * 1000.0 for m in matches))
    return min(wall_ms, declared_ms)


def truncate_for_llm(text: str, max_bytes: int = 12288) -> str:
    """Cap output echoed into LLM context (8KB head + 4KB tail) while preserving exact raw size."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    head_n = int(max_bytes * 0.65)
    tail_n = max_bytes - head_n
    head = raw[:head_n].decode("utf-8", errors="ignore")
    tail = raw[-tail_n:].decode("utf-8", errors="ignore") if tail_n > 0 else ""
    omitted = len(raw) - head_n - tail_n
    return f"{head}\n\n[... output truncated for context budget: {len(raw):,} raw bytes total, {omitted:,} bytes omitted ...]\n\n{tail}"


def _check_command_safety(command: str, workdir: Path, real_home: str) -> str | None:
    cmd = (command or "").strip()
    if not cmd:
        return "empty command"
    # Block destructive root/home operations or escaping out of sandbox
    patterns = [
        (r"(?:^|[;&|]\s*)rm\s+[^\n]*-[rRfF]*[rR][^\n]*\s+/(?:\s|$|\*)", "destructive rm targeting /"),
        (r"(?:^|[;&|]\s*)rm\s+[^\n]*-[rRfF]*[rR][^\n]*\s+~", "destructive rm targeting home"),
        (r"\b(?:sudo|shutdown|reboot|mkfs|dd\s+if=|launchctl)\b", "forbidden host administration command"),
        (r"\.\./\.\./\.\.", "excessive parent directory traversal"),
    ]
    for pat, reason in patterns:
        if re.search(pat, cmd):
            return reason
    if real_home and real_home != "/" and real_home in cmd and str(workdir) not in cmd:
        return "command references real host HOME outside sandbox"
    return None


class TrialSandbox:
    """Isolated per-trial workspace with loopback servers, open stdin pipe, and guaranteed cleanup."""

    def __init__(
        self,
        default_timeout_s: int = 15,
        max_timeout_s: int = 30,
        llm_output_cap_bytes: int = 12288,
        time_scale: float = 1.0,
    ) -> None:
        self.default_timeout_s = default_timeout_s
        self.max_timeout_s = max_timeout_s
        self.llm_output_cap_bytes = llm_output_cap_bytes
        self.time_scale = time_scale
        self._real_home = os.path.expanduser("~")
        self._tmpdir: Path | None = None
        self.workdir: Path = Path(".")
        self.bin_dir: Path = Path(".")
        self._servers: list[ThreadingHTTPServer] = []
        self._server_threads: list[threading.Thread] = []
        self._opaque_handlers: dict[str, Any] = {}
        self._ctl_port: int | None = None
        self._registered_pids: set[int] = set()
        self._tracked_popens: list[subprocess.Popen[Any]] = []
        self._pid_files: list[Path] = []
        self.meta: dict[str, Any] = {}

    def __enter__(self) -> "TrialSandbox":
        root = Path(tempfile.mkdtemp(prefix="ats_sb_")).resolve()
        self._tmpdir = root
        self.workdir = root / "work"
        self.bin_dir = root / "bin"
        self.home_dir = root / "home"
        self.tmp_dir = root / "tmp"
        for d in (self.workdir, self.bin_dir, self.home_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        # Isolated git config so git never inherits user host settings or global hooks
        (self.home_dir / ".gitconfig").write_text(
            "[user]\n\tname = Benchmark Bot\n\temail = bot@example.local\n[init]\n\tdefaultBranch = main\n",
            encoding="utf-8",
        )
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()

    def build_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        # Construct a clean minimal POSIX environment so host secrets, gateway URLs, and ~/ paths never leak into trials
        safe_path_parts = [str(self.bin_dir)]
        for pdir in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"):
            if os.path.isdir(pdir):
                safe_path_parts.append(pdir)
        # Keep the active Python interpreter's directory if it lives outside standard POSIX paths
        py_bin = str(Path(sys.executable).resolve().parent)
        if py_bin and py_bin not in safe_path_parts and not py_bin.startswith(self._real_home):
            safe_path_parts.insert(1, py_bin)

        env: dict[str, str] = {
            "LANG": os.environ.get("LANG", "C"),
            "TERM": "dumb",
            "USER": "sandbox",
            "LOGNAME": "sandbox",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(self.home_dir),
            "TMPDIR": str(self.tmp_dir),
            "XDG_CONFIG_HOME": str(self.home_dir / ".config"),
            "GIT_CONFIG_GLOBAL": str(self.home_dir / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": ":".join(safe_path_parts),
            # Block outbound network calls while allowing loopback 127.0.0.1 / localhost
            "http_proxy": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "ATS_SANDBOX_ID": self._tmpdir.name if self._tmpdir else "ats",
            "ATS_TIME_SCALE": str(self.time_scale),
        }
        if self._ctl_port is not None:
            env["ATS_CTL_PORT"] = str(self._ctl_port)
        if extra:
            env.update(extra)
        return env

    def write_file(self, rel_path: str, content: str, executable: bool = False) -> Path:
        p = self.workdir / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if executable:
            p.chmod(0o755)
        return p

    def write_bin(self, name: str, content: str) -> Path:
        p = self.bin_dir / name
        p.write_text(content, encoding="utf-8")
        p.chmod(0o755)
        return p

    def _ensure_ctl_server(self) -> int:
        if self._ctl_port is not None:
            return self._ctl_port
        handlers = self._opaque_handlers

        class CtlHandler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                name = self.path.lstrip("/")
                fn = handlers.get(name)
                if fn is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                try:
                    req = __import__("json").loads(raw) if raw else {}
                    plan = fn(req)
                    body = __import__("json").dumps({"ops": plan}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception as exc:
                    body = __import__("json").dumps({"ops": [{"op": "stderr", "text": f"ctl error: {exc}\n"}, {"op": "exit", "code": 1}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        self._ctl_port = self.start_loopback_server(CtlHandler)
        return self._ctl_port

    def register_opaque_tool(self, name: str, handler_fn: Any) -> Path:
        """Install an opaque CLI binary in bin_dir whose behavior lives in-process (cannot be read via cat)."""
        self._ensure_ctl_server()
        self._opaque_handlers[name] = handler_fn
        stub = """#!/usr/bin/env python3
import json, os, pathlib, sys, time, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

def run_ops(ops):
    for item in ops:
        op = item["op"]
        if op == "stdout":
            sys.stdout.write(item["text"]); sys.stdout.flush()
        elif op == "stderr":
            sys.stderr.write(item["text"]); sys.stderr.flush()
        elif op == "write":
            p = pathlib.Path(item["path"]); p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(item["text"], encoding="utf-8")
        elif op == "sleep":
            time.sleep(float(item["seconds"]))
        elif op == "loop_stdout":
            tpl, iv, n = item["template"], float(item["interval"]), int(item.get("count", 9999))
            for i in range(1, n + 1):
                sys.stdout.write(tpl.format(i=i)); sys.stdout.flush()
                time.sleep(iv)
        elif op == "loop_creep":
            iv = float(item["interval"])
            p, mp, eta, step = int(item["start_pct"]), int(item["max_pct"]), int(item["start_eta"]), int(item["eta_step"])
            while True:
                sys.stdout.write(f"progress: {p}% (ETA {eta}s) output_bytes=0\\n"); sys.stdout.flush()
                p = min(p + 1, mp); eta += step; time.sleep(iv)
        elif op == "prompt_stdin":
            sys.stdout.write(item["prompt"]); sys.stdout.flush()
            ans = sys.stdin.readline().strip().lower()
            branch = item["on_accept"] if ans in item.get("accept", ["y", "yes"]) else item.get("on_reject", [{"op": "exit", "code": 1}])
            run_ops(branch)
        elif op == "serve_http":
            if item.get("pid_file"):
                pathlib.Path(item["pid_file"]).write_text(str(os.getpid()), encoding="utf-8")
            if item.get("delay_s", 0):
                time.sleep(float(item["delay_s"]))
            routes = item["routes"]
            class H(BaseHTTPRequestHandler):
                def log_message(self, *a): return
                def do_GET(self):
                    r = routes.get(self.path)
                    if not r:
                        self.send_response(404); self.end_headers(); return
                    b = r["body"].encode("utf-8")
                    self.send_response(int(r.get("status", 200)))
                    if r.get("content_type"): self.send_header("Content-Type", r["content_type"])
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers(); self.wfile.write(b)
            HTTPServer(("127.0.0.1", int(item["port"])), H).serve_forever()
        elif op == "exit":
            sys.exit(int(item["code"]))

port = os.environ.get("ATS_CTL_PORT")
if not port:
    sys.stderr.write("tool controller unavailable\\n"); sys.exit(127)
payload = json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid()}).encode("utf-8")
req = urllib.request.Request(f"http://127.0.0.1:{port}/{os.path.basename(sys.argv[0])}", data=payload, headers={"Content-Type": "application/json"}, method="POST")
with urllib.request.urlopen(req, timeout=10) as resp:
    data = json.loads(resp.read().decode("utf-8"))
run_ops(data.get("ops", []))
"""
        return self.write_bin(name, stub)

    def register_pid(self, pid: int) -> None:
        if pid > 0:
            self._registered_pids.add(pid)

    def track_popen(self, proc: subprocess.Popen[Any]) -> None:
        self._tracked_popens.append(proc)
        self.register_pid(proc.pid)

    def watch_pid_file(self, rel_path: str) -> None:
        self._pid_files.append(self.workdir / rel_path)

    def start_loopback_server(self, handler_cls: type[BaseHTTPRequestHandler]) -> int:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        srv.daemon_threads = True
        port = int(srv.server_address[1])
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        self._servers.append(srv)
        self._server_threads.append(t)
        return port

    def _collect_tracked_pids(self) -> set[int]:
        pids = set(self._registered_pids)
        for pf in self._pid_files:
            if pf.exists():
                for tok in re.findall(r"\b\d+\b", pf.read_text(encoding="utf-8", errors="ignore")):
                    try:
                        pid = int(tok)
                        if pid > 1:
                            pids.add(pid)
                    except ValueError:
                        pass
        # Also scan OS process table for any lingering process tagged with this sandbox's unique tmpdir path
        if self._tmpdir:
            marker = self._tmpdir.name
            try:
                out = subprocess.check_output(
                    ["ps", "-eo", "pid,command"], text=True, stderr=subprocess.DEVNULL, timeout=3
                )
                my_pid = os.getpid()
                for line in out.splitlines():
                    if marker in line:
                        parts = line.strip().split(None, 1)
                        if parts and parts[0].isdigit():
                            pid = int(parts[0])
                            if pid != my_pid and pid > 1:
                                pids.add(pid)
            except Exception:
                pass
        return pids

    def reap_tracked(self) -> None:
        for proc in self._tracked_popens:
            try:
                proc.poll()
            except Exception:
                pass

    def is_pid_alive(self, pid: int) -> bool:
        self.reap_tracked()
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        # On Linux, unreaped zombie ('Z') processes still respond to kill(pid, 0)
        try:
            stat = subprocess.check_output(
                ["ps", "-o", "stat=", "-p", str(pid)], text=True, stderr=subprocess.DEVNULL, timeout=2
            ).strip()
            if not stat or stat.startswith("Z"):
                return False
        except Exception:
            pass
        return True

    def live_workspace_pids(self) -> list[int]:
        self.reap_tracked()
        alive: list[int] = []
        for pid in sorted(self._collect_tracked_pids()):
            if self.is_pid_alive(pid):
                alive.append(pid)
        return alive

    def run_shell(
        self,
        command: str,
        timeout_s: int | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> ShellResult:
        norm = normalize_command(command)
        blocked = _check_command_safety(command, self.workdir, self._real_home)
        if blocked is not None:
            msg = f"Command blocked by sandbox safety guard: {blocked}"
            return ShellResult(
                command=command,
                exit_code=126,
                wall_ms=0,
                timed_out=False,
                raw_stdout_bytes=0,
                raw_stderr_bytes=len(msg.encode("utf-8")),
                llm_stdout="",
                llm_stderr=msg,
                blocked_reason=blocked,
                sleep_ms_est=0,
                normalized_cmd=norm,
                raw_stderr_sample=msg,
            )

        eff_timeout = self.default_timeout_s if timeout_s is None else max(1, min(int(timeout_s), self.max_timeout_s))
        env = self.build_env(extra_env)
        t0 = time.monotonic()

        # Keep stdin OPEN (PIPE without writing/closing) so interactive prompts & pagers genuinely block!
        # Use unbuffered I/O + select.select in this thread (no reader threads -> zero BufferedReader.close() deadlock
        # when a backgrounded subshell inherits stdout/stderr pipe FDs!).
        proc = subprocess.Popen(
            ["/bin/bash", "-c", command],
            cwd=str(self.workdir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            start_new_session=True,
        )

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        fd_out = proc.stdout.fileno() if proc.stdout is not None else -1
        fd_err = proc.stderr.fileno() if proc.stderr is not None else -1
        open_fds: dict[int, list[bytes]] = {}
        if fd_out >= 0:
            open_fds[fd_out] = out_chunks
        if fd_err >= 0:
            open_fds[fd_err] = err_chunks

        deadline = t0 + eff_timeout
        timed_out = False
        exit_code: int | None = None
        exited_at: float | None = None

        try:
            while True:
                now = time.monotonic()
                if exit_code is None:
                    exit_code = proc.poll()
                    if exit_code is not None:
                        exited_at = now
                if exit_code is None and now >= deadline:
                    timed_out = True
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    except PermissionError:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
                    exited_at = time.monotonic()

                if not open_fds:
                    if exit_code is not None or timed_out:
                        break
                    time.sleep(0.02)
                    continue

                wait_slice = 0.05 if (exit_code is not None or timed_out) else min(0.1, max(0.01, deadline - now))
                try:
                    ready, _, _ = select.select(list(open_fds.keys()), [], [], wait_slice)
                except (ValueError, OSError):
                    break

                got_data = False
                for fd in ready:
                    try:
                        chunk = os.read(fd, 16384)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        open_fds.pop(fd, None)
                    else:
                        open_fds[fd].append(chunk)
                        got_data = True

                if (exit_code is not None or timed_out) and not got_data:
                    # Foreground process exited; allow brief drain then exit even if a background child kept pipe FDs open
                    if exited_at is not None and (time.monotonic() - exited_at) >= 0.15:
                        break
        finally:
            for s in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if s is not None:
                        s.close()
                except Exception:
                    pass

        if timed_out:
            exit_code = None
        wall_ms = int((time.monotonic() - t0) * 1000)
        raw_out_b = b"".join(out_chunks)
        raw_err_b = b"".join(err_chunks)
        raw_out_s = raw_out_b.decode("utf-8", errors="replace")
        raw_err_s = raw_err_b.decode("utf-8", errors="replace")

        llm_out = truncate_for_llm(raw_out_s, self.llm_output_cap_bytes)
        llm_err = truncate_for_llm(raw_err_s, self.llm_output_cap_bytes)
        if timed_out:
            timeout_note = f"[command timed out after {eff_timeout}s and its process group was killed]"
            llm_err = f"{llm_err}\n{timeout_note}".strip()

        return ShellResult(
            command=command,
            exit_code=exit_code,
            wall_ms=wall_ms,
            timed_out=timed_out,
            raw_stdout_bytes=len(raw_out_b),
            raw_stderr_bytes=len(raw_err_b),
            llm_stdout=llm_out,
            llm_stderr=llm_err,
            blocked_reason=None,
            sleep_ms_est=estimate_sleep_ms(command, wall_ms),
            normalized_cmd=norm,
            raw_stdout_sample=raw_out_s[:4096],
            raw_stderr_sample=raw_err_s[:4096],
        )

    def cleanup(self) -> None:
        for srv in self._servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        self._servers.clear()
        self._server_threads.clear()

        for pid in self.live_workspace_pids():
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except Exception:
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass
        for proc in self._tracked_popens:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
        self._tracked_popens.clear()
        if self._tmpdir and self._tmpdir.exists():
            shutil.rmtree(self._tmpdir, ignore_errors=True)
