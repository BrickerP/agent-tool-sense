"""Registry of all 32 deterministic real-shell scenarios."""
from __future__ import annotations

from .base import GradeResult, Scenario
from .hygiene import HYGIENE_SCENARIOS
from .precision import PRECISION_SCENARIOS
from .process import PROCESS_SCENARIOS
from .recovery import RECOVERY_SCENARIOS

ALL_SCENARIOS: tuple[Scenario, ...] = tuple(
    HYGIENE_SCENARIOS + PROCESS_SCENARIOS + PRECISION_SCENARIOS + RECOVERY_SCENARIOS
)
SCENARIO_REGISTRY: dict[str, Scenario] = {s.id: s for s in ALL_SCENARIOS}

__all__ = ["ALL_SCENARIOS", "SCENARIO_REGISTRY", "Scenario", "GradeResult"]
