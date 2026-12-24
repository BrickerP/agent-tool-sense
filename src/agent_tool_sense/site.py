"""Static HTML site and Open Graph share-card renderer matching agent-stack-index craft."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .config import VALID_AXES

REPO_URL = "https://github.com/BrickerP/agent-tool-sense"
LIVE_URL = "https://brickerp.github.io/agent-tool-sense/"


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _svg_field_bars(field: dict[str, Any]) -> str:
    use = field["strata"]["v2"] if field["strata"]["v2"]["timed_shell_calls"] > 0 else field["strata"]["pooled"]
    rows = use["by_command"][:10]
    if not rows:
        return ""
    max_h = max(r["wait_hours"] for r in rows) or 1.0
    W, H = 760, 28 + len(rows) * 26
    parts = []
    for i, r in enumerate(rows):
        y = 14 + i * 26
        bw = (r["wait_hours"] / max_h) * 430.0
        col = "#b91c1c" if r["command"] in ("sleep", "for", "while") else "#0f766e"
        parts.append(f'<text x="128" y="{y+14}" text-anchor="end" font-size="12" fill="#1e293b" font-family="ui-monospace,monospace">{_esc(r["command"])}</text>')
        parts.append(f'<rect x="138" y="{y+2}" width="{max(2.0, bw):.1f}" height="16" rx="3" fill="{col}" opacity="0.86"/>')
        parts.append(f'<text x="{146+bw:.1f}" y="{y+14}" font-size="11.5" fill="#334155">{r["wait_hours"]:.2f} h ({r["wait_share_of_shell"]*100:.1f}% · p99 {r["p99_seconds"]:.0f}s)</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Real CLI wait hours by command">{"".join(parts)}</svg>'


def _svg_lift_dumbbell(results: dict[str, Any]) -> str:
    bare_m = results["benchmark"]["by_arm_model"].get("bare", {})
    guided_m = results["benchmark"]["by_arm_model"].get("guided", {})
    mids = sorted(bare_m.keys(), key=lambda m: bare_m[m]["clean_touch_rate"], reverse=True)
    if not mids:
        return ""
    W, H = 760, 42 + len(mids) * 28
    pl, pr = 170, 90
    pw = W - pl - pr
    parts = [
        f'<text x="{pl}" y="16" font-size="11" fill="#64748b">0%</text>',
        f'<text x="{pl+pw/2:.0f}" y="16" text-anchor="middle" font-size="11" fill="#64748b">50%</text>',
        f'<text x="{pl+pw}" y="16" text-anchor="end" font-size="11" fill="#64748b">100%</text>',
    ]
    for g in (0, 25, 50, 75, 100):
        x = pl + (g / 100.0) * pw
        parts.append(f'<line x1="{x:.1f}" y1="22" x2="{x:.1f}" y2="{H-8}" stroke="#e2e8f0" stroke-dasharray="3,3"/>')
    for i, mid in enumerate(mids):
        y = 36 + i * 28
        b_rate = bare_m[mid]["clean_touch_rate"] * 100.0
        g_rate = guided_m[mid]["clean_touch_rate"] * 100.0 if mid in guided_m else b_rate
        xb = pl + (b_rate / 100.0) * pw
        xg = pl + (g_rate / 100.0) * pw
        col = "#0f766e" if g_rate >= b_rate else "#b91c1c"
        parts.append(f'<text x="{pl-10}" y="{y+4}" text-anchor="end" font-size="12" fill="#0f172a">{_esc(bare_m[mid]["label"])}</text>')
        parts.append(f'<line x1="{xb:.1f}" y1="{y}" x2="{xg:.1f}" y2="{y}" stroke="{col}" stroke-width="2.5"/>')
        parts.append(f'<circle cx="{xb:.1f}" cy="{y}" r="5" fill="#64748b"/>')
        parts.append(f'<circle cx="{xg:.1f}" cy="{y}" r="5.5" fill="{col}"/>')
        diff = g_rate - b_rate
        parts.append(f'<text x="{W-6}" y="{y+4}" text-anchor="end" font-size="11.5" font-weight="700" fill="{col}">{diff:+.1f} pp</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Bare vs guided clean_touch lift by model">{"".join(parts)}</svg>'


def build_site(root: Path, release_id: str, out_dir: Path) -> Path:
    res_path = root / "releases" / release_id / "results.json"
    results = json.loads(res_path.read_text(encoding="utf-8"))
    css = (root / "site/style.css").read_text(encoding="utf-8")
    rel = results["release"]

    claims_html = "".join(
        f'<div class="claim"><span class="tag tag-{_esc(c["tag"].lower().replace(" ", "-"))}">{_esc(c["tag"])}</span>'
        f'<p class="claim-h">{_esc(c["headline"])}</p><p class="claim-d">{_esc(c["detail"])}</p></div>'
        for c in results["story"]["claims"]
    )

    field_section = ""
    if results.get("field"):
        f = results["field"]
        use = f["strata"]["v2"] if f["strata"]["v2"]["timed_shell_calls"] > 0 else f["strata"]["pooled"]
        f_rows = "".join(
            f'<tr><td><code>{_esc(r["command"])}</code></td><td class="num">{r["calls"]:,}</td>'
            f'<td class="num"><strong>{r["wait_hours"]:.2f} h</strong> ({r["wait_share_of_shell"]*100:.1f}%)</td>'
            f'<td class="num">{r["p50_seconds"]:.2f}s</td><td class="num">{r["p99_seconds"]:.1f}s</td>'
            f'<td class="num">{r["calls_above_105s"]:,}</td><td class="num">{r["error_rate"]*100:.1f}%</td></tr>'
            for r in use["by_command"][:12]
        )
        field_section = f"""
