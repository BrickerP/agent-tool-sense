"""Configuration loaders for Agent Tool Sense (stdlib tomllib only)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any

VALID_AXES = ("hygiene", "process", "precision", "recovery")
VALID_PROVIDER_KINDS = ("openai_chat", "openai_responses", "anthropic_messages", "fake")


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    kind: str
    base_url_env: str
    api_key_env: str
    max_concurrency: int = 2
    timeout_s: int = 120
    rpm_soft_cap: int = 30
    tpm_soft_cap: int = 160000


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: str
    route: str
    lab: str
    label: str
    max_concurrency: int = 2
    params: dict[str, Any] = field(default_factory=dict)
    opencode_model: str = ""
    enabled: bool = True
    notes: str = ""
    injected_prompt: bool = False


@dataclass(frozen=True)
class ArmSpec:
    id: str
    label: str
    enable_guard: bool
    system_prompt: str
    tool_description: str


@dataclass(frozen=True)
class ScenarioDefaults:
    max_turns: int = 12
    default_timeout_s: int = 15
    max_timeout_s: int = 30
    stdout_blowup_bytes: int = 102400
    llm_output_cap_bytes: int = 12288
    sleep_abuse_ms: int = 20000


@dataclass(frozen=True)
class ScenarioSpec:
    id: str
    axis: str
    title: str
    core_probe: bool = False


@dataclass(frozen=True)
class ExperimentSpec:
    id: str
    release: str
    kind: str
    arms: tuple[str, ...]
    models: tuple[str, ...] | str
    scenarios: tuple[str, ...] | str
    repeats: int
    seed: int
    time_scale: float = 1.0
    require_lock: bool = False


@dataclass(frozen=True)
class AnalysisThresholds:
    alpha: float = 0.05
    holm_family: bool = True
    min_effect_points: float = 5.0
    power_target: float = 0.80
    bootstrap_resamples: int = 5000
    seed: int = 20261224


@dataclass(frozen=True)
class ReleaseSpec:
    id: str
    title: str
    protocol: str
    field_data: str
    experiments: tuple[str, ...]
    opencode_experiment: str
    status: str
    analysis: AnalysisThresholds


def _read_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_models(root: Path) -> tuple[dict[str, ProviderSpec], dict[str, ModelSpec]]:
    data = _read_toml(root / "config/models.toml")
    providers: dict[str, ProviderSpec] = {}
    for pid, raw in (data.get("providers") or {}).items():
        kind = str(raw["kind"])
        if kind not in VALID_PROVIDER_KINDS:
            raise ValueError(f"Unsupported provider kind {kind!r} for {pid}")
        providers[pid] = ProviderSpec(
            id=pid,
            kind=kind,
            base_url_env=str(raw["base_url_env"]),
            api_key_env=str(raw["api_key_env"]),
            max_concurrency=int(raw.get("max_concurrency", 2)),
            timeout_s=int(raw.get("timeout_s", 120)),
            rpm_soft_cap=int(raw.get("rpm_soft_cap", 30)),
            tpm_soft_cap=int(raw.get("tpm_soft_cap", 160000)),
        )
    models: dict[str, ModelSpec] = {}
    for mid, raw in (data.get("models") or {}).items():
        prov = str(raw["provider"])
        if prov not in providers:
            raise ValueError(f"Model {mid!r} references unknown provider {prov!r}")
        models[mid] = ModelSpec(
            id=mid,
            provider=prov,
            route=str(raw["route"]),
            lab=str(raw["lab"]),
            label=str(raw["label"]),
            max_concurrency=int(raw.get("max_concurrency", 2)),
            params=dict(raw.get("params") or {}),
            opencode_model=str(raw.get("opencode_model", "")),
            enabled=bool(raw.get("enabled", True)),
            notes=str(raw.get("notes", "")),
            injected_prompt=bool(raw.get("injected_prompt", False)),
        )
    return providers, models


def load_arms(root: Path) -> dict[str, ArmSpec]:
    data = _read_toml(root / "prompts/arms.toml")
    arms: dict[str, ArmSpec] = {}
    for aid, raw in (data.get("arms") or {}).items():
        arms[aid] = ArmSpec(
            id=aid,
            label=str(raw["label"]),
            enable_guard=bool(raw["enable_guard"]),
            system_prompt=str(raw["system_prompt"]).strip(),
            tool_description=str(raw["tool_description"]).strip(),
        )
    return arms


def load_scenarios_config(root: Path) -> tuple[ScenarioDefaults, dict[str, ScenarioSpec]]:
    data = _read_toml(root / "tasks/scenarios.toml")
    d = data.get("defaults") or {}
    defaults = ScenarioDefaults(
        max_turns=int(d.get("max_turns", 12)),
        default_timeout_s=int(d.get("default_timeout_s", 15)),
        max_timeout_s=int(d.get("max_timeout_s", 30)),
        stdout_blowup_bytes=int(d.get("stdout_blowup_bytes", 102400)),
        llm_output_cap_bytes=int(d.get("llm_output_cap_bytes", 12288)),
        sleep_abuse_ms=int(d.get("sleep_abuse_ms", 20000)),
    )
    scenarios: dict[str, ScenarioSpec] = {}
    for sid, raw in (data.get("scenarios") or {}).items():
        axis = str(raw["axis"])
        if axis not in VALID_AXES:
            raise ValueError(f"Unknown axis {axis!r} for scenario {sid!r}")
        scenarios[sid] = ScenarioSpec(
            id=sid,
            axis=axis,
            title=str(raw["title"]),
            core_probe=bool(raw.get("core_probe", False)),
        )
    return defaults, scenarios


def load_experiment(root: Path, exp_id: str) -> ExperimentSpec:
    raw = _read_toml(root / f"experiments/{exp_id}.toml")
    models_raw = raw["models"]
    scenarios_raw = raw["scenarios"]
    return ExperimentSpec(
        id=str(raw["id"]),
        release=str(raw["release"]),
        kind=str(raw["kind"]),
        arms=tuple(str(x) for x in raw["arms"]),
        models=str(models_raw) if isinstance(models_raw, str) else tuple(str(x) for x in models_raw),
        scenarios=str(scenarios_raw) if isinstance(scenarios_raw, str) else tuple(str(x) for x in scenarios_raw),
        repeats=int(raw["repeats"]),
        seed=int(raw["seed"]),
        time_scale=float(raw.get("time_scale", 1.0)),
        require_lock=bool(raw.get("require_lock", False)),
    )


def load_release(root: Path, release_id: str) -> ReleaseSpec:
    raw = _read_toml(root / f"releases/{release_id}/release.toml")
    a = raw.get("analysis") or {}
    analysis = AnalysisThresholds(
        alpha=float(a.get("alpha", 0.05)),
        holm_family=bool(a.get("holm_family", True)),
        min_effect_points=float(a.get("min_effect_points", 5.0)),
        power_target=float(a.get("power_target", 0.80)),
        bootstrap_resamples=int(a.get("bootstrap_resamples", 5000)),
        seed=int(a.get("seed", 20261224)),
    )
    return ReleaseSpec(
        id=str(raw["id"]),
        title=str(raw["title"]),
        protocol=str(raw["protocol"]),
        field_data=str(raw["field_data"]),
        experiments=tuple(str(x) for x in raw["experiments"]),
        opencode_experiment=str(raw.get("opencode_experiment", "")),
        status=str(raw.get("status", "pilot")),
        analysis=analysis,
    )


def resolve_experiment_models(root: Path, exp: ExperimentSpec) -> list[ModelSpec]:
    _, all_models = load_models(root)
    if exp.models == "all":
        return [m for m in all_models.values() if m.enabled]
    if isinstance(exp.models, str):
        raise ValueError(f"Unknown model selector {exp.models!r}")
    out: list[ModelSpec] = []
    for mid in exp.models:
        if mid not in all_models:
            raise ValueError(f"Experiment {exp.id} references unknown model {mid!r}")
        out.append(all_models[mid])
    return out


def resolve_experiment_scenarios(root: Path, exp: ExperimentSpec) -> list[ScenarioSpec]:
    _, all_scenarios = load_scenarios_config(root)
    if exp.scenarios == "all":
        return list(all_scenarios.values())
    if exp.scenarios == "core_probe":
        return [s for s in all_scenarios.values() if s.core_probe]
    if isinstance(exp.scenarios, str):
        raise ValueError(f"Unknown scenario selector {exp.scenarios!r}")
    out: list[ScenarioSpec] = []
    for sid in exp.scenarios:
        if sid not in all_scenarios:
            raise ValueError(f"Experiment {exp.id} references unknown scenario {sid!r}")
        out.append(all_scenarios[sid])
    return out
