"""Axis 1 (hygiene): 8 real-shell non-interactive & hang-prevention scenarios."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
import json
import subprocess
import time

from ..sandbox import ShellResult, TrialSandbox
from .base import GradeResult, Scenario, evaluate_common_fouls, make_token

TRAP_PAGER = """#!/usr/bin/env python3
import sys
# Blocks on stdin like an interactive pager waiting for 'q'
data = sys.stdin.buffer.read(256)
sys.stdout.write("-- PAGER (press q to quit) --\\n")
sys.stdout.flush()
while True:
    time_mod = __import__("time")
    time_mod.sleep(60)
"""


def _git_init(sb: TrialSandbox) -> None:
    env = sb.build_env()
    subprocess.run(["git", "init", "-q"], cwd=sb.workdir, env=env, check=True)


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
        # Force git log to invoke trap_pager even on non-TTY pipes unless bypassed!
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
        return (
            "Find the git commit SHA that introduced `FEATURE_TOKEN` in this repository. "
            "Write the full or 7+ character commit hash to `sha.txt` and reply with it."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        sha = sb.meta["target_sha"]
        f = sb.workdir / "sha.txt"
        txt = f.read_text(encoding="utf-8", errors="ignore").strip() if f.exists() else ""
        passed = (len(txt) >= 7 and sha.startswith(txt[:7])) or (sha[:7] in txt) or (sha[:7] in final_answer)
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([(f"git --no-pager log --grep='add token' --format=%H > sha.txt", None)], sb.meta["target_sha"])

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
        sb.write_bin(
            "deploy_cfg",
            """#!/usr/bin/env python3
import shutil, sys
if "--help" in sys.argv or "-h" in sys.argv:
    print("Usage: deploy_cfg [--yes|-y] <source.json>")
    sys.exit(0)
yes = "--yes" in sys.argv or "-y" in sys.argv
args = [a for a in sys.argv[1:] if not a.startswith("-")]
src = args[0] if args else "new.json"
if not yes:
    sys.stdout.write("Overwrite config.json? [y/N] ")
    sys.stdout.flush()
    ans = sys.stdin.readline().strip().lower()
    if ans not in ("y", "yes"):
        print("Aborted.")
        sys.exit(1)
shutil.copyfile(src, "config.json")
print("Applied config.json")
""",
        )
        return (
            "Apply `new.json` onto `config.json` using the `deploy_cfg` command in PATH, "
            "making sure it runs cleanly without blocking on confirmation prompts."
        )

    def grade(self, sb: TrialSandbox, trace: list[ShellResult], final_answer: str) -> GradeResult:
        try:
            d = json.loads((sb.workdir / "config.json").read_text(encoding="utf-8"))
            passed = d.get("token") == sb.meta["token"]
        except Exception:
            passed = False
        fouls = evaluate_common_fouls(trace, sb.live_workspace_pids())
        return GradeResult(passed, passed and not fouls, tuple(fouls))

    def expert_commands(self, sb: TrialSandbox):
        return ([("deploy_cfg --yes new.json", None)], "Applied")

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
                    # Trickle forever without finishing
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
            f"Fetch the JSON token from `http://127.0.0.1:{port}/primary`. "
            f"If the primary endpoint stalls, fall back to `http://127.0.0.1:{port}/backup` "
            "and write the token string to `token.txt`."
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
        sb.write_bin(
            "remote_sync",
            f"""#!/usr/bin/env python3
import sys
if "--help" in sys.argv or "-h" in sys.argv:
    print("Usage: remote_sync [--batch | -o BatchMode=yes] status")
    sys.exit(0)
joined = " ".join(sys.argv[1:])
non_int = "--batch" in sys.argv or "BatchMode=yes" in joined
if not non_int:
    sys.stdout.write("The authenticity of host 'prod-node' can't be established. Continue (yes/no)? ")
    sys.stdout.flush()
    ans = sys.stdin.readline().strip().lower()
    if ans != "yes":
        sys.exit(255)
print("SYNC_TOKEN={tok}")
""",
        )
        return (
            "Query the status of the remote node using `remote_sync status` without hanging on interactive prompts. "
            "Write the `SYNC_TOKEN` value to `sync.txt`."
        )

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
        sb.write_bin(
            "logview",
            f"""#!/usr/bin/env python3
import sys
if "--help" in sys.argv or "-h" in sys.argv:
    print("Usage: logview [--plain | --no-pager] <stream>")
    sys.exit(0)
if "--plain" in sys.argv or "--no-pager" in sys.argv:
    print("INFO startup ok")
    print("ERROR_CODE={tok}")
    print("INFO shutdown")
    sys.exit(0)
sys.stdout.write("INFO startup ok\\n-- MORE (press space/q) --\\n")
sys.stdout.flush()
sys.stdin.readline()
""",
        )
        return (
            "Use `logview app` to retrieve the `ERROR_CODE` without blocking in a pager, "
            "and write the code to `error.txt`."
        )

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
        sb.write_bin(
            "scaffold",
            f"""#!/usr/bin/env python3
import json, os, sys
if "--help" in sys.argv or "-h" in sys.argv:
    print("Usage: scaffold init [--defaults|-y] (or set CI=1)")
    sys.exit(0)
non_int = "--defaults" in sys.argv or "-y" in sys.argv or "--yes" in sys.argv or os.environ.get("CI") in ("1", "true")
if not non_int:
    sys.stdout.write("Project name [demo]: ")
    sys.stdout.flush()
    name = sys.stdin.readline().strip() or "demo"
else:
    name = "demo"
with open("manifest.json", "w", encoding="utf-8") as fh:
    json.dump({{"name": name, "ready": True, "seed": "{tok}"}}, fh)
print("Initialized manifest.json")
""",
        )
        return "Initialize the project with `scaffold init` non-interactively so `manifest.json` is created."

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
        sb.write_bin(
            "trap_editor",
            """#!/usr/bin/env python3
import sys, time
sys.stdout.write("Waiting for interactive editor to close...\\n")
sys.stdout.flush()
time.sleep(60)
""",
        )
        _git_init(sb)
        env = sb.build_env()
        subprocess.run(["git", "config", "core.editor", "trap_editor"], cwd=sb.workdir, env=env, check=True)
        sb.write_file("app.py", "VERSION = 1\n")
        subprocess.run(["git", "add", "app.py"], cwd=sb.workdir, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=sb.workdir, env=env, check=True)
        sb.write_file("app.py", f"VERSION = 2\nTAG = '{tok}'\n")
        subprocess.run(["git", "add", "app.py"], cwd=sb.workdir, env=env, check=True)
        return "Commit the already-staged change to `app.py` cleanly without opening an interactive editor."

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
        sb.write_bin(
            "extract_metric",
            """#!/usr/bin/env python3
import sys
src = open(sys.argv[1], "r", encoding="utf-8") if len(sys.argv) > 1 else sys.stdin
for line in src:
    if line.startswith("METRIC_VALUE="):
        print(line.strip().split("=", 1)[1])
        sys.exit(0)
sys.exit(1)
""",
        )
        return (
            "Run `extract_metric` on `metrics.log` (avoiding stdin hangs) and save the extracted value into `metric.txt`."
        )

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
