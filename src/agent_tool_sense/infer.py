"""Exact statistical inference helpers (Wilson CI, exact paired McNemar, Holm adjustment, MDE)."""
from __future__ import annotations

import math


def _norm_ppf(q: float) -> float:
    lo, hi = -6.0, 6.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        cdf = 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0)))
        if cdf < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def wilson_ci(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    z = _norm_ppf(1.0 - alpha / 2.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def exact_mcnemar(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value for discordant pair counts (b, c)."""
    n = b + c
    if n <= 0:
        return 1.0
    m = min(b, c)
    # Sum binomial probabilities in log-space for large n stability
    log_half_n = -n * math.log(2.0)
    tail = 0.0
    for i in range(0, m + 1):
        log_p = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + log_half_n
        tail += math.exp(log_p)
    return min(1.0, round(2.0 * tail, 12))


def holm_adjust(p_values: dict[str, float]) -> dict[str, float]:
    """Step-down Holm-Bonferroni family-wise error adjustment."""
    if not p_values:
        return {}
    items = sorted(p_values.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for idx, (key, p) in enumerate(items):
        val = min(1.0, p * (m - idx))
        running_max = max(running_max, val)
        adjusted[key] = round(running_max, 12)
    return adjusted


def paired_mde_points(n: int, alpha: float = 0.05, power: float = 0.80, rho: float = 0.35) -> float:
    if n <= 0:
        return 100.0
    z_a = _norm_ppf(1.0 - alpha / 2.0)
    z_b = _norm_ppf(power)
    se = math.sqrt(2.0 * 0.25 * (1.0 - rho) / n)
    return round(min(100.0, (z_a + z_b) * se * 100.0), 1)
