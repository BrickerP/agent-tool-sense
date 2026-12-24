"""Strictly anonymized, v2/v1-stratified CLI field telemetry extractor for local OpenCode logs.

Zero PII: emits ONLY canonical public CLI command families, numeric counts, duration
quantiles, error rates, and anonymous streak summaries. Verified by assert_privacy_clean().
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

DEFAULT_OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"

FORBIDDEN_PATTERNS = [
    re.compile(r"/Users/", re.I),
    re.compile(r"/home/[a-z0-9._-]+/", re.I),
    re.compile(r"\bses_[a-zA-Z0-9]+\b"),
    re.compile(r"\bmsg_[a-zA-Z0-9]+\b"),
    re.compile(r"baidu", re.I),
    re.compile(r"@gmail\.com", re.I),
    re.compile(r"https?://", re.I),
    re.compile(r"sk-[a-zA-Z0-9]{10,}"),
]

PUBLIC_CLI_FAMILIES = {
    "sleep", "for", "while", "until",
    "git", "gh", "python", "python3", "pytest", "pip", "pip3", "uv", "poetry",
    "node", "npm", "pnpm", "npx", "yarn", "bun", "tsc", "vite", "next", "vitest", "jest", "playwright",
    "cargo", "rustc", "go", "make", "cmake", "mvn", "gradle", "xcodebuild", "swift", "lean", "lake",
    "docker", "kubectl", "helm", "terraform", "aws", "cf", "wrangler", "stripe",
    "ssh", "scp", "rsync", "curl", "wget",
    "rg", "grep", "find", "fd", "ls", "cat", "head", "tail", "sed", "awk", "wc", "sort", "jq", "tree", "diff", "cmp",
    "cp", "mv", "rm", "mkdir", "chmod", "touch", "ln", "tar", "zip", "unzip",
    "ps", "lsof", "kill", "pkill", "pgrep", "sqlite3", "psql", "mysql", "redis-cli",
    "bash", "sh", "zsh", "source", "sips", "ffmpeg", "pdftoppm", "pdflatex", "xelatex",
    "chrome-use", "browser-use", "agent-desktop", "codex", "claude", "opencode", "agy", "codegraph", "icode-cli",
}


def assert_privacy_clean(payload: Any) -> None:
    """Reject any accidental path, session ID, URL, email, or secret leak."""
    raw = json.dumps(payload, ensure_ascii=False)
    for pat in FORBIDDEN_PATTERNS:
        m = pat.search(raw)
        if m:
            raise ValueError(f"privacy audit failed: matched {pat.pattern!r} -> {m.group(0)!r}")


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(len(sorted_vals) * p))
    return round(sorted_vals[idx], 3)


def extract_primary_command(cmd_str: str) -> tuple[str, list[str]]:
    """Classify a shell command into a canonical public CLI family and structural tags."""
    if not cmd_str or not cmd_str.strip():
        return ("<empty>", [])
    s = cmd_str.strip()
    tags: list[str] = []
    if re.search(r"\bsleep\s+\d", s):
        tags.append("contains_sleep")
    if re.search(r"(?:^|[;&|]\s*)(?:while|for|until)\b", s):
        tags.append("contains_loop")
    if "<<" in s:
        tags.append("heredoc")
    if "|" in s:
        tags.append("pipe")
    if "&&" in s or ";" in s:
        tags.append("chained")

    chosen: str | None = None
    for seg in re.split(r"\s*(?:&&|;|\n)\s*", s):
        seg = seg.strip()
        if not seg or seg.startswith("#"):
            continue
        toks = seg.split()
        while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            toks.pop(0)
        if not toks:
            continue
        head = Path(toks[0].strip("'\"")).name.lower()
        if head in ("cd", "export", "set", "unset", "true", "echo", "printf"):
            continue
        if head in ("env", "rtk", "sudo", "nohup", "time", "timeout") and len(toks) > 1:
            rest = toks[1:]
            while rest and (
                rest[0].startswith("-")
                or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", rest[0])
                or rest[0].isdigit()
            ):
                rest.pop(0)
            if rest:
                head = Path(rest[0].strip("'\"")).name.lower()
        if head == "python3":
            head = "python"
        elif head == "pip3":
            head = "pip"
        if head in PUBLIC_CLI_FAMILIES:
            chosen = head
            break
        if head.endswith(".sh") or head.endswith(".py") or head.endswith(".js") or head.endswith(".mjs"):
            chosen = f"<script:{head.rsplit('.', 1)[-1]}>"
            break
        chosen = "<other_local_bin>"
        break
    if chosen is None:
        chosen = "<cd/echo/var_only>"
    return chosen, tags


def _categorize_tool(name: str, inp: dict[str, Any] | None = None) -> str:
    n = (name or "").lower()
    if n == "execute" and isinstance(inp, dict) and "code" in inp and "command" not in inp and "cmd" not in inp:
        return "Web / Browser"
    if any(k in n for k in ("bash", "shell", "command", "terminal", "run_")) or (
        "exec" in n and not (isinstance(inp, dict) and "code" in inp and "command" not in inp)
    ):
        return "Shell / CLI Execution"
    if any(k in n for k in ("read", "view", "cat", "glob", "list", "ls")):
        return "File Read & Listing"
    if any(k in n for k in ("edit", "write", "patch", "replace", "multi")):
        return "File Edit & Write"
    if any(k in n for k in ("grep", "search", "find", "ripgrep", "codegraph")):
        return "Code Search"
    if any(k in n for k in ("web", "fetch", "browser", "chrome", "http", "url", "browse")):
        return "Web / Browser"
    return "MCP & Other Tools"


def _summarize_stratum(
    shell_durs: list[float],
    all_durs: list[float],
    cmd_durs: dict[str, list[float]],
    cmd_errs: Counter[str],
    tag_durs: dict[str, list[float]],
    cat_durs: dict[str, list[float]],
) -> dict[str, Any]:
    shell_durs_s = sorted(shell_durs)
    all_durs_s = sorted(all_durs)
    shell_hours = sum(shell_durs_s) / 3600.0
    all_hours = sum(all_durs_s) / 3600.0
    sub50ms = sum(1 for x in shell_durs_s if x < 0.05)

    by_command = []
    for cmd, vals in sorted(cmd_durs.items(), key=lambda kv: sum(kv[1]), reverse=True)[:25]:
        vs = sorted(vals)
        hrs = sum(vs) / 3600.0
        gt105 = [x for x in vs if x > 105.0]
        gt105_h = sum(gt105) / 3600.0
        by_command.append({
            "command": cmd,
            "calls": len(vs),
            "wait_hours": round(hrs, 2),
            "wait_share_of_shell": round(hrs / shell_hours, 4) if shell_hours else 0.0,
            "p50_seconds": _pct(vs, 0.50),
            "p90_seconds": _pct(vs, 0.90),
            "p99_seconds": _pct(vs, 0.99),
            "max_seconds": round(vs[-1], 1) if vs else 0.0,
            "calls_above_105s": len(gt105),
            "wait_hours_above_105s": round(gt105_h, 2),
            "error_rate": round(cmd_errs[cmd] / len(vs), 4) if vs else 0.0,
        })

    patterns = {}
    for tag in ("contains_sleep", "contains_loop", "pipe", "chained", "heredoc"):
        vs = sorted(tag_durs.get(tag, []))
        hrs = sum(vs) / 3600.0
        gt105 = [x for x in vs if x > 105.0]
        patterns[tag] = {
            "calls": len(vs),
            "wait_hours": round(hrs, 2),
            "wait_share": round(hrs / shell_hours, 4) if shell_hours else 0.0,
            "p50_seconds": _pct(vs, 0.50),
            "p99_seconds": _pct(vs, 0.99),
            "calls_above_105s": len(gt105),
            "wait_hours_above_105s": round(sum(gt105) / 3600.0, 2),
        }

    by_category = []
    for cat, vals in sorted(cat_durs.items(), key=lambda kv: sum(kv[1]), reverse=True):
        vs = sorted(vals)
        hrs = sum(vs) / 3600.0
        gt105 = [x for x in vs if x > 105.0]
        by_category.append({
            "category": cat,
            "calls": len(vs),
            "wait_hours": round(hrs, 2),
            "wait_share_of_total": round(hrs / all_hours, 4) if all_hours else 0.0,
            "p50_seconds": _pct(vs, 0.50),
            "p99_seconds": _pct(vs, 0.99),
            "calls_above_105s": len(gt105),
            "wait_hours_above_105s": round(sum(gt105) / 3600.0, 2),
        })

    hist_edges = [(0, 1), (1, 5), (5, 15), (15, 30), (30, 60), (60, 105), (105, 150), (150, 300), (300, 600), (600, 7201)]
    histogram = []
    for lo, hi in hist_edges:
        grp = [x for x in shell_durs_s if lo <= x < hi]
        label = f"{lo}-{hi}s" if hi < 7201 else "600s+"
        histogram.append({"bucket": label, "calls": len(grp), "wait_hours": round(sum(grp) / 3600.0, 2)})

    gt105_all = [x for x in shell_durs_s if x > 105.0]
    return {
        "timed_all_tool_calls": len(all_durs_s),
        "total_all_wait_hours": round(all_hours, 2),
        "timed_shell_calls": len(shell_durs_s),
        "total_shell_wait_hours": round(shell_hours, 2),
        "sub_50ms_shell_calls": sub50ms,
        "sub_50ms_shell_share": round(sub50ms / len(shell_durs_s), 4) if shell_durs_s else 0.0,
        "shell_quantiles_seconds": {
            "p50": _pct(shell_durs_s, 0.50),
            "p90": _pct(shell_durs_s, 0.90),
            "p95": _pct(shell_durs_s, 0.95),
            "p99": _pct(shell_durs_s, 0.99),
            "max": round(shell_durs_s[-1], 1) if shell_durs_s else 0.0,
        },
        "shell_above_105s": {
            "calls": len(gt105_all),
            "call_share": round(len(gt105_all) / len(shell_durs_s), 6) if shell_durs_s else 0.0,
            "wait_hours": round(sum(gt105_all) / 3600.0, 2),
            "wait_share": round((sum(gt105_all) / 3600.0) / shell_hours, 4) if shell_hours else 0.0,
        },
        "patterns": patterns,
        "by_command": by_command,
        "by_category": by_category,
        "histogram": histogram,
    }


def extract_field_telemetry(db_path: Path = DEFAULT_OPENCODE_DB) -> dict[str, Any]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = con.cursor()

    root_sids = {
        r[0]
        for r in cur.execute(
            "SELECT id FROM session_v2 WHERE parent_id IS NULL AND fork_session_id IS NULL AND time_archived IS NULL"
        )
    }
    sp_sids = {r[0] for r in cur.execute("SELECT DISTINCT session_id FROM session_part")}
    part_sids = {r[0] for r in cur.execute("SELECT DISTINCT session_id FROM part")}
    v2_sids = root_sids & sp_sids
    v1_sids = (root_sids & part_sids) - v2_sids

    strata_acc: dict[str, dict[str, Any]] = {}
    for k in ("v2", "v1", "pooled"):
        strata_acc[k] = {
            "shell_durs": [],
            "all_durs": [],
            "cmd_durs": defaultdict(list),
            "cmd_errs": Counter(),
            "tag_durs": defaultdict(list),
            "cat_durs": defaultdict(list),
        }

    streaks_ge3: list[dict[str, Any]] = []

    def process_stream(rows: Any, stratum_name: str, is_v2: bool) -> int:
        count = 0
        cur_sid = None
        prev_key = None
        clen = 0
        cdur = 0.0
        couts: set[str] = set()
        ccmd = ""
        ctool = ""

        def flush() -> None:
            nonlocal clen, cdur, couts, ccmd, ctool
            if clen >= 3:
                streaks_ge3.append({
                    "stratum": stratum_name,
                    "tool": _categorize_tool(ctool),
                    "command": ccmd,
                    "length": clen,
                    "wait_seconds": round(cdur, 2),
                    "unique_outputs": len(couts),
                })
            clen = 0
            cdur = 0.0
            couts = set()
            ccmd = ""
            ctool = ""

        for sid, raw in rows:
            try:
                d = json.loads(raw)
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            if not is_v2 and d.get("type") != "tool":
                continue
            st = d.get("state") or {}
            status = st.get("status")
            if status not in ("completed", "error"):
                continue
            tname = d.get("name") or d.get("tool") or "unknown"
            if tname in ("question", "subagent", "ask_user", "task"):
                continue
            meta = st.get("metadata") or {}
            is_bg = meta.get("status") == "running"
            tm = (d.get("time") or {}) if is_v2 else (st.get("time") or {})
            t0 = tm.get("ran") if is_v2 else tm.get("start")
            t1 = tm.get("completed") if is_v2 else tm.get("end")

            dur: float | None = None
            if not is_bg and isinstance(t0, (int, float)) and isinstance(t1, (int, float)) and t1 >= t0:
                cand = (t1 - t0) / 1000.0
                if 0.0 <= cand <= 7200.0:
                    dur = cand

            inp = st.get("input") if isinstance(st.get("input"), dict) else {}
            cat = _categorize_tool(tname, inp)
            is_shell = cat == "Shell / CLI Execution"
            cmd_label = cat
            if is_shell:
                cmd_str = str(inp.get("command") or inp.get("cmd") or "")
                cmd_label, tags = extract_primary_command(cmd_str)
                if dur is not None:
                    for key_name in (stratum_name, "pooled"):
                        acc = strata_acc[key_name]
                        acc["shell_durs"].append(dur)
                        acc["cmd_durs"][cmd_label].append(dur)
                        if status == "error":
                            acc["cmd_errs"][cmd_label] += 1
                        for tg in tags:
                            acc["tag_durs"][tg].append(dur)
            if dur is not None:
                for key_name in (stratum_name, "pooled"):
                    acc = strata_acc[key_name]
                    acc["all_durs"].append(dur)
                    acc["cat_durs"][cat].append(dur)
            count += 1

            if inp:
                inp_s = json.dumps(inp, sort_keys=True, ensure_ascii=False)
                content = st.get("content") if is_v2 else st.get("output")
                out_str = (
                    json.dumps(content, sort_keys=True, ensure_ascii=False)
                    if isinstance(content, (dict, list))
                    else str(content or st.get("error") or "")
                )
                out_sig = hashlib.sha256(out_str[:8000].encode("utf-8", "replace")).hexdigest()[:16]
                key = (sid, tname, inp_s)
                if sid != cur_sid:
                    flush()
                    cur_sid = sid
                    prev_key = None
                if key == prev_key:
                    clen += 1
                    cdur += dur or 0.0
                    couts.add(out_sig)
                else:
                    flush()
                    prev_key = key
                    clen = 1
                    cdur = dur or 0.0
                    couts = {out_sig}
                    ccmd = cmd_label
                    ctool = tname
            else:
                flush()
                prev_key = None
        flush()
        return count

    v2_total = process_stream(
        (
            (sid, raw)
            for sid, raw in cur.execute(
                "SELECT session_id, data FROM session_part WHERE type='tool' ORDER BY session_id, time_created, ordinal"
            )
            if sid in v2_sids
        ),
        "v2",
        is_v2=True,
    )
    v1_total = process_stream(
        (
            (sid, raw)
            for sid, raw in cur.execute(
                "SELECT session_id, data FROM part WHERE data LIKE '%\"type\"%\"tool\"%' ORDER BY session_id, time_created, id"
            )
            if sid in v1_sids
        ),
        "v1",
        is_v2=False,
    )
    con.close()

    streaks_sorted = sorted(streaks_ge3, key=lambda x: (-x["length"], -x["wait_seconds"]))
    changed = [s for s in streaks_sorted if s["unique_outputs"] >= 2]
    flat = [s for s in streaks_sorted if s["unique_outputs"] == 1]

    payload = {
        "schema": "agent_tool_sense_field_telemetry_v1",
        "privacy_guarantee": "Aggregated counts, public CLI command families, quantiles, error rates, and anonymous streak summaries only. Zero paths, IDs, URLs, prompts, arguments, or outputs.",
        "scope": {
            "root_sessions_total": len(v2_sids) + len(v1_sids),
            "v2_root_sessions": len(v2_sids),
            "v1_root_sessions": len(v1_sids),
            "completed_tool_calls_total": v2_total + v1_total,
            "v2_tool_calls": v2_total,
            "v1_tool_calls": v1_total,
        },
        "strata": {
            name: _summarize_stratum(
                acc["shell_durs"],
                acc["all_durs"],
                acc["cmd_durs"],
                acc["cmd_errs"],
                acc["tag_durs"],
                acc["cat_durs"],
            )
            for name, acc in strata_acc.items()
        },
        "exact_repeat_streaks_ge_3": {
            "total_streaks": len(streaks_sorted),
            "changed_output_streaks": len(changed),
            "flat_output_streaks": len(flat),
            "top_streaks": streaks_sorted[:15],
        },
    }
    assert_privacy_clean(payload)
    return payload
