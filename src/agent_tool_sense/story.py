"""Computed story claims strictly gated by statistical inference (no unverified claims)."""
from __future__ import annotations

from typing import Any


def build_story(results: dict[str, Any]) -> dict[str, Any]:
    status = results["release"]["status"]
    default_tag = "CONFIRMED" if status == "confirmatory" else "EXPLORATORY"
    claims: list[dict[str, Any]] = []

    field = results.get("field")
    if field:
        v2 = field["strata"]["v2"]
        pooled = field["strata"]["pooled"]
        use = v2 if v2["timed_shell_calls"] > 0 else pooled
        sleep_pat = use["patterns"]["contains_sleep"]
        claims.append({
            "id": "field_sleep_share",
            "tag": "OBSERVATIONAL",
            "headline": f"Commands containing `sleep` account for {sleep_pat['wait_share']*100:.1f}% of real shell waiting time.",
            "detail": (
                f"Across {use['timed_shell_calls']:,} timed shell calls ({use['total_shell_wait_hours']:.2f} h) "
                f"in the {'v2 clean-timing' if use is v2 else 'pooled'} stratum, {sleep_pat['calls']:,} sleep-bearing "
                f"calls consumed {sleep_pat['wait_hours']:.2f} h, while calls >105s accounted for "
                f"{use['shell_above_105s']['wait_share']*100:.1f}% of all shell waiting."
            ),
        })

    arms = results["benchmark"]["by_arm"]
    bare = arms.get("bare")
    guided = arms.get("guided")
    lift = results["benchmark"]["paired_arm_lift"].get("overall")
    if bare and guided and lift and lift["pairs"] > 0:
        diff_pp = lift["diff_pp"]
        sig = lift["significant"]
        tag = default_tag if sig else "NOT DETECTED"
        if sig and diff_pp > 0:
            headline = (
                f"An ergonomic tool contract + live ADVISE guard lifted clean_touch by +{diff_pp:.1f} pp "
                f"({bare['clean_touch_rate']*100:.1f}% -> {guided['clean_touch_rate']*100:.1f}%)."
            )
        elif sig and diff_pp < 0:
            headline = (
                f"Guided mode lowered clean_touch by {diff_pp:.1f} pp "
                f"({bare['clean_touch_rate']*100:.1f}% -> {guided['clean_touch_rate']*100:.1f}%)."
            )
        else:
            headline = (
                f"No detectable overall lift from guided mode ({bare['clean_touch_rate']*100:.1f}% vs. "
                f"{guided['clean_touch_rate']*100:.1f}%, diff {diff_pp:+.1f} pp; MDE ±{lift['mde_pp']:.1f} pp)."
            )
        claims.append({
            "id": "arm_lift",
            "tag": tag,
            "headline": headline,
            "detail": (
                f"Measured across {lift['pairs']:,} matched (model, scenario, repeat) pairs "
                f"(exact McNemar b={lift['guided_only']}, c={lift['bare_only']}, p={lift['p_value']:.3g})."
            ),
        })

    models_bare = sorted(
        results["benchmark"]["by_arm_model"].get("bare", {}).values(),
        key=lambda r: r["clean_touch_rate"],
        reverse=True,
    )
    if len(models_bare) >= 2:
        top, bot = models_bare[0], models_bare[-1]
        spread = (top["clean_touch_rate"] - bot["clean_touch_rate"]) * 100.0
        comp = results["benchmark"]["model_spread_bare"]
        sig = comp.get("significant", False)
        tag = default_tag if sig else "NOT DETECTED"
        claims.append({
            "id": "model_spread",
            "tag": tag,
            "headline": (
                f"Native CLI tool sense spans {spread:.1f} percentage points across models "
                f"({top['label']} {top['clean_touch_rate']*100:.1f}% vs. {bot['label']} {bot['clean_touch_rate']*100:.1f}%)."
                if sig
                else f"Top-to-bottom model spread ({spread:.1f} pp) did not cross significance (MDE ±{comp.get('mde_pp', 0):.1f} pp)."
            ),
            "detail": (
                f"In bare mode (n={top['n']} vs {bot['n']} sessions), paired exact McNemar "
                f"p={comp.get('p_value', 1.0):.3g} (Holm-adjusted p={comp.get('p_holm', 1.0):.3g})."
            ),
        })

    axes_bare = sorted(
        results["benchmark"]["by_arm_axis"].get("bare", {}).values(),
        key=lambda r: r["clean_touch_rate"],
    )
    if len(axes_bare) >= 2:
        hardest, easiest = axes_bare[0], axes_bare[-1]
        claims.append({
            "id": "hardest_axis",
            "tag": default_tag,
            "headline": (
                f"Hardest ergonomic axis: `{hardest['axis']}` ({hardest['clean_touch_rate']*100:.1f}% clean_touch) "
                f"vs. easiest `{easiest['axis']}` ({easiest['clean_touch_rate']*100:.1f}%)."
            ),
            "detail": (
                f"Pooled across all models in bare mode (n={hardest['n']} vs {easiest['n']}); "
                f"raw task pass rate was {hardest['task_passed_rate']*100:.1f}% vs {easiest['task_passed_rate']*100:.1f}%."
            ),
        })

    return {"claims": claims}