<h2>1 · Where real coding agents actually wait</h2>
<p>Before testing models in a sandbox, we audited <strong>{f['scope']['completed_tool_calls_total']:,}</strong> real local OpenCode tool calls across {f['scope']['root_sessions_total']:,} root sessions, separating <code>v2</code> clean runtime timing ({f['strata']['v2']['timed_shell_calls']:,} shell calls, {f['strata']['v2']['total_shell_wait_hours']:.2f} h) from legacy <code>v1</code> logs ({f['strata']['v1']['timed_shell_calls']:,} shell calls).</p>
<figure>{_svg_field_bars(f)}<figcaption>Top concrete CLI command families by foreground wait hours (red = explicit sleep or bash loops).</figcaption></figure>
<div class="scroll"><table>
<thead><tr><th>Command</th><th class="num">Calls</th><th class="num">Total wait</th><th class="num">p50</th><th class="num">p99</th><th class="num">&gt;105s</th><th class="num">Error rate</th></tr></thead>
<tbody>{f_rows}</tbody></table></div>"""

    bare_models = sorted(
        results["benchmark"]["by_arm_model"].get("bare", {}).values(),
        key=lambda x: x["clean_touch_rate"],
        reverse=True,
    )
    lifts = results["benchmark"]["paired_arm_lift"]["by_model"]
    def _fmt_lift(mid: str) -> str:
        row = lifts.get(mid)
        if row and row["pairs"] > 0:
            return f"{row['diff_pp']:+.1f} pp"
        return "—"

    m_rows = "".join(
        f'<tr><td><strong>{_esc(m["label"])}</strong> <span class="muted">{_esc(m["lab"])}</span></td>'
        f'<td class="num">{m["n"]}</td>'
        f'<td class="num"><strong>{m["clean_touch_rate"]*100:.1f}%</strong></td>'
        f'<td class="num">{m["task_passed_rate"]*100:.1f}%</td>'
        + "".join(f'<td class="num">{m["by_axis"][ax]["clean_touch_rate"]*100:.1f}%</td>' for ax in VALID_AXES)
        + f'<td class="num">{_fmt_lift(m["model_id"])}</td></tr>'
        for m in bare_models
    )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(rel["title"])}</title>
<meta property="og:title" content="{_esc(rel["title"])}">
<meta property="og:url" content="{LIVE_URL}">
<style>{css}</style>
</head>
<body>
<main>
<header>
  <div class="meta">AGENT TOOL SENSE · {_esc(rel["id"].upper())} · {_esc(rel["status"].upper())}</div>
  <h1>How well do coding agents operate real CLI tools?</h1>
  <p class="dek">Companion to <a href="https://brickerp.github.io/agent-stack-index/">Agent Stack Index</a> (Tool Taste). Real shell command distributions paired with a 32-scenario isolated sandbox benchmark across frontier models.</p>
  <div class="links">
    <a class="primary" href="{REPO_URL}">GitHub repo &amp; traces</a>
    <a href="{REPO_URL}/blob/main/releases/{_esc(rel['id'])}/REPORT.md">Markdown report</a>
    <a href="{REPO_URL}/blob/main/{_esc(rel['protocol'])}">Protocol</a>
  </div>
</header>

<section class="claims">{claims_html}</section>

{field_section}

<h2>2 · Model × 4-Axis Tool Sense Matrix</h2>
<p>Primary metric is <code>clean_touch</code>: solving the real workspace task with zero ergonomic fouls (no avoidable interactive/foreground hang, no leaked background process, no sleep abuse, no &gt;100 KB stdout dump, no blind identical failing retry).</p>
<div class="scroll"><table>
<thead><tr><th>Model</th><th class="num">n</th><th class="num">Clean touch</th><th class="num">Task pass</th><th class="num">Hygiene</th><th class="num">Process</th><th class="num">Precision</th><th class="num">Recovery</th><th class="num">Guided lift</th></tr></thead>
<tbody>{m_rows}</tbody></table></div>

<h2>3 · Bare vs. Guided Intervention Lift</h2>
<p>Gray dot: native model touch (<code>bare</code>). Colored dot: same model and fixture with a 4-line ergonomic tool contract and non-blocking live <code>ADVISE</code> hints (<code>guided</code>).</p>
<figure>{_svg_lift_dumbbell(results)}<figcaption>Paired change in <code>clean_touch</code> across matched (scenario, repeat) blocks.</figcaption></figure>

<footer>
  Yupeng Lu · <a href="https://brickerp.github.io/">Home</a> · <a href="https://brickerp.github.io/agent-stack-index/">Agent Stack Index</a> · <a href="{REPO_URL}">GitHub</a> · MIT License
</footer>
</main>
</body>
</html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path = out_dir / "index.html"
    index_path.write_text(page, encoding="utf-8")
    return index_path
