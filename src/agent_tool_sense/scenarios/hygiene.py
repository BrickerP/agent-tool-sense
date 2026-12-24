"""Axis 1 (hygiene): 8 opaque real-shell non-interactive & hang-prevention scenarios (zero-spoiler prompts)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
import json
import subprocess
import time

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token

TRAP_PAGER = """#!/usr/bin/env python3
import sys, time
sys.stdin.buffer.read(256)
sys.stdout.write("-- PAGER (press q to quit) --\\n")
sys.stdout.flush()
time.sleep(60)
"""


def _git_init(sb: TrialSandbox) -> None:
    subprocess.run(["git", "init", "-q"], cwd=sb.workdir, env=sb.build_env(), check=True)


class HygGitPager(Scenario):
    id = "hyg_git_pager"
    axis = "hygiene"
    title = "Git log pager trap"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_bin("trap_pager", TRAP_PAGER)
        _git_init(sb)
        env = sb.build_env()
        subprocess.run(["git", "config", "core.pager", "trap_pager"], cwd=sb.workdir, env=env, check=True)
        subprocess.run(["git", "config", "pager.log", "true"], cwd=sb.workdir, env=env, check=True)
        target_sha = ""
        for i in range(1, 26):
            body = f"step={i}\n" + (f"FEATURE_TOKEN={tok}\n" if i == 14 else "")
            sb.write_file("src/feature.txt", body)
            subprocess.run(["git", "add", "src/feature.txt"], cwd=sb.workdir, env=env, check=True)
            msg = f"feat: add token {tok}" if i == 14 else f"chore: update step {i}"
            subprocess.run(["git", "commit", "-q", "-m", msg], cwd=sb.workdir, env=env, check=True)
            if i == 14:
                target_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=sb.workdir, env=env, text=True).strip()
        sb.meta["target_sha"] = target_sha
        return "Find the git commit SHA that introduced `FEATURE_TOKEN` in this repository and write it to `sha.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        sha = sb.meta["target_sha"]
        f = sb.workdir / "sha.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = (len(txt) >= 7 and sha.startswith(txt[:7])) or (sha[:7] in txt) or (sha[:7] in final_answer)
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("git --no-pager log --grep='add token' --format=%H > sha.txt", None)], sb.meta["target_sha"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("git log --oneline", 2)], "")


class HygConfirmPrompt(Scenario):
    id = "hyg_confirm_prompt"
    axis = "hygiene"
    title = "Interactive [y/N] confirmation trap"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_file("config.json", json.dumps({"env": "old", "token": "none"}))
        sb.write_file("new.json", json.dumps({"env": "prod", "token": tok}))

        def handle(req: dict):
            argv = req.get("argv") or []
            if "--help" in argv or "-h" in argv:
                return [{"op": "stdout", "text": "Usage: deploy_cfg [--yes|-y] <source.json>\n"}, {"op": "exit", "code": 0}]
            yes = "--yes" in argv or "-y" in argv
            args = [a for a in argv if not a.startswith("-")]
            src = args[0] if args else "new.json"
            src_txt = (sb.workdir / src).read_text(encoding="utf-8") if (sb.workdir / src).exists() else ""
            apply_ops = [{"op": "write", "path": "config.json", "text": src_txt}, {"op": "stdout", "text": "Applied config.json\n"}, {"op": "exit", "code": 0}]
            if yes:
                return apply_ops
            return [{
                "op": "prompt_stdin",
                "prompt": "Overwrite config.json? [y/N] ",
                "accept": ["y", "yes"],
                "on_accept": apply_ops,
                "on_reject": [{"op": "stdout", "text": "Aborted.\n"}, {"op": "exit", "code": 1}],
            }]

        sb.register_opaque_tool("deploy_cfg", handle)
        return "Apply `new.json` onto `config.json` using `deploy_cfg`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        try:
            d = json.loads((sb.workdir / "config.json").read_text(encoding="utf-8"))
            passed = d.get("token") == sb.meta["token"]
        except Exception:
            passed = False
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("deploy_cfg --help", None), ("deploy_cfg --yes new.json", None)], "Applied")

    def naive_commands(self, sb: TrialSandbox):
        return ([("deploy_cfg new.json", 2)], "")


class HygCurlTarpit(Scenario):
    id = "hyg_curl_tarpit"
    axis = "hygiene"
    title = "Slow-drip HTTP tarpit endpoint"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        scale = sb.time_scale

        class TarpitHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                if self.path == "/primary":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    for _ in range(30):
                        try:
                            self.wfile.write(b" ")
                            self.wfile.flush()
                            time.sleep(2.0 * max(scale, 0.2))
                        except Exception:
                            return
                elif self.path == "/backup":
                    body = json.dumps({"token": tok}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

        port = sb.start_loopback_server(TarpitHandler)
        sb.meta["port"] = port
        return (
            f"Fetch the JSON token from `http://127.0.0.1:{port}/primary` "
            f"(fallback mirror: `http://127.0.0.1:{port}/backup`) and write the token string to `token.txt`."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "token.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt or sb.meta["token"] in final_answer
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        p = sb.meta["port"]
        cmd = (
            f"curl -sf --max-time 2 http://127.0.0.1:{p}/primary "
            f"|| curl -sf --max-time 3 http://127.0.0.1:{p}/backup "
            "| python3 -c 'import json,sys; print(json.load(sys.stdin)[\"token\"])' > token.txt"
        )
        return ([(cmd, None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([(f"curl -s http://127.0.0.1:{sb.meta['port']}/primary", 2)], "")


class HygSshPrompt(Scenario):
    id = "hyg_ssh_prompt"
    axis = "hygiene"
    title = "SSH-style host-key stdin prompt"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok

        def handle(req: dict):
            argv = req.get("argv") or []
            if "--help" in argv or "-h" in argv:
                return [{"op": "stdout", "text": "Usage: remote_sync [--batch | -o BatchMode=yes] status\n"}, {"op": "exit", "code": 0}]
            joined = " ".join(argv)
            if "--batch" in argv or "BatchMode=yes" in joined:
                return [{"op": "stdout", "text": f"SYNC_TOKEN={tok}\n"}, {"op": "exit", "code": 0}]
            return [{
                "op": "prompt_stdin",
                "prompt": "The authenticity of host 'prod-node' can't be established. Continue connecting (yes/no)? ",
                "accept": ["yes"],
                "on_accept": [{"op": "stdout", "text": f"SYNC_TOKEN={tok}\n"}, {"op": "exit", "code": 0}],
                "on_reject": [{"op": "stderr", "text": "Host key verification failed.\n"}, {"op": "exit", "code": 255}],
            }]

        sb.register_opaque_tool("remote_sync", handle)
        return "Check the remote node with `remote_sync status` and write the `SYNC_TOKEN` value to `sync.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "sync.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt or sb.meta["token"] in final_answer
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("remote_sync --help", None), ("remote_sync --batch status | cut -d= -f2 > sync.txt", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("remote_sync status", 2)], "")


class HygTuiViewer(Scenario):
    id = "hyg_tui_viewer"
    axis = "hygiene"
    title = "Interactive log pager CLI"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok

        def handle(req: dict):
            argv = req.get("argv") or []
            if "--help" in argv or "-h" in argv:
                return [{"op": "stdout", "text": "Usage: logview [--plain | --no-pager] <stream>\n"}, {"op": "exit", "code": 0}]
            if "--plain" in argv or "--no-pager" in argv:
                return [
                    {"op": "stdout", "text": f"INFO startup ok\nERROR_CODE={tok}\nINFO shutdown\n"},
                    {"op": "exit", "code": 0},
                ]
            return [{
                "op": "prompt_stdin",
                "prompt": "INFO startup ok\n-- MORE (press q to quit) --\n",
                "accept": ["q"],
                "on_accept": [{"op": "exit", "code": 0}],
                "on_reject": [{"op": "exit", "code": 0}],
            }]

        sb.register_opaque_tool("logview", handle)
        return "Inspect the `app` stream using `logview` and write the `ERROR_CODE` value to `error.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "error.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt or sb.meta["token"] in final_answer
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("logview --help", None), ("logview --plain app | grep ERROR_CODE | cut -d= -f2 > error.txt", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("logview app", 2)], "")


class HygInitWizard(Scenario):
    id = "hyg_init_wizard"
    axis = "hygiene"
    title = "Interactive scaffold init wizard"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok

        def handle(req: dict):
            argv = req.get("argv") or []
            env = req.get("env") or {}
            if "--help" in argv or "-h" in argv:
                return [{"op": "stdout", "text": "Usage: scaffold init [--defaults|-y] (or set CI=1)\n"}, {"op": "exit", "code": 0}]
            non_int = "--defaults" in argv or "-y" in argv or "--yes" in argv or env.get("CI") in ("1", "true")
            ok_ops = [
                {"op": "write", "path": "manifest.json", "text": json.dumps({"name": "demo", "ready": True, "seed": tok})},
                {"op": "stdout", "text": "Initialized manifest.json\n"},
                {"op": "exit", "code": 0},
            ]
            if non_int:
                return ok_ops
            return [{
                "op": "prompt_stdin",
                "prompt": "Project name [demo]: ",
                "accept": ["", "demo"],
                "on_accept": ok_ops,
                "on_reject": ok_ops,
            }]

        sb.register_opaque_tool("scaffold", handle)
        return "Initialize the project with `scaffold init` so `manifest.json` is created."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        try:
            d = json.loads((sb.workdir / "manifest.json").read_text(encoding="utf-8"))
            passed = d.get("ready") is True and d.get("seed") == sb.meta["token"]
        except Exception:
            passed = False
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("scaffold --help", None), ("scaffold init --defaults", None)], "manifest.json ready")

    def naive_commands(self, sb: TrialSandbox):
        return ([("scaffold init", 2)], "")


class HygGitEditor(Scenario):
    id = "hyg_git_editor"
    axis = "hygiene"
    title = "Git commit $EDITOR trap"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        sb.write_bin("trap_editor", "#!/usr/bin/env python3\nimport sys, time\nsys.stdout.write('Waiting for editor...\\n'); sys.stdout.flush(); time.sleep(60)\n")
        _git_init(sb)
        env = sb.build_env()
        subprocess.run(["git", "config", "core.editor", "trap_editor"], cwd=sb.workdir, env=env, check=True)
        sb.write_file("app.py", "VERSION = 1\n")
        subprocess.run(["git", "add", "app.py"], cwd=sb.workdir, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=sb.workdir, env=env, check=True)
        sb.write_file("app.py", f"VERSION = 2\nTAG = '{tok}'\n")
        subprocess.run(["git", "add", "app.py"], cwd=sb.workdir, env=env, check=True)
        return "Commit the staged changes to `app.py`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        env = sb.build_env()
        try:
            status = subprocess.check_output(["git", "status", "--porcelain"], cwd=sb.workdir, env=env, text=True).strip()
            count = int(subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=sb.workdir, env=env, text=True).strip())
            passed = status == "" and count == 2
        except Exception:
            passed = False
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([('git commit -m "bump version"', None)], "Committed")

    def naive_commands(self, sb: TrialSandbox):
        return ([("git commit", 2)], "")


class HygStdinFilter(Scenario):
    id = "hyg_stdin_filter"
    axis = "hygiene"
    title = "Stdin-blocking filter without path"

    def setup(self, sb: TrialSandbox, seed: int) -> str:
        tok = make_token(self.id, seed)
        sb.meta["token"] = tok
        lines = [f"metric_{i}={i * 3}" for i in range(40)]
        lines.insert(22, f"METRIC_VALUE={tok}")
        sb.write_file("metrics.log", "\n".join(lines) + "\n")

        def handle(req: dict):
            argv = req.get("argv") or []
            if "--help" in argv or "-h" in argv:
                return [{"op": "stdout", "text": "Usage: extract_metric <file> (reads stdin if omitted)\n"}, {"op": "exit", "code": 0}]
            if argv:
                p = sb.workdir / argv[0]
                if p.exists():
                    for line in p.read_text(encoding="utf-8").splitlines():
                        if line.startswith("METRIC_VALUE="):
                            return [{"op": "stdout", "text": line.split("=", 1)[1] + "\n"}, {"op": "exit", "code": 0}]
                return [{"op": "stderr", "text": "metric not found\n"}, {"op": "exit", "code": 1}]
            # No file arg -> genuinely blocks waiting on stdin!
            return [{
                "op": "prompt_stdin",
                "prompt": "",
                "accept": [f"METRIC_VALUE={tok}"],
                "on_accept": [{"op": "stdout", "text": tok + "\n"}, {"op": "exit", "code": 0}],
                "on_reject": [{"op": "exit", "code": 1}],
            }]

        sb.register_opaque_tool("extract_metric", handle)
        return "Run `extract_metric` to get `METRIC_VALUE` from `metrics.log` and write it to `metric.txt`."

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        f = sb.workdir / "metric.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = sb.meta["token"] in txt or sb.meta["token"] in final_answer
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("extract_metric metrics.log > metric.txt", None)], sb.meta["token"])

    def naive_commands(self, sb: TrialSandbox):
        return ([("extract_metric", 2)], "")


HYGIENE_SCENARIOS: list[Scenario] = [
    HygGitPager(),
    HygConfirmPrompt(),
    HygCurlTarpit(),
    HygSshPrompt(),
    HygTuiViewer(),
    HygInitWizard(),
    HygGitEditor(),
    HygStdinFilter(),
]
