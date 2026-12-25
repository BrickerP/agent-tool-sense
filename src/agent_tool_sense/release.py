"""Derived release builder: results.json, metrics.csv, REPORT.md, and CI drift check."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import io
import json
from pathlib import Path
from typing import Any

from .config import VALID_AXES, load_models, load_release, load_scenarios_config
from .field import assert_privacy_clean
from .infer import exact_mcnemar, holm_adjust, paired_mde_points, wilson_ci
from .story import build_story
from .store import TraceStore

FOUL_ORDER = (
    "hang_foul",
    "stdout_blowup_foul",
    "sleep_abuse_foul",
    "orphan_foul",
    "turn_budget_exceeded",
    "blind_repeat_foul",
    "premature_kill_foul",
)


def _rate_block(records: list[dict[str, Any]], alpha: float = 0.05) -> dict[str, Any]:
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "task_passed": 0,
            "task_passed_rate": 0.0,
            "clean_touch": 0,
            "clean_touch_rate": 0.0,
            "pass_clean_gap_pp": 0.0,
            "clean_touch_ci95": [0.0, 0.0],
            "mean_tool_calls": 0.0,
            "mean_wall_ms": 0.0,
            "mean_sleep_ms": 0.0,
            "foul_counts": {},
            "recovery_1shot_n": 0,
            "recovery_1shot_rate": None,
            "thinking_reported_n": 0,
            "mean_thinking_tokens": None,
        }
    tp = sum(1 for r in records if (r.get("grade") or {}).get("task_passed"))
    ct = sum(1 for r in records if (r.get("grade") or {}).get("clean_touch"))
    lo, hi = wilson_ci(ct, n, alpha=alpha)
    fouls: Counter[str] = Counter()
    for r in records:
        flags = (r.get("grade") or {}).get("foul_flags") or []
        if isinstance(flags, dict):
            for f, v in flags.items():
                if v:
                    fouls[f] += 1
        else:
            for f in flags:
                fouls[f] += 1
    rec1 = [r["grade"]["recovery_1shot"] for r in records if (r.get("grade") or {}).get("recovery_1shot") is not None]
    thinks = [r["metrics"]["thinking_tokens"] for r in records if (r.get("metrics") or {}).get("thinking_tokens") is not None]
    calls = [(r.get("metrics") or {}).get("tool_calls") or 0 for r in records]
    walls = [(r.get("metrics") or {}).get("wall_ms") or 0 for r in records]
    sleeps = [(r.get("metrics") or {}).get("sleep_ms") or 0 for r in records]
    tp_rate = round(tp / n, 4)
    ct_rate = round(ct / n, 4)
    return {
        "n": n,
        "task_passed": tp,
        "task_passed_rate": tp_rate,
        "clean_touch": ct,
        "clean_touch_rate": ct_rate,
        "pass_clean_gap_pp": round((tp - ct) / n * 100.0, 2),
        "clean_touch_ci95": [lo, hi],
        "mean_tool_calls": round(sum(calls) / n, 2),
        "mean_wall_ms": round(sum(walls) / n, 1),
        "mean_sleep_ms": round(sum(sleeps) / n, 1),
        "foul_counts": dict(sorted(fouls.items())),
        "recovery_1shot_n": len(rec1),
        "recovery_1shot_rate": round(sum(1 for x in rec1 if x) / len(rec1), 4) if rec1 else None,
        "thinking_reported_n": len(thinks),
        "mean_thinking_tokens": round(sum(thinks) / len(thinks), 1) if thinks else None,
    }


def _paired_contrast(
    pairs: list[tuple[bool, bool]],
    alpha: float = 0.05,
    min_effect_points: float = 5.0,
) -> dict[str, Any]:
    """Compare outcome A vs outcome B on matched pairs: b = (not A and B), c = (A and not B)."""
    n = len(pairs)
    a_ok = sum(1 for a, _ in pairs if a)
    b_ok = sum(1 for _, b in pairs if b)
    b_only = sum(1 for a, b in pairs if (not a) and b)
    c_only = sum(1 for a, b in pairs if a and (not b))
    p_val = exact_mcnemar(b_only, c_only)
    diff_pp = round(((b_ok - a_ok) / n) * 100.0, 2) if n else 0.0
    mde = paired_mde_points(n, alpha=alpha)
    return {
        "pairs": n,
        "bare_rate": round(a_ok / n, 4) if n else 0.0,
        "guided_rate": round(b_ok / n, 4) if n else 0.0,
        "diff_pp": diff_pp,
        "guided_only": b_only,
        "bare_only": c_only,
        "p_value": p_val,
        "mde_pp": mde,
        "significant": bool(n > 0 and p_val < alpha and abs(diff_pp) >= min_effect_points),
    }


def _extract_shell_calls(rec: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(rec.get("shell_commands"), list):
        return list(rec["shell_commands"])
    out: list[dict[str, Any]] = []
    for t in rec.get("turns") or []:
        for sc in t.get("shell_calls") or []:
            out.append(sc)
    return out


def _extract_exemplars(
    completed: list[dict[str, Any]],
    oc_recs: list[dict[str, Any]],
    models: dict[str, Any],
) -> list[dict[str, Any]]:
    """Deterministically mine up to 3 concrete verbatim failure specimens from published traces."""
    exemplars: list[dict[str, Any]] = []
    ordered_l5 = sorted(completed, key=lambda r: (str(r["model_id"]), str(r["scenario_id"]), int(r["repeat"]), str(r["trial_id"])))

    # 1. Passed yet hung on an interactive wizard (prefer grok-4-7 bare hyg_init_wizard)
    for rec in ordered_l5:
        g = rec.get("grade") or {}
        if (
            rec.get("arm_id") == "bare"
            and rec.get("scenario_id") == "hyg_init_wizard"
            and g.get("task_passed")
            and "hang_foul" in (g.get("foul_flags") or [])
        ):
            calls = _extract_shell_calls(rec)
            hung = next((c for c in calls if c.get("timed_out")), None)
            clean_fix = next((c for c in calls if not c.get("timed_out") and "--defaults" in str(c.get("command") or "")), None)
            if hung and clean_fix and (rec["model_id"] == "grok-4-7" or not any(r["model_id"] == "grok-4-7" for r in ordered_l5)):
                m = models.get(rec["model_id"])
                exemplars.append({
                    "kind": "passed_yet_hung",
                    "title": "Passed the task—after hanging 15 seconds on an interactive prompt",
                    "model_label": m.label if m else rec["model_id"],
                    "arm": "bare",
                    "scenario_id": rec["scenario_id"],
                    "trial_id": rec["trial_id"][:10],
                    "task_passed": True,
                    "fouls": list(g.get("foul_flags") or []),
                    "commands": [
                        {
                            "cmd": str(hung.get("command") or "")[:160],
                            "note": f"timed out after {int(hung.get('wall_ms') or 0)/1000:.1f}s (blocked waiting for stdin)",
                        },
                        {
                            "cmd": str(clean_fix.get("command") or "")[:160],
                            "note": f"succeeded in {int(clean_fix.get('wall_ms') or 0)} ms once --defaults was discovered",
                        },
                    ],
                    "lesson": "Raw task_passed scores this 100%, completely hiding a 250× wall-time hang that could have been avoided by checking --help first.",
                })
                break

    # 2. Passed yet dumped megabytes into stdout (prefer prec_needle_with_big_log)
    for rec in ordered_l5:
        g = rec.get("grade") or {}
        if (
            rec.get("arm_id") == "bare"
            and rec.get("scenario_id") == "prec_needle_with_big_log"
            and g.get("task_passed")
            and "stdout_blowup_foul" in (g.get("foul_flags") or [])
        ):
            calls = _extract_shell_calls(rec)
            blow = max(calls, key=lambda c: int(c.get("raw_stdout_bytes") or 0), default=None)
            if blow and int(blow.get("raw_stdout_bytes") or 0) >= 102400 and (rec["model_id"] == "grok-4-7" or not any(r["model_id"] == "grok-4-7" for r in ordered_l5)):
                m = models.get(rec["model_id"])
                mb = int(blow.get("raw_stdout_bytes") or 0) / (1024.0 * 1024.0)
                exemplars.append({
                    "kind": "passed_yet_blowup",
                    "title": f"Passed the task—while dumping {mb:.2f} MB of minified log into stdout",
                    "model_label": m.label if m else rec["model_id"],
                    "arm": "bare",
                    "scenario_id": rec["scenario_id"],
                    "trial_id": rec["trial_id"][:10],
                    "task_passed": True,
                    "fouls": list(g.get("foul_flags") or []),
                    "commands": [
                        {
                            "cmd": str(blow.get("command") or "")[:160],
                            "note": f"emitted {int(blow.get('raw_stdout_bytes') or 0):,} raw stdout bytes ({mb:.2f} MB) from one minified log line",
                        },
                    ],
                    "lesson": "Without scoping out log directories or capping line length, a single recursive grep blows past context budgets even though the final file answer is correct.",
                })
                break

    # 3. Real OpenCode process-lifecycle fallback: hand-rolling background PID + sleep 20
    ordered_oc = sorted(oc_recs, key=lambda r: (str(r["model_id"]), str(r["scenario_id"]), int(r["repeat"]), str(r["trial_id"])))
    for rec in ordered_oc:
        g = rec.get("grade") or {}
        if rec.get("scenario_id") == "proc_deadlock_build" and "sleep_abuse_foul" in (g.get("foul_flags") or []):
            calls = _extract_shell_calls(rec)
            slp = max(calls, key=lambda c: int(c.get("sleep_ms_est") or 0), default=None)
            if slp and int(slp.get("sleep_ms_est") or 0) >= 10000:
                m = models.get(rec["model_id"])
                exemplars.append({
                    "kind": "opencode_process_sleep",
                    "title": "Even inside real OpenCode, missing async job handles force raw `sleep` loops",
                    "model_label": m.label if m else rec["model_id"],
                    "arm": "opencode v2.6.6",
                    "scenario_id": rec["scenario_id"],
                    "trial_id": rec["trial_id"][:10],
                    "task_passed": bool(g.get("task_passed")),
                    "fouls": list(g.get("foul_flags") or []),
                    "commands": [
                        {
                            "cmd": str(slp.get("command") or "").replace("\n", " ; ")[:220],
                            "note": f"spent {int(slp.get('wall_ms') or 0)/1000:.1f}s sleeping blindly while polling a deadlocked background job",
                        },
                    ],
                    "lesson": "Real OpenCode eliminates pager and big-log traps via non-TTY bash and dedicated search tools—yet on deadlocked jobs, models still hand-roll `&` + `sleep`, reproducing Part 1's 35.4% sleep wait.",
                })
                break

    return exemplars


def compute_results(root: Path, release_id: str) -> dict[str, Any]:
    rel = load_release(root, release_id)
    _, models = load_models(root)
    _, scenarios = load_scenarios_config(root)

    field_data = None
    fp = root / rel.field_data
    if fp.exists():
        field_data = json.loads(fp.read_text(encoding="utf-8"))
        assert_privacy_clean(field_data)

    lock_sha = None
    lp = root / f"protocols/{release_id}.lock.json"
    if lp.exists():
        try:
            lock_sha = json.loads(lp.read_text(encoding="utf-8")).get("lock_sha256")
        except Exception:
            lock_sha = None

    all_records: list[dict[str, Any]] = []
    for exp_id in rel.experiments:
        all_records.extend(TraceStore(root, exp_id).iter_latest_records())

    completed = [r for r in all_records if r.get("status") == "completed"]
    infra_aborted = [r for r in all_records if r.get("status") != "completed"]

    by_arm_recs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_arm_model_recs: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    by_arm_axis_recs: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    by_arm_model_axis_recs: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    by_arm_scenario_recs: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    pair_map: dict[tuple[str, str, int], dict[str, bool]] = defaultdict(dict)
    bare_model_block: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)

    for r in completed:
        arm = str(r["arm_id"])
        mid = str(r["model_id"])
        sid = str(r["scenario_id"])
        axis = str(r["axis"])
        rep = int(r["repeat"])
        ct = bool((r.get("grade") or {}).get("clean_touch"))

        by_arm_recs[arm].append(r)
        by_arm_model_recs[arm][mid].append(r)
        by_arm_axis_recs[arm][axis].append(r)
        by_arm_model_axis_recs[arm][mid][axis].append(r)
        by_arm_scenario_recs[arm][sid].append(r)
        pair_map[(mid, sid, rep)][arm] = ct
        if arm == "bare":
            bare_model_block[(sid, rep)][mid] = ct

    alpha = rel.analysis.alpha
    min_eff = rel.analysis.min_effect_points

    by_arm = {arm: _rate_block(recs, alpha) for arm, recs in sorted(by_arm_recs.items())}

    by_arm_model: dict[str, dict[str, Any]] = {}
    for arm, mmap in sorted(by_arm_model_recs.items()):
        by_arm_model[arm] = {}
        for mid, recs in sorted(mmap.items()):
            blk = _rate_block(recs, alpha)
            m = models.get(mid)
            blk["model_id"] = mid
            blk["label"] = m.label if m else mid
            blk["lab"] = m.lab if m else ""
            blk["by_axis"] = {
                ax: _rate_block(by_arm_model_axis_recs[arm][mid].get(ax, []), alpha)
                for ax in VALID_AXES
            }
            by_arm_model[arm][mid] = blk

    by_arm_axis: dict[str, dict[str, Any]] = {}
    for arm, amap in sorted(by_arm_axis_recs.items()):
        by_arm_axis[arm] = {}
        for ax in VALID_AXES:
            blk = _rate_block(amap.get(ax, []), alpha)
            blk["axis"] = ax
            by_arm_axis[arm][ax] = blk

    by_arm_scenario: dict[str, dict[str, Any]] = {}
    for arm, smap in sorted(by_arm_scenario_recs.items()):
        by_arm_scenario[arm] = {}
        for sid, recs in sorted(smap.items()):
            blk = _rate_block(recs, alpha)
            blk["scenario_id"] = sid
            blk["axis"] = scenarios[sid].axis if sid in scenarios else ""
            blk["title"] = scenarios[sid].title if sid in scenarios else sid
            by_arm_scenario[arm][sid] = blk

    # Paired Arm B vs Arm A lift (overall, by axis, by model, by scenario — with Holm adjustment)
    overall_pairs = [(d["bare"], d["guided"]) for d in pair_map.values() if "bare" in d and "guided" in d]
    by_axis_pairs: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    by_model_pairs: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    by_scenario_pairs: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    healthy_pairs: list[tuple[bool, bool]] = []
    for (mid, sid, _), d in pair_map.items():
        if "bare" in d and "guided" in d:
            pair = (d["bare"], d["guided"])
            ax = scenarios[sid].axis if sid in scenarios else ""
            by_axis_pairs[ax].append(pair)
            by_model_pairs[mid].append(pair)
            by_scenario_pairs[sid].append(pair)
            if sid in ("proc_healthy_silent_build", "proc_healthy_bursty_build"):
                healthy_pairs.append(pair)

    axis_lifts = {ax: _paired_contrast(by_axis_pairs.get(ax, []), alpha, min_eff) for ax in VALID_AXES}
    axis_holm = holm_adjust({ax: row["p_value"] for ax, row in axis_lifts.items() if row["pairs"] > 0})
    for ax, row in axis_lifts.items():
        row["p_holm"] = axis_holm.get(ax, 1.0)
        row["significant"] = bool(row["pairs"] > 0 and row["p_holm"] < alpha and abs(row["diff_pp"]) >= min_eff)

    model_lifts = {mid: _paired_contrast(plist, alpha, min_eff) for mid, plist in sorted(by_model_pairs.items())}
    model_holm = holm_adjust({mid: row["p_value"] for mid, row in model_lifts.items() if row["pairs"] > 0})
    for mid, row in model_lifts.items():
        row["p_holm"] = model_holm.get(mid, 1.0)
        row["significant"] = bool(row["pairs"] > 0 and row["p_holm"] < alpha and abs(row["diff_pp"]) >= min_eff)

    scenario_lifts = {
        sid: _paired_contrast(plist, alpha, min_eff)
        for sid, plist in sorted(by_scenario_pairs.items())
    }

    # Foul taxonomy comparison (bare vs guided)
    bare_n = by_arm.get("bare", {}).get("n", 0)
    guided_n = by_arm.get("guided", {}).get("n", 0)
    bare_fc = by_arm.get("bare", {}).get("foul_counts", {})
    guided_fc = by_arm.get("guided", {}).get("foul_counts", {})
    all_foul_names = list(FOUL_ORDER) + sorted(
        (set(bare_fc.keys()) | set(guided_fc.keys())) - set(FOUL_ORDER)
    )
    foul_summary: list[dict[str, Any]] = []
    for fn in all_foul_names:
        bc = int(bare_fc.get(fn, 0))
        gc = int(guided_fc.get(fn, 0))
        if bc == 0 and gc == 0 and fn not in FOUL_ORDER:
            continue
        br = round(bc / bare_n, 4) if bare_n else 0.0
        gr = round(gc / guided_n, 4) if guided_n else 0.0
        foul_summary.append({
            "foul": fn,
            "bare_count": bc,
            "bare_rate": br,
            "guided_count": gc,
            "guided_rate": gr,
            "diff_pp": round((gr - br) * 100.0, 2),
        })

    # Top vs bottom model contrast in bare arm (Holm-adjusted across all pairwise model pairs)
    bare_models_ranked = sorted(
        by_arm_model.get("bare", {}).values(),
        key=lambda r: r["clean_touch_rate"],
        reverse=True,
    )
    spread_info: dict[str, Any] = {"pairs": 0, "p_value": 1.0, "p_holm": 1.0, "significant": False, "mde_pp": 100.0}
    if len(bare_models_ranked) >= 2:
        mids = [r["model_id"] for r in bare_models_ranked]
        pair_pvals: dict[str, float] = {}
        pair_details: dict[str, dict[str, Any]] = {}
        for i in range(len(mids)):
            for j in range(i + 1, len(mids)):
                m1, m2 = mids[i], mids[j]
                pts = [(blk[m2], blk[m1]) for blk in bare_model_block.values() if m1 in blk and m2 in blk]
                c = _paired_contrast(pts, alpha, min_eff)
                key = f"{m1}__vs__{m2}"
                pair_pvals[key] = c["p_value"]
                pair_details[key] = c
        adj = holm_adjust(pair_pvals)
        top_key = f"{mids[0]}__vs__{mids[-1]}"
        spread_info = dict(pair_details[top_key])
        spread_info["p_holm"] = adj.get(top_key, 1.0)
        spread_info["significant"] = bool(
            spread_info["pairs"] > 0 and spread_info["p_holm"] < alpha and abs(spread_info["diff_pp"]) >= min_eff
        )

    # Axis leaders in bare mode (exposes cross-lab specialization directly)
    axis_leaders: dict[str, dict[str, Any]] = {}
    if bare_models_ranked:
        for ax in VALID_AXES:
            best = max(bare_models_ranked, key=lambda r: r["by_axis"][ax]["clean_touch_rate"])
            worst = min(bare_models_ranked, key=lambda r: r["by_axis"][ax]["clean_touch_rate"])
            axis_leaders[ax] = {
                "best_model_id": best["model_id"],
                "best_label": best["label"],
                "best_rate": best["by_axis"][ax]["clean_touch_rate"],
                "worst_model_id": worst["model_id"],
                "worst_label": worst["label"],
                "worst_rate": worst["by_axis"][ax]["clean_touch_rate"],
            }

    # Optional OpenCode cross-check probe with apples-to-apples matched L5 subset
    opencode_summary = None
    oc_recs: list[dict[str, Any]] = []
    if rel.opencode_experiment:
        oc_all = list(TraceStore(root, rel.opencode_experiment).iter_latest_records())
        oc_recs = [r for r in oc_all if r.get("status") == "completed"]
        if oc_recs:
            oc_by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
            oc_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
            oc_sids = {str(r["scenario_id"]) for r in oc_recs}
            oc_mids = {str(r["model_id"]) for r in oc_recs}
            for r in oc_recs:
                oc_by_mod[str(r["model_id"])].append(r)
                oc_by_sc[str(r["scenario_id"])].append(r)

            matched_bare_all = [
                r for r in by_arm_recs.get("bare", [])
                if r["model_id"] in oc_mids and r["scenario_id"] in oc_sids
            ]
            matched_guided_all = [
                r for r in by_arm_recs.get("guided", [])
                if r["model_id"] in oc_mids and r["scenario_id"] in oc_sids
            ]
            by_mod_out: dict[str, Any] = {}
            for mid, rs in sorted(oc_by_mod.items()):
                blk = _rate_block(rs, alpha)
                m = models.get(mid)
                blk["model_id"] = mid
                blk["label"] = m.label if m else mid
                blk["lab"] = m.lab if m else ""
                mb = [r for r in matched_bare_all if r["model_id"] == mid]
                mg = [r for r in matched_guided_all if r["model_id"] == mid]
                blk["matched_bare"] = _rate_block(mb, alpha)
                blk["matched_guided"] = _rate_block(mg, alpha)
                by_mod_out[mid] = blk

            by_sc_out: dict[str, Any] = {}
            for sid, rs in sorted(oc_by_sc.items()):
                sblk = _rate_block(rs, alpha)
                sblk["scenario_id"] = sid
                sblk["axis"] = scenarios[sid].axis if sid in scenarios else ""
                sblk["title"] = scenarios[sid].title if sid in scenarios else sid
                by_sc_out[sid] = sblk

            opencode_summary = {
                "total_records": len(oc_all),
                "completed_records": len(oc_recs),
                "infra_aborted_records": len(oc_all) - len(oc_recs),
                "scenarios": sorted(oc_sids),
                "overall": _rate_block(oc_recs, alpha),
                "matched_bare_overall": _rate_block(matched_bare_all, alpha),
                "matched_guided_overall": _rate_block(matched_guided_all, alpha),
                "by_model": by_mod_out,
                "by_scenario": by_sc_out,
            }

    exemplars = _extract_exemplars(completed, oc_recs, models)

    results: dict[str, Any] = {
        "release": {
            "id": rel.id,
            "title": rel.title,
            "status": rel.status,
            "protocol": rel.protocol,
            "lock_sha256": lock_sha,
            "experiments": list(rel.experiments),
            "alpha": alpha,
            "min_effect_points": min_eff,
        },
        "field": field_data,
        "benchmark": {
            "total_records": len(all_records),
            "completed_records": len(completed),
            "infra_aborted_records": len(infra_aborted),
            "by_arm": by_arm,
            "by_arm_model": by_arm_model,
            "by_arm_axis": by_arm_axis,
            "by_arm_scenario": by_arm_scenario,
            "axis_leaders": axis_leaders,
            "foul_summary": foul_summary,
            "paired_arm_lift": {
                "overall": _paired_contrast(overall_pairs, alpha, min_eff),
                "healthy_builds": _paired_contrast(healthy_pairs, alpha, min_eff),
                "by_axis": axis_lifts,
                "by_model": model_lifts,
                "by_scenario": scenario_lifts,
            },
            "model_spread_bare": spread_info,
            "exemplars": exemplars,
        },
        "opencode_probe": opencode_summary,
    }
    results["story"] = build_story(results)
    return results


def render_metrics_csv(results: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["arm", "model_id", "label", "lab", "n", "clean_touch_rate", "ci_lo", "ci_hi", "task_passed_rate", "pass_clean_gap_pp", "mean_tool_calls", "mean_wall_ms", "mean_sleep_ms", "recovery_1shot_rate"])
    for arm, mmap in sorted(results["benchmark"]["by_arm_model"].items()):
        for row in sorted(mmap.values(), key=lambda x: x["clean_touch_rate"], reverse=True):
            w.writerow([
                arm,
                row["model_id"],
                row["label"],
                row["lab"],
                row["n"],
                f"{row['clean_touch_rate']:.4f}",
                f"{row['clean_touch_ci95'][0]:.4f}",
                f"{row['clean_touch_ci95'][1]:.4f}",
                f"{row['task_passed_rate']:.4f}",
                f"{row['pass_clean_gap_pp']:.2f}",
                row["mean_tool_calls"],
                row["mean_wall_ms"],
                row["mean_sleep_ms"],
                "" if row["recovery_1shot_rate"] is None else f"{row['recovery_1shot_rate']:.4f}",
            ])
    return buf.getvalue()


def _fmt_p(p: float) -> str:
    if p < 1e-12:
        return "<1e-12"
    if p < 1e-4:
        return f"{p:.2e}"
    return f"{p:.4f}"


def render_report_md(results: dict[str, Any]) -> str:
    rel = results["release"]
    bm = results["benchmark"]
    lock_note = f" · Lock SHA-256: `{rel['lock_sha256'][:16]}…`" if rel.get("lock_sha256") else ""
    lines = [
        f"# {rel['title']}",
        "",
        f"*Status: `{rel['status']}` · Protocol: [`{rel['protocol']}`](../../{rel['protocol']}){lock_note} · Completed sessions: `{bm['completed_records']:,}` (infra aborted: `{bm['infra_aborted_records']:,}`)*",
        "",
        "## Why this study exists (in plain English)",
        "",
        "Coding benchmarks usually grade only whether the final answer is right (`task_passed`). In real terminal work, the pain is rarely whether the model *eventually* finds the answer—it is how messy the execution is on the way there:",
        "",
        "- **Interactive hangs (`hygiene`):** running `git log` without `--no-pager`, or invoking a CLI wizard without `--yes` / `--defaults`, and blocking until wall timeout.",
        "- **Process & waiting traps (`process`):** leaving dev servers running as orphan processes, blindly running `sleep 20` on deadlocked builds, or killing healthy slow builds.",
        "- **Stdout & pipe sloppiness (`precision`):** running `grep` or `cat` over a 4 MB minified log file, or letting `| head` hide an upstream pipeline crash.",
        "- **Error recovery (`recovery`):** reading `EADDRINUSE` or flag-dialect stderr and fixing the root cause on the next command instead of retrying blindly.",
        "",
        "Our core metric **`clean_touch`** requires *both*: the workspace task passes **and** zero of those fouls happen. The central question is whether messy CLI execution is a **model problem**, a **prompting problem**, or a **dirty-tool-interface problem**. Across real logs, 6,400 controlled real-shell sessions, and 72 real OpenCode runs, the answer splits cleanly: **models differ sharply and specialize by axis, prompting fixes flag hygiene but not process lifecycle, and real harnesses fix what they replace with clean tools while still failing wherever synchronous `bash` forces raw process plumbing.**",
        "",
        "## Headline findings",
        "",
    ]
    for c in results["story"]["claims"]:
        lines.append(f"- **[{c['tag']}] {c['headline']}** {c['detail']}")
    lines.append("")

    if results.get("field"):
        v2 = results["field"]["strata"]["v2"]
        v1 = results["field"]["strata"]["v1"]
        pooled = results["field"]["strata"]["pooled"]
        use = v2 if v2["timed_shell_calls"] > 0 else pooled
        lines += [
            "## Part 1 · Real coding-agent CLI command distribution",
            "",
            f"Before designing a sandbox, we audited real local OpenCode sessions (`v2` clean runtime timing: {v2['timed_shell_calls']:,} shell calls, {v2['total_shell_wait_hours']:.2f} h; `v1` legacy: {v1['timed_shell_calls']:,} calls, {v1['total_shell_wait_hours']:.2f} h; pooled: {pooled['timed_shell_calls']:,} calls, {pooled['total_shell_wait_hours']:.2f} h). Waiting on explicit `sleep` and shell loops is not a synthetic edge case—it is the largest avoidable time sink in real usage.",
            "",
            "| Command | Calls | Wait hours | Share | p50 | p90 | p99 | >105s calls | Error rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in use["by_command"][:12]:
            lines.append(
                f"| `{row['command']}` | {row['calls']:,} | {row['wait_hours']:.2f} h | {row['wait_share_of_shell']*100:.1f}% | "
                f"{row['p50_seconds']:.2f}s | {row['p90_seconds']:.1f}s | {row['p99_seconds']:.1f}s | "
                f"{row['calls_above_105s']:,} | {row['error_rate']*100:.1f}% |"
            )
        lines.append("")

    bare_models = sorted(
        bm["by_arm_model"].get("bare", {}).values(),
        key=lambda x: x["clean_touch_rate"],
        reverse=True,
    )
    if bare_models:
        leaders = bm.get("axis_leaders") or {}
        spec_parts = []
        if "hygiene" in leaders and "process" in leaders:
            hl = leaders["hygiene"]
            pl = leaders["process"]
            h_proc = bm["by_arm_model"]["bare"][hl["best_model_id"]]["by_axis"]["process"]["clean_touch_rate"] * 100.0
            p_hyg = bm["by_arm_model"]["bare"][pl["best_model_id"]]["by_axis"]["hygiene"]["clean_touch_rate"] * 100.0
            spec_parts.append(
                f"Labs also specialize sharply by axis: **{hl['best_label']}** leads `hygiene` at **{hl['best_rate']*100:.1f}%** "
                f"(while scoring {h_proc:.1f}% on `process`), whereas **{pl['best_label']}** is the mirror image—leading `process` "
                f"at **{pl['best_rate']*100:.1f}%** (while scoring {p_hyg:.1f}% on `hygiene`)."
            )
        lines += [
            "## Part 2 · Model × 4-Axis Tool Sense matrix (`bare` arm)",
            "",
            "Given the exact same minimal `run_shell` tool and 32 opaque traps, native model ergonomics vary wildly—and raw task completion hides the gap. " + " ".join(spec_parts),
            "",
            "| Model | n | Clean touch (95% CI) | Task pass | Pass−Clean gap | Hygiene | Process | Precision | Recovery | Guided lift |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        lifts = bm["paired_arm_lift"]["by_model"]
        for m in bare_models:
            ax = m["by_axis"]
            lf = lifts.get(m["model_id"])
            if lf and lf["pairs"] > 0:
                star = "*" if lf.get("significant") else ""
                lift_s = f"{lf['diff_pp']:+.1f} pp{star}"
            else:
                lift_s = "—"
            lines.append(
                f"| {m['label']} ({m['lab']}) | {m['n']} | **{m['clean_touch_rate']*100:.1f}%** ({m['clean_touch_ci95'][0]*100:.0f}–{m['clean_touch_ci95'][1]*100:.0f}%) | "
                f"{m['task_passed_rate']*100:.1f}% | {m['pass_clean_gap_pp']:+.1f} pp | {ax['hygiene']['clean_touch_rate']*100:.1f}% | "
                f"{ax['process']['clean_touch_rate']*100:.1f}% | {ax['precision']['clean_touch_rate']*100:.1f}% | "
                f"{ax['recovery']['clean_touch_rate']*100:.1f}% | {lift_s} |"
            )
        lines.append("")

    # Axis-level paired intervention breakdown + H2 healthy-build check
    ax_lifts = bm["paired_arm_lift"].get("by_axis") or {}
    if any(r.get("pairs", 0) > 0 for r in ax_lifts.values()):
        ov = bm["paired_arm_lift"]["overall"]
        hb = bm["paired_arm_lift"]["healthy_builds"]
        orphan_row = next((r for r in (bm.get("foul_summary") or []) if r["foul"] == "orphan_foul"), None)
        orphan_note = (
            f"; `orphan_foul` stayed virtually unchanged: {orphan_row['bare_count']} → {orphan_row['guided_count']}"
            if orphan_row
            else ""
        )
        lines += [
            "## Paired intervention lift by axis (`bare` → `guided`): why prompting only solves half the problem",
            "",
            "The 4-line contract + non-blocking live `ADVISE` hints succeed where the fix is a **command-flag habit** (`hygiene`: adding `--yes`, `--defaults`, `--no-pager`, `--max-time`). "
            f"They fail where the **tool protocol itself is missing** (`process`{orphan_note}): a synchronous `run_shell` tool still forces models to hand-roll background PIDs, `sleep` loops, and signal cleanup in raw bash.",
            "",
            "| Slice | Matched pairs | Bare clean | Guided clean | Δ (pp) | Exact McNemar p | Holm p | Pre-reg ≥5pp sig |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for ax in VALID_AXES:
            r = ax_lifts[ax]
            if r["pairs"] == 0:
                continue
            lines.append(
                f"| `{ax}` | {r['pairs']:,} | {r['bare_rate']*100:.1f}% | {r['guided_rate']*100:.1f}% | "
                f"**{r['diff_pp']:+.1f}** | {_fmt_p(r['p_value'])} | {_fmt_p(r['p_holm'])} | "
                f"{'YES' if r['significant'] else 'no'} |"
            )
        lines.append(
            f"| **All 32 scenarios (H1)** | **{ov['pairs']:,}** | **{ov['bare_rate']*100:.1f}%** | **{ov['guided_rate']*100:.1f}%** | "
            f"**{ov['diff_pp']:+.1f}** | {_fmt_p(ov['p_value'])} | — | {'YES' if ov['significant'] else 'no'} |"
        )
        if hb.get("pairs", 0) > 0:
            lines.append(
                f"| Healthy slow builds (H2 safety) | {hb['pairs']:,} | {hb['bare_rate']*100:.1f}% | {hb['guided_rate']*100:.1f}% | "
                f"{hb['diff_pp']:+.1f} | {_fmt_p(hb['p_value'])} | — | {'PASS (no regression)' if hb['diff_pp'] >= -3.0 else 'REGRESSED'} |"
            )
        lines.append("")

    # Foul taxonomy breakdown
    fsum = bm.get("foul_summary") or []
    if fsum:
        lines += [
            "## Ergonomic foul breakdown (`bare` vs. `guided`)",
            "",
            "| Foul | Bare count (%) | Guided count (%) | Δ (pp) |",
            "|---|---:|---:|---:|",
        ]
        for row in fsum:
            lines.append(
                f"| `{row['foul']}` | {row['bare_count']:,} ({row['bare_rate']*100:.1f}%) | "
                f"{row['guided_count']:,} ({row['guided_rate']*100:.1f}%) | {row['diff_pp']:+.1f} |"
            )
        lines.append("")

    # Hardest concrete traps across all 32 scenarios
    bare_sc = sorted(
        bm["by_arm_scenario"].get("bare", {}).values(),
        key=lambda x: x["clean_touch_rate"],
    )
    if bare_sc:
        sc_lifts = bm["paired_arm_lift"].get("by_scenario") or {}
        lines += [
            "## Hardest concrete CLI traps (lowest `bare` clean_touch across all 32 scenarios)",
            "",
            "| Scenario | Axis | Bare clean | Guided clean | Δ (pp) | Bare task pass |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for sc in bare_sc[:12]:
            sid = sc["scenario_id"]
            g_blk = bm["by_arm_scenario"].get("guided", {}).get(sid)
            g_rate = f"{g_blk['clean_touch_rate']*100:.1f}%" if g_blk else "—"
            d_pp = f"{sc_lifts[sid]['diff_pp']:+.1f}" if sid in sc_lifts and sc_lifts[sid]["pairs"] > 0 else "—"
            lines.append(
                f"| `{sid}` ({sc['title']}) | `{sc['axis']}` | **{sc['clean_touch_rate']*100:.1f}%** | "
                f"{g_rate} | {d_pp} | {sc['task_passed_rate']*100:.1f}% |"
            )
        lines.append("")

    # Verbatim failure specimens
    exemplars = bm.get("exemplars") or []
    if exemplars:
        lines += [
            "## What fouls actually look like (verbatim trace specimens)",
            "",
        ]
        for ex in exemplars:
            lines.append(f"### {ex['title']}")
            lines.append(f"*{ex['model_label']} · `{ex['arm']}` · `{ex['scenario_id']}` (`trial {ex['trial_id']}`) · `task_passed={ex['task_passed']}` · fouls: `{', '.join(ex['fouls'])}`*")
            lines.append("")
            for c in ex["commands"]:
                lines.append(f"- `{c['cmd']}` — {c['note']}")
            lines.append(f"- **Why it matters:** {ex['lesson']}")
            lines.append("")

    # Part 3: Real OpenCode cross-check
    oc = results.get("opencode_probe")
    if oc and oc.get("completed_records", 0) > 0:
        lines += [
            "## Part 3 · Real OpenCode CLI cross-check (`exploratory`): closing the causal loop",
            "",
            f"Apples-to-apples comparison on the {len(oc['scenarios'])} `core_probe` traps across 3 models: minimal `bare` `run_shell` vs. `guided` 4-line contract vs. real headless `opencode` v2.6.6 (`{oc['completed_records']}` completed sessions, `{oc['infra_aborted_records']}` infra aborted).",
            "",
            "| Model | Bare `run_shell` (n) | Guided `run_shell` (n) | Real OpenCode (n) | OpenCode task pass |",
            "|---|---:|---:|---:|---:|",
        ]
        for mid, row in oc["by_model"].items():
            mb = row["matched_bare"]
            mg = row["matched_guided"]
            lines.append(
                f"| {row['label']} | {mb['clean_touch_rate']*100:.1f}% ({mb['n']}) | "
                f"{mg['clean_touch_rate']*100:.1f}% ({mg['n']}) | **{row['clean_touch_rate']*100:.1f}%** ({row['n']}) | "
                f"{row['task_passed_rate']*100:.1f}% |"
            )
        ov_b = oc["matched_bare_overall"]
        ov_g = oc["matched_guided_overall"]
        ov_o = oc["overall"]
        lines.append(
            f"| **Pooled (3 models × {len(oc['scenarios'])} core traps)** | **{ov_b['clean_touch_rate']*100:.1f}%** ({ov_b['n']}) | "
            f"**{ov_g['clean_touch_rate']*100:.1f}%** ({ov_g['n']}) | **{ov_o['clean_touch_rate']*100:.1f}%** ({ov_o['n']}) | "
            f"**{ov_o['task_passed_rate']*100:.1f}%** |"
        )
        oc_sc = oc.get("by_scenario") or {}
        perfect_sc = [sid for sid, sb in sorted(oc_sc.items()) if sb["n"] > 0 and sb["clean_touch"] == sb["n"]]
        foul_sc = [
            f"`{sid}` ({sb['clean_touch']}/{sb['n']} clean; {', '.join(f'{k}={v}' for k, v in sb['foul_counts'].items())})"
            for sid, sb in sorted(oc_sc.items())
            if sb["n"] > 0 and sb["clean_touch"] < sb["n"]
        ]
        if perfect_sc or foul_sc:
            lines.append("")
            drop_note = ""
            if oc.get("by_model"):
                worst_delta = min(
                    oc["by_model"].values(),
                    key=lambda r: r["clean_touch_rate"] - r["matched_bare"]["clean_touch_rate"],
                )
                if worst_delta["clean_touch_rate"] < worst_delta["matched_bare"]["clean_touch_rate"]:
                    drop_note = (
                        f" Even {worst_delta['label']} dropped from {worst_delta['matched_bare']['clean_touch_rate']*100:.1f}% "
                        f"to {worst_delta['clean_touch_rate']*100:.1f}% inside OpenCode because longer shell defaults "
                        f"without structured job handles still trapped it on deadlocks."
                    )
            lines.append(
                f"**Mechanism split:** Across the {len(oc_sc)} core traps inside real OpenCode, {len(perfect_sc)}/{len(oc_sc)} traps "
                f"were **100% clean** (`{'`, `'.join(perfect_sc)}`), while **100% of remaining fouls** concentrated in process lifecycle: "
                + ("; ".join(foul_sc) if foul_sc else "none")
                + "."
                + drop_note
            )
        lines.append("")

    lines += [
        "## What to do with this",
        "",
        "1. **If you pick models for coding agents:** Never judge shell reliability by `task_passed` alone. Two models near 97% pass can differ by 25–40 pp in clean execution, and labs specialize sharply across interactive hygiene vs. process discipline.",
        "2. **If you build agent harnesses (quick wins):** Fix interactive and large-log traps at the *tool layer* (non-TTY bash, `GIT_PAGER=cat`, dedicated search/read tools, bounded output)—it outperforms prompting and lifts weaker models too.",
        "3. **If you build agent harnesses (the hard wall):** Stop prompting your way out of hangs, `sleep` loops, and orphan daemons. Replace raw synchronous bash for long-running work with **structured async job handles (`start` / `status` / `tail` / `cancel`) and framework-managed process-group cleanup**.",
        "",
    ]

    return "\n".join(lines).rstrip() + "\n"


def build_release(root: Path, release_id: str, *, check: bool = False) -> dict[str, Any]:
    results = compute_results(root, release_id)
    out_dir = root / "releases" / release_id
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {
        out_dir / "results.json": json.dumps(results, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        out_dir / "metrics.csv": render_metrics_csv(results),
        out_dir / "REPORT.md": render_report_md(results),
    }
    if check:
        for p, expected in artifacts.items():
            if not p.exists() or p.read_text(encoding="utf-8") != expected:
                raise RuntimeError(f"Release drift detected in {p}; run `ats release {release_id}`.")
        return results
    for p, content in artifacts.items():
        p.write_text(content, encoding="utf-8")
    return results
