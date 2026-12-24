"""Content-addressed, interleaved repeat-major paired trial planner."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .config import (
    load_arms,
    load_experiment,
    resolve_experiment_models,
    resolve_experiment_scenarios,
)


@dataclass(frozen=True)
class PlannedTrial:
    trial_id: str
    experiment_id: str
    scenario_id: str
    axis: str
    arm_id: str
    model_id: str
    provider_id: str
    repeat: int
    trial_seed: int
    time_scale: float


def parse_shard(shard: str | None) -> tuple[int, int]:
    if not shard:
        return (0, 1)
    parts = shard.split("/")
    if len(parts) != 2:
        raise ValueError(f"Invalid shard {shard!r}; expected i/N (0-indexed)")
    idx, total = int(parts[0]), int(parts[1])
    if total < 1 or idx < 0 or idx >= total:
        raise ValueError(f"Invalid shard bounds {shard!r}")
    return idx, total


def build_plan(
    root: Path,
    exp_id: str,
    *,
    shard: str | None = None,
    only_models: set[str] | None = None,
    only_scenarios: set[str] | None = None,
    max_repeats: int | None = None,
) -> list[PlannedTrial]:
    """Expand experiment into repeat-major, paired-(bare,guided), multi-model interleaved trials."""
    exp = load_experiment(root, exp_id)
    arms = load_arms(root)
    models = resolve_experiment_models(root, exp)
    scenarios = resolve_experiment_scenarios(root, exp)
    if only_models:
        models = [m for m in models if m.id in only_models]
    if only_scenarios:
        scenarios = [s for s in scenarios if s.id in only_scenarios]

    arm_hashes = {
        aid: hashlib.sha256(
            json.dumps(
                {
                    "system": arms[aid].system_prompt,
                    "tool": arms[aid].tool_description,
                    "guard": arms[aid].enable_guard,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:12]
        for aid in exp.arms
    }

    repeats = min(exp.repeats, max_repeats) if max_repeats is not None else exp.repeats
    planned: list[PlannedTrial] = []
    # Repeat-major interleaved across scenarios and models, keeping paired arms adjacent!
    for rep in range(repeats):
        for sc_idx, sc in enumerate(scenarios):
            # Shared seed per (scenario, repeat) so bare & guided see identical fixture tokens!
            pair_seed = exp.seed + rep * 1000 + sc_idx
            for mod in models:
                for arm_id in exp.arms:
                    key = f"{exp.id}|{sc.id}|{arm_id}|{mod.id}|{rep}|{pair_seed}|{arm_hashes[arm_id]}"
                    tid = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
                    planned.append(
                        PlannedTrial(
                            trial_id=tid,
                            experiment_id=exp.id,
                            scenario_id=sc.id,
                            axis=sc.axis,
                            arm_id=arm_id,
                            model_id=mod.id,
                            provider_id=mod.provider,
                            repeat=rep,
                            trial_seed=pair_seed,
                            time_scale=exp.time_scale,
                        )
                    )

    s_idx, s_total = parse_shard(shard)
    if s_total == 1:
        return planned
    return [t for i, t in enumerate(planned) if i % s_total == s_idx]
