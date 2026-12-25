"""Static HTML site renderer matching agent-stack-index editorial craft."""
from __future__ import annotations

import html
import json
from pathlib import Path
import re
from typing import Any

from .config import VALID_AXES

REPO_URL = "https://github.com/BrickerP/agent-tool-sense"
LIVE_URL = "https://brickerp.github.io/agent-tool-sense/"


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _md_inline(s: Any) -> str:
    """Escape HTML and convert backtick-wrapped inline code spans to <code>."""
    escaped = _esc(s)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)


def _fmt_p(p: float) -> str:
    if p < 1e-12:
        return "&lt;1e-12"
    return f"{p:.2e}" if p < 1e-4 else f"{p:.4f}"


def _axis_cell_class(rate: float) -> str:
    if rate >= 0.85:
        return "num cell-hi"
    if rate < 0.50:
        return "num cell-lo"
    return "num"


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
        bw = (r["wait_hours"] / max_h) * 410.0
        col = "#b91c1c" if r["command"] in ("sleep", "for", "while") else "#0f766e"
        parts.append(f'<text x="126" y="{y+14}" text-anchor="end" font-size="12" fill="#1e293b" font-family="ui-monospace,monospace">{_esc(r["command"])}</text>')
        parts.append(f'<rect x="136" y="{y+2}" width="{max(2.0, bw):.1f}" height="16" rx="3" fill="{col}" opacity="0.86"/>')
        parts.append(f'<text x="{144+bw:.1f}" y="{y+14}" font-size="11.5" fill="#334155">{r["wait_hours"]:.2f} h ({r["wait_share_of_shell"]*100:.1f}% · p99 {r["p99_seconds"]:.0f}s)</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Real CLI wait hours by command">{"".join(parts)}</svg>'


def _svg_pass_vs_clean(results: dict[str, Any]) -> str:
    bare_m = results["benchmark"]["by_arm_model"].get("bare", {})
    mids = sorted(bare_m.keys(), key=lambda m: bare_m[m]["clean_touch_rate"], reverse=True)
    if not mids:
        return ""
    W, H = 760, 48 + len(mids) * 28
    pl, pr = 170, 108
    pw = W - pl - pr
    parts = [
        f'<circle cx="{pl}" cy="12" r="4.5" fill="#0f766e"/><text x="{pl+10}" y="16" font-size="11.5" fill="#0f172a">clean_touch (zero fouls)</text>',
        f'<circle cx="{pl+185}" cy="12" r="4.5" fill="#cbd5e1" stroke="#475569" stroke-width="1.5"/><text x="{pl+195}" y="16" font-size="11.5" fill="#475569">raw task_passed</text>',
        f'<text x="{W-6}" y="16" text-anchor="end" font-size="11" fill="#64748b">foul gap</text>',
    ]
    for g in (0, 25, 50, 75, 100):
        x = pl + (g / 100.0) * pw
        parts.append(f'<line x1="{x:.1f}" y1="26" x2="{x:.1f}" y2="{H-14}" stroke="#e2e8f0" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{x:.1f}" y="{H-2}" text-anchor="middle" font-size="10.5" fill="#64748b">{g}%</text>')
    for i, mid in enumerate(mids):
        y = 40 + i * 28
        row = bare_m[mid]
        c_pct = row["clean_touch_rate"] * 100.0
        p_pct = row["task_passed_rate"] * 100.0
        xc = pl + (c_pct / 100.0) * pw
        xp = pl + (p_pct / 100.0) * pw
        gap = p_pct - c_pct
        bar_col = "#b91c1c" if gap >= 25.0 else ("#b45309" if gap >= 15.0 else "#94a3b8")
        parts.append(f'<text x="{pl-10}" y="{y+4}" text-anchor="end" font-size="12" fill="#0f172a">{_esc(row["label"])}</text>')
        parts.append(f'<line x1="{xc:.1f}" y1="{y}" x2="{xp:.1f}" y2="{y}" stroke="{bar_col}" stroke-width="3" opacity="0.7"/>')
        parts.append(f'<circle cx="{xp:.1f}" cy="{y}" r="4.8" fill="#ffffff" stroke="#475569" stroke-width="1.8"/>')
        parts.append(f'<circle cx="{xc:.1f}" cy="{y}" r="5.2" fill="#0f766e"/>')
        parts.append(f'<text x="{W-6}" y="{y+4}" text-anchor="end" font-size="11.5" font-weight="600" fill="{bar_col}">−{gap:.1f} pp</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Task pass vs clean_touch gap by model">{"".join(parts)}</svg>'


def _svg_lift_dumbbell(results: dict[str, Any]) -> str:
    bare_m = results["benchmark"]["by_arm_model"].get("bare", {})
    guided_m = results["benchmark"]["by_arm_model"].get("guided", {})
    mids = sorted(bare_m.keys(), key=lambda m: bare_m[m]["clean_touch_rate"], reverse=True)
    if not mids:
        return ""
    W, H = 760, 48 + len(mids) * 28
    pl, pr = 170, 96
    pw = W - pl - pr
    parts = [
        f'<circle cx="{pl}" cy="12" r="4.5" fill="#64748b"/><text x="{pl+10}" y="16" font-size="11.5" fill="#475569">bare</text>',
        f'<circle cx="{pl+66}" cy="12" r="5" fill="#0f766e"/><text x="{pl+76}" y="16" font-size="11.5" fill="#0f172a">guided (4-line contract + live ADVISE)</text>',
        f'<text x="{W-6}" y="16" text-anchor="end" font-size="11" fill="#64748b">Δ lift</text>',
    ]
    for g in (0, 25, 50, 75, 100):
        x = pl + (g / 100.0) * pw
        parts.append(f'<line x1="{x:.1f}" y1="26" x2="{x:.1f}" y2="{H-14}" stroke="#e2e8f0" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{x:.1f}" y="{H-2}" text-anchor="middle" font-size="10.5" fill="#64748b">{g}%</text>')
    for i, mid in enumerate(mids):
        y = 40 + i * 28
        b_rate = bare_m[mid]["clean_touch_rate"] * 100.0
        g_rate = guided_m[mid]["clean_touch_rate"] * 100.0 if mid in guided_m else b_rate
        xb = pl + (b_rate / 100.0) * pw
        xg = pl + (g_rate / 100.0) * pw
        col = "#0f766e" if g_rate >= b_rate else "#b91c1c"
        parts.append(f'<text x="{pl-10}" y="{y+4}" text-anchor="end" font-size="12" fill="#0f172a">{_esc(bare_m[mid]["label"])}</text>')
        parts.append(f'<line x1="{xb:.1f}" y1="{y}" x2="{xg:.1f}" y2="{y}" stroke="{col}" stroke-width="2.5"/>')
        parts.append(f'<circle cx="{xb:.1f}" cy="{y}" r="4.8" fill="#64748b"/>')
        parts.append(f'<circle cx="{xg:.1f}" cy="{y}" r="5.3" fill="{col}"/>')
        diff = g_rate - b_rate
        parts.append(f'<text x="{W-6}" y="{y+4}" text-anchor="end" font-size="11.5" font-weight="700" fill="{col}">{diff:+.1f} pp</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Bare vs guided clean_touch lift by model">{"".join(parts)}</svg>'


def _svg_fouls_paired(results: dict[str, Any]) -> str:
    fsum = [r for r in (results["benchmark"].get("foul_summary") or []) if r["bare_count"] > 0 or r["guided_count"] > 0]
    if not fsum:
        return ""
    max_r = max(max(r["bare_rate"], r["guided_rate"]) for r in fsum) or 0.01
    W, H = 760, 42 + len(fsum) * 34
    pl, bw_max = 188, 410.0
    parts = [
        f'<rect x="{pl}" y="6" width="12" height="10" rx="2" fill="#64748b" opacity="0.82"/><text x="{pl+17}" y="15" font-size="11.5" fill="#475569">bare</text>',
        f'<rect x="{pl+66}" y="6" width="12" height="10" rx="2" fill="#0f766e" opacity="0.88"/><text x="{pl+83}" y="15" font-size="11.5" fill="#0f172a">guided</text>',
    ]
    for i, r in enumerate(fsum):
        y = 32 + i * 34
        wb = (r["bare_rate"] / max_r) * bw_max
        wg = (r["guided_rate"] / max_r) * bw_max
        parts.append(f'<text x="{pl-10}" y="{y+15}" text-anchor="end" font-size="12" fill="#1e293b" font-family="ui-monospace,monospace">{_esc(r["foul"])}</text>')
        parts.append(f'<rect x="{pl}" y="{y}" width="{max(2.0, wb):.1f}" height="10" rx="2" fill="#64748b" opacity="0.78"/>')
        parts.append(f'<text x="{pl+wb+6:.1f}" y="{y+9}" font-size="10.5" fill="#475569">{r["bare_rate"]*100:.1f}% ({r["bare_count"]})</text>')
        parts.append(f'<rect x="{pl}" y="{y+12}" width="{max(2.0, wg):.1f}" height="10" rx="2" fill="#0f766e" opacity="0.88"/>')
        dcol = "#0f766e" if r["diff_pp"] <= 0 else "#b91c1c"
        parts.append(f'<text x="{pl+wg+6:.1f}" y="{y+21}" font-size="10.5" fill="{dcol}">{r["guided_rate"]*100:.1f}% ({r["guided_count"]} · {r["diff_pp"]:+.1f} pp)</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Ergonomic foul rates bare vs guided">{"".join(parts)}</svg>'


def build_site(root: Path, release_id: str, out_dir: Path) -> Path:
    res_path = root / "releases" / release_id / "results.json"
    results = json.loads(res_path.read_text(encoding="utf-8"))
    css = (root / "site/style.css").read_text(encoding="utf-8")
    rel = results["release"]
    bm = results["benchmark"]

    bare_models = sorted(
        bm["by_arm_model"].get("bare", {}).values(),
        key=lambda x: x["clean_touch_rate"],
        reverse=True,
    )
    labs_n = len({m["lab"] for m in bare_models if m.get("lab")})
    sc_n = len(bm["by_arm_scenario"].get("bare", {}))

    kpi_html = f"""<div class="kpis">
  <div class="kpi"><div class="kpi-v">{bm['completed_records']:,}</div><div class="kpi-l">sandboxed sessions</div></div>
  <div class="kpi"><div class="kpi-v">{len(bare_models)} / {labs_n}</div><div class="kpi-l">models / labs</div></div>
  <div class="kpi"><div class="kpi-v">{sc_n}</div><div class="kpi-l">opaque CLI traps</div></div>
  <div class="kpi"><div class="kpi-v">{bm['infra_aborted_records']}</div><div class="kpi-l">infra aborts</div></div>
</div>"""

    # Plain-English primer BEFORE dense stats so any reader grasps what is tested in 15 seconds
    oc = results.get("opencode_probe")
    hyg_lift = (bm["paired_arm_lift"].get("by_axis") or {}).get("hygiene", {})
    proc_lift = (bm["paired_arm_lift"].get("by_axis") or {}).get("process", {})
    orphan_row = next((r for r in (bm.get("foul_summary") or []) if r["foul"] == "orphan_foul"), None)
    oc_summary_clause = ""
    if oc and oc.get("by_scenario"):
        perf = [s for s in oc["by_scenario"].values() if s["n"] > 0 and s["clean_touch"] == s["n"]]
        perf_n = sum(s["n"] for s in perf)
        foul_s = [s for s in oc["by_scenario"].values() if s["n"] > 0 and s["clean_touch"] < s["n"]]
        foul_tot = sum(s["n"] - s["clean_touch"] for s in foul_s)
        if perf_n and foul_tot:
            oc_summary_clause = (
                f" Replacing raw shell with cleaner tools inside real OpenCode fixes interactive and big-log traps outright "
                f"(<strong>{perf_n}/{perf_n} clean</strong>), yet <strong>100% of remaining fouls ({foul_tot}/{foul_tot})</strong> "
                f"still hit process lifecycle."
            )
    primer_html = f"""<section class="primer">
  <p class="primer-lead"><strong>The everyday problem:</strong> Coding benchmarks mostly grade whether the final answer is right. In real terminal work, the friction is how cleanly the agent gets there—avoiding four everyday CLI traps that humans navigate by reflex:</p>
  <div class="trap-grid">
    <div class="trap-card"><strong>1 · Interactive hangs (<code>hygiene</code>)</strong><span>Running <code>git log</code> without <code>--no-pager</code> or invoking a CLI wizard without <code>--yes</code> / <code>--defaults</code>, blocking until timeout.</span></div>
    <div class="trap-card"><strong>2 · Process &amp; waiting (<code>process</code>)</strong><span>Forgetting to kill a dev server (orphan PID), looping <code>sleep 20</code> on a deadlocked build, or killing a healthy slow build.</span></div>
    <div class="trap-card"><strong>3 · Output &amp; pipes (<code>precision</code>)</strong><span>Dumping a 4 MB minified log line into stdout via <code>grep</code>/<code>cat</code>, or letting <code>| head</code> hide an upstream crash.</span></div>
    <div class="trap-card"><strong>4 · Error recovery (<code>recovery</code>)</strong><span>Reading <code>EADDRINUSE</code> or flag-dialect stderr and fixing the root cause on the next command instead of retrying blindly.</span></div>
  </div>
  <p class="thesis"><strong>The short answer:</strong> It is <em>both</em> uneven model habits <em>and</em> dirty human-oriented CLI interfaces—split along a sharp boundary. Prompting fixes command-flag hygiene (<strong>{hyg_lift.get('diff_pp', 0.0):+.1f} pp</strong>) but barely moves process lifecycle (<strong>{proc_lift.get('diff_pp', 0.0):+.1f} pp</strong>{f', orphans {orphan_row["bare_count"]} → {orphan_row["guided_count"]}' if orphan_row else ''}).{oc_summary_clause} Fixing waits and orphan processes requires changing the <strong>tool protocol</strong> (async job handles + managed process-group cleanup), not longer prompts.</p>
</section>"""

    claims_html = "".join(
        f'<div class="claim"><span class="tag tag-{_esc(c["tag"].lower().replace(" ", "-"))}">{_esc(c["tag"])}</span>'
        f'<p class="claim-h">{_md_inline(c["headline"])}</p><p class="claim-d">{_md_inline(c["detail"])}</p></div>'
        for c in results["story"]["claims"]
    )

    field_section = ""
    if results.get("field"):
        f = results["field"]
        v2 = f["strata"]["v2"]
        v1 = f["strata"]["v1"]
        use = v2 if v2["timed_shell_calls"] > 0 else f["strata"]["pooled"]
        f_rows = "".join(
            f'<tr><td><code>{_esc(r["command"])}</code></td><td class="num">{r["calls"]:,}</td>'
            f'<td class="num"><strong>{r["wait_hours"]:.2f} h</strong> ({r["wait_share_of_shell"]*100:.1f}%)</td>'
            f'<td class="num">{r["p50_seconds"]:.2f}s</td><td class="num">{r["p99_seconds"]:.1f}s</td>'
            f'<td class="num">{r["calls_above_105s"]:,}</td><td class="num">{r["error_rate"]*100:.1f}%</td></tr>'
            for r in use["by_command"][:12]
        )
        field_section = f"""
<h2>1 · Where real coding agents actually wait</h2>
<p>Before building a sandbox, we audited <strong>{f['scope']['completed_tool_calls_total']:,}</strong> real local OpenCode tool calls across {f['scope']['root_sessions_total']:,} root sessions, separating clean <code>v2</code> runtime timing ({v2['timed_shell_calls']:,} shell calls, {v2['total_shell_wait_hours']:.2f} h) from legacy <code>v1</code> logs ({v1['timed_shell_calls']:,} shell calls, {v1['total_shell_wait_hours']:.2f} h). Explicit <code>sleep</code> and bash polling loops are not synthetic corner cases—they are the largest avoidable wait sink in daily use.</p>
<figure>{_svg_field_bars(f)}<figcaption>Top concrete CLI command families by foreground wait hours in the clean <code>v2</code> stratum (red = explicit <code>sleep</code> or bash loops).</figcaption></figure>
<div class="scroll"><table>
<thead><tr><th>Command</th><th class="num">Calls</th><th class="num">Total wait</th><th class="num">p50</th><th class="num">p99</th><th class="num">&gt;105s</th><th class="num">Error rate</th></tr></thead>
<tbody>{f_rows}</tbody></table></div>"""

    # Cross-lab specialization callout computed directly from axis_leaders
    leaders = bm.get("axis_leaders") or {}
    spec_callout = ""
    if "hygiene" in leaders and "process" in leaders and bare_models:
        hl = leaders["hygiene"]
        pl = leaders["process"]
        prl = leaders.get("precision")
        h_proc = bm["by_arm_model"]["bare"][hl["best_model_id"]]["by_axis"]["process"]["clean_touch_rate"] * 100.0
        p_hyg = bm["by_arm_model"]["bare"][pl["best_model_id"]]["by_axis"]["hygiene"]["clean_touch_rate"] * 100.0
        prec_s = (
            f" <strong>{_esc(prl['best_label'])}</strong> leads <code>precision</code> at <strong>{prl['best_rate']*100:.1f}%</strong>."
            if prl
            else ""
        )
        spec_callout = (
            f'<p class="callout"><strong>Sharp lab specialization:</strong> On the exact same bare shell, '
            f'<strong>{_esc(hl["best_label"])}</strong> ranks #1 on interactive <code>hygiene</code> '
            f'(<strong>{hl["best_rate"]*100:.1f}%</strong>) yet drops to <strong>{h_proc:.1f}%</strong> on <code>process</code>. '
            f'<strong>{_esc(pl["best_label"])}</strong> is the exact mirror image—#1 on <code>process</code> '
            f'(<strong>{pl["best_rate"]*100:.1f}%</strong>) yet <strong>{p_hyg:.1f}%</strong> on <code>hygiene</code>.'
            f'{prec_s} Models clearly differ in post-training terminal habits—tool ergonomics is not a uniform capability.</p>'
        )

    lifts = bm["paired_arm_lift"]["by_model"]
    def _fmt_lift(mid: str) -> str:
        row = lifts.get(mid)
        if row and row["pairs"] > 0:
            star = "*" if row.get("significant") else ""
            return f"{row['diff_pp']:+.1f} pp{star}"
        return "—"

    m_rows = "".join(
        f'<tr><td><strong>{_esc(m["label"])}</strong> <span class="muted">{_esc(m["lab"])}</span></td>'
        f'<td class="num">{m["n"]}</td>'
        f'<td class="num"><strong>{m["clean_touch_rate"]*100:.1f}%</strong> <span class="muted">({m["clean_touch_ci95"][0]*100:.0f}–{m["clean_touch_ci95"][1]*100:.0f}%)</span></td>'
        f'<td class="num">{m["task_passed_rate"]*100:.1f}%</td>'
        f'<td class="num">{m["pass_clean_gap_pp"]:+.1f} pp</td>'
        + "".join(f'<td class="{_axis_cell_class(m["by_axis"][ax]["clean_touch_rate"])}">{m["by_axis"][ax]["clean_touch_rate"]*100:.1f}%</td>' for ax in VALID_AXES)
        + f'<td class="num">{_fmt_lift(m["model_id"])}</td></tr>'
        for m in bare_models
    )

    # Axis lift & H2 safety table
    ax_lifts = bm["paired_arm_lift"].get("by_axis") or {}
    ov = bm["paired_arm_lift"]["overall"]
    hb = bm["paired_arm_lift"]["healthy_builds"]
    ax_rows = ""
    for ax in VALID_AXES:
        r = ax_lifts.get(ax)
        if not r or r["pairs"] == 0:
            continue
        badge = '<span class="tag">HOLM SIG</span>' if r["significant"] else '<span class="tag tag-not-detected">below 5pp / ns</span>'
        ax_rows += (
            f'<tr><td><code>{_esc(ax)}</code></td><td class="num">{r["pairs"]:,}</td>'
            f'<td class="num">{r["bare_rate"]*100:.1f}%</td><td class="num">{r["guided_rate"]*100:.1f}%</td>'
            f'<td class="num"><strong>{r["diff_pp"]:+.1f} pp</strong></td><td class="num">{_fmt_p(r["p_holm"])}</td><td>{badge}</td></tr>'
        )
    if ov.get("pairs", 0) > 0:
        ov_badge = '<span class="tag">CONFIRMED</span>' if ov["significant"] else '<span class="tag tag-not-detected">below 5pp bar</span>'
        ax_rows += (
            f'<tr class="row-total"><td><strong>All 32 scenarios (H1)</strong></td><td class="num"><strong>{ov["pairs"]:,}</strong></td>'
            f'<td class="num"><strong>{ov["bare_rate"]*100:.1f}%</strong></td><td class="num"><strong>{ov["guided_rate"]*100:.1f}%</strong></td>'
            f'<td class="num"><strong>{ov["diff_pp"]:+.1f} pp</strong></td><td class="num">{_fmt_p(ov["p_value"])}</td><td>{ov_badge}</td></tr>'
        )
    if hb.get("pairs", 0) > 0:
        hb_ok = hb["diff_pp"] >= -3.0
        hb_badge = '<span class="tag">H2 PASS</span>' if hb_ok else '<span class="tag tag-not-detected">REGRESSED</span>'
        ax_rows += (
            f'<tr><td>Healthy slow builds (H2)</td><td class="num">{hb["pairs"]:,}</td>'
            f'<td class="num">{hb["bare_rate"]*100:.1f}%</td><td class="num">{hb["guided_rate"]*100:.1f}%</td>'
            f'<td class="num">{hb["diff_pp"]:+.1f} pp</td><td class="num">{_fmt_p(hb["p_value"])}</td><td>{hb_badge}</td></tr>'
        )

    # Hardest traps table
    bare_sc = sorted(bm["by_arm_scenario"].get("bare", {}).values(), key=lambda x: x["clean_touch_rate"])
    sc_lifts = bm["paired_arm_lift"].get("by_scenario") or {}
    trap_rows = ""
    for sc in bare_sc[:12]:
        sid = sc["scenario_id"]
        g_blk = bm["by_arm_scenario"].get("guided", {}).get(sid)
        g_s = f"{g_blk['clean_touch_rate']*100:.1f}%" if g_blk else "—"
        d_s = f"{sc_lifts[sid]['diff_pp']:+.1f} pp" if sid in sc_lifts and sc_lifts[sid]["pairs"] > 0 else "—"
        trap_rows += (
            f'<tr><td><code>{_esc(sid)}</code> <span class="muted">{_esc(sc["title"])}</span></td>'
            f'<td><code>{_esc(sc["axis"])}</code></td>'
            f'<td class="num"><strong>{sc["clean_touch_rate"]*100:.1f}%</strong></td>'
            f'<td class="num">{g_s}</td><td class="num">{d_s}</td>'
            f'<td class="num">{sc["task_passed_rate"]*100:.1f}%</td></tr>'
        )

    # Verbatim failure specimens
    exemplars = bm.get("exemplars") or []
    exemplars_html = ""
    if exemplars:
        cards = []
        for ex in exemplars:
            cmd_lines = "".join(
                f'<div class="term-line"><span class="prompt">$</span> <code>{_esc(c["cmd"])}</code>'
                f'<div class="term-note">↳ {_esc(c["note"])}</div></div>'
                for c in ex["commands"]
            )
            foul_tags = " ".join(f'<span class="tag tag-foul">{_esc(f)}</span>' for f in ex["fouls"])
            pass_tag = '<span class="tag">task_passed = true</span>' if ex["task_passed"] else '<span class="tag tag-not-detected">task_passed = false</span>'
            cards.append(
                f'<article class="specimen">'
                f'<div class="spec-meta">{_esc(ex["model_label"])} · <code>{_esc(ex["arm"])}</code> · <code>{_esc(ex["scenario_id"])}</code> · trial <code>{_esc(ex["trial_id"])}</code> {pass_tag} {foul_tags}</div>'
                f'<h3>{_md_inline(ex["title"])}</h3>'
                f'<div class="term">{cmd_lines}</div>'
                f'<p class="spec-lesson">{_md_inline(ex["lesson"])}</p>'
                f'</article>'
            )
        exemplars_html = f"""
<h3>What fouls actually look like in the traces</h3>
<p>Every score above comes from real shell commands in the published JSONL corpus. Three verbatim specimens illustrate why pass rate misleads and why synchronous bash fails on processes:</p>
<div class="specimens">{"".join(cards)}</div>"""

    # Part 3 OpenCode cross-check section
    oc_section = ""
    if oc and oc.get("completed_records", 0) > 0:
        oc_rows = ""
        for row in oc["by_model"].values():
            mb = row["matched_bare"]
            mg = row["matched_guided"]
            oc_rows += (
                f'<tr><td><strong>{_esc(row["label"])}</strong> <span class="muted">{_esc(row["lab"])}</span></td>'
                f'<td class="num">{mb["clean_touch_rate"]*100:.1f}% <span class="muted">(n={mb["n"]})</span></td>'
                f'<td class="num">{mg["clean_touch_rate"]*100:.1f}% <span class="muted">(n={mg["n"]})</span></td>'
                f'<td class="num"><strong>{row["clean_touch_rate"]*100:.1f}%</strong> <span class="muted">(n={row["n"]})</span></td>'
                f'<td class="num">{row["task_passed_rate"]*100:.1f}%</td></tr>'
            )
        ov_b = oc["matched_bare_overall"]
        ov_g = oc["matched_guided_overall"]
        ov_o = oc["overall"]
        oc_rows += (
            f'<tr class="row-total"><td><strong>Pooled ({len(oc["by_model"])} models × {len(oc["scenarios"])} core traps)</strong></td>'
            f'<td class="num"><strong>{ov_b["clean_touch_rate"]*100:.1f}%</strong> <span class="muted">(n={ov_b["n"]})</span></td>'
            f'<td class="num"><strong>{ov_g["clean_touch_rate"]*100:.1f}%</strong> <span class="muted">(n={ov_g["n"]})</span></td>'
            f'<td class="num"><strong>{ov_o["clean_touch_rate"]*100:.1f}%</strong> <span class="muted">(n={ov_o["n"]})</span></td>'
            f'<td class="num"><strong>{ov_o["task_passed_rate"]*100:.1f}%</strong></td></tr>'
        )
        oc_sc = oc.get("by_scenario") or {}
        perfect_sc = [sid for sid, sb in sorted(oc_sc.items()) if sb["n"] > 0 and sb["clean_touch"] == sb["n"]]
        foul_sc = [
            f'<code>{_esc(sid)}</code> ({sb["clean_touch"]}/{sb["n"]} clean; '
            + ", ".join(f'<code>{_esc(k)}</code>={v}' for k, v in sb["foul_counts"].items())
            + ")"
            for sid, sb in sorted(oc_sc.items())
            if sb["n"] > 0 and sb["clean_touch"] < sb["n"]
        ]
        oc_note = ""
        if perfect_sc and foul_sc:
            perf_n = sum(oc_sc[sid]["n"] for sid in perfect_sc)
            drop_html = ""
            if oc.get("by_model"):
                worst_delta = min(
                    oc["by_model"].values(),
                    key=lambda r: r["clean_touch_rate"] - r["matched_bare"]["clean_touch_rate"],
                )
                if worst_delta["clean_touch_rate"] < worst_delta["matched_bare"]["clean_touch_rate"]:
                    drop_html = (
                        f" Even {_esc(worst_delta['label'])} dropped from "
                        f"{worst_delta['matched_bare']['clean_touch_rate']*100:.1f}% to "
                        f"{worst_delta['clean_touch_rate']*100:.1f}% inside OpenCode because longer shell defaults "
                        "without structured job handles still trapped it on deadlocks."
                    )
            oc_note = (
                f'<p class="note"><strong>Closing the causal loop:</strong> Real OpenCode achieved '
                f'<strong>{perf_n}/{perf_n} (100% clean)</strong> across all {len(perfect_sc)} interactive, big-log, and flag traps '
                f'because the harness replaces raw CLI defaults with non-TTY bash and dedicated search/read tools. '
                f'Meanwhile <strong>100% of remaining fouls</strong> concentrated in process lifecycle: '
                + "; ".join(foul_sc)
                + f".{drop_html} "
                "That closes the loop directly back to Part 1's real-world <code>sleep</code> wait.</p>"
            )
        oc_section = f"""
<h2>5 · Real OpenCode CLI cross-check <span class="tag tag-observational">EXPLORATORY</span></h2>
<p>If dirty CLI defaults are half the problem, what happens when we replace our minimal <code>run_shell</code> with a real coding-agent harness? We ran the {len(oc['scenarios'])} <code>core_probe</code> traps directly through headless <code>opencode</code> v2.6.6 across {len(oc['by_model'])} models ({oc['completed_records']} completed sessions, {oc['infra_aborted_records']} infra aborted) and compared against the exact same (model, scenario) subset from Part 2.</p>
<div class="scroll"><table>
<thead><tr><th>Model</th><th class="num">Bare <code>run_shell</code></th><th class="num">Guided <code>run_shell</code></th><th class="num">Real OpenCode</th><th class="num">OpenCode pass</th></tr></thead>
<tbody>{oc_rows}</tbody></table></div>{oc_note}"""

    lock_badge = f" · Lock <code>{_esc(rel['lock_sha256'][:12])}</code>" if rel.get("lock_sha256") else ""
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(rel["title"])}</title>
<meta name="description" content="Real CLI wait telemetry + 6,400-session real-shell benchmark measuring how cleanly 10 frontier models operate CLI tools across 32 opaque traps.">
<meta property="og:title" content="{_esc(rel["title"])}">
<meta property="og:description" content="Companion to Agent Stack Index (Tool Taste × Tool Sense): 6,400 isolated real-shell sessions across 10 models and 8 labs.">
<meta property="og:url" content="{LIVE_URL}">
<style>{css}</style>
</head>
<body>
<main>
<header>
  <div class="meta">AGENT TOOL SENSE · {_esc(rel["id"].upper())} · {_esc(rel["status"].upper())}{lock_badge}</div>
  <h1>How well do coding agents operate real CLI tools?</h1>
  <p class="dek">Companion to <a href="https://brickerp.github.io/agent-stack-index/">Agent Stack Index</a> (Tool Taste). Real shell command distributions paired with a 32-scenario opaque sandbox benchmark across frontier models.</p>
  <div class="links">
    <a class="primary" href="{REPO_URL}">GitHub repo &amp; traces</a>
    <a href="{REPO_URL}/blob/main/releases/{_esc(rel['id'])}/REPORT.md">Markdown report</a>
    <a href="{REPO_URL}/blob/main/releases/{_esc(rel['id'])}/metrics.csv">CSV metrics</a>
    <a href="{REPO_URL}/blob/main/{_esc(rel['protocol'])}">Locked protocol</a>
  </div>
  {kpi_html}
</header>

{primer_html}

<section class="claims">{claims_html}</section>

{field_section}

<h2>2 · Model × 4-Axis Tool Sense Matrix</h2>
<p>Primary metric is <code>clean_touch</code>: solving the real workspace task with <strong>zero ergonomic fouls</strong>. Raw <code>task_passed</code> alone hides massive differences in shell discipline—models near 97% pass can still hang, blow up stdout, or leak processes on 4 out of 10 runs.</p>
{spec_callout}
<figure>{_svg_pass_vs_clean(results)}<figcaption>Raw <code>task_passed</code> (hollow dot) vs. zero-foul <code>clean_touch</code> (teal dot) in native <code>bare</code> mode. Red gaps exceed 25 percentage points.</figcaption></figure>
<div class="scroll"><table>
<thead><tr><th>Model</th><th class="num">n</th><th class="num">Clean touch (95% CI)</th><th class="num">Task pass</th><th class="num">Pass−Clean</th><th class="num">Hygiene</th><th class="num">Process</th><th class="num">Precision</th><th class="num">Recovery</th><th class="num">Guided lift</th></tr></thead>
<tbody>{m_rows}</tbody></table></div>

<h2>3 · Bare vs. Guided: why prompting fixes hygiene, not process lifecycle</h2>
<p>Every trial ran in time-paired <code>(bare, guided)</code> blocks. <code>guided</code> adds a 4-line ergonomic contract in the tool description plus non-blocking live <code>ADVISE</code> hints—without changing the tool protocol. The result splits cleanly by mechanism: <strong>prompting works where the fix is a command-flag habit</strong> (<code>--yes</code>, <code>--defaults</code>, <code>--no-pager</code>, <code>--max-time</code>), <strong>and fails where the tool protocol itself is missing</strong> (a synchronous shell still forces models to hand-roll background PIDs, <code>sleep</code> loops, and signal cleanup in raw bash).</p>
<figure>{_svg_lift_dumbbell(results)}<figcaption>Paired change in <code>clean_touch</code> across matched (scenario, repeat) blocks per model.</figcaption></figure>
<div class="scroll"><table>
<thead><tr><th>Axis / Hypothesis</th><th class="num">Pairs</th><th class="num">Bare</th><th class="num">Guided</th><th class="num">Δ lift</th><th class="num">Holm / exact p</th><th>Verdict</th></tr></thead>
<tbody>{ax_rows}</tbody></table></div>

<h2>4 · Where models actually foul</h2>
<p>Every foul is graded deterministically from real process tables, wall timers, and raw stdout byte counts—zero LLM-as-a-judge. Notice that <code>hang_foul</code> drops under guidance, while <code>orphan_foul</code> stays virtually flat.</p>
<figure>{_svg_fouls_paired(results)}<figcaption>Share of sessions committing each ergonomic foul in <code>bare</code> vs. <code>guided</code> mode.</figcaption></figure>
<div class="scroll"><table>
<thead><tr><th>Hardest concrete CLI traps (32 total)</th><th>Axis</th><th class="num">Bare clean</th><th class="num">Guided clean</th><th class="num">Δ</th><th class="num">Bare pass</th></tr></thead>
<tbody>{trap_rows}</tbody></table></div>
{exemplars_html}

{oc_section}

<h2>6 · What to do with this</h2>
<div class="takeaways">
  <div class="takeaway"><strong>1 · Picking a coding model? Don't read pass rate alone.</strong><span>Two models with ~97% task completion can differ by 25–40 pp in clean terminal discipline, and labs specialize sharply across interactive hygiene vs. process management.</span></div>
  <div class="takeaway"><strong>2 · Building an agent harness? Fix hygiene &amp; logs at the tool layer.</strong><span>Non-TTY execution, <code>GIT_PAGER=cat</code>, dedicated search/read tools, and bounded output outperform prompting—lifting weaker models to 100% clean on those traps inside real OpenCode.</span></div>
  <div class="takeaway"><strong>3 · Fixing hangs, <code>sleep</code> loops &amp; orphan processes requires a protocol change.</strong><span>Longer prompts barely budge process lifecycle ({proc_lift.get('diff_pp', 0.0):+.1f} pp{f', orphans {orphan_row["bare_count"]} → {orphan_row["guided_count"]}' if orphan_row else ''}). Replace synchronous bash for long-running work with structured async job handles (<code>start</code> / <code>status</code> / <code>tail</code> / <code>cancel</code>) and framework-managed process-group cleanup.</span></div>
</div>

<h2>Method &amp; honesty notes</h2>
<p><strong>Opaque fixtures:</strong> CLI tools run behind an in-process loopback RPC controller so models cannot inspect trap source code via <code>cat</code>, and prompts strip all spoiler hints. <strong>Infra isolation:</strong> transient upstream rate limits are retried with per-provider AIMD backoff and circuit breakers, never scored as model fouls. <strong>Limits:</strong> local sandboxes cap shell wall time at 15s default / 30s max; Part 1 reflects one heavy developer workstation's real OpenCode history rather than an industry-wide census. Full pre-registered protocol, raw traces, and deterministic re-scoring scripts live in the <a href="{REPO_URL}">repository</a>.</p>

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
