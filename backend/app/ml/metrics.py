from __future__ import annotations

import math
from typing import Iterable


def compute_mae(y_true: Iterable[float], y_pred: Iterable[float]) -> float | None:
    pairs = [(float(t), float(p)) for t, p in zip(y_true, y_pred)]
    if not pairs:
        return None
    return sum(abs(t - p) for t, p in pairs) / len(pairs)


def compute_rmse(y_true: Iterable[float], y_pred: Iterable[float]) -> float | None:
    pairs = [(float(t), float(p)) for t, p in zip(y_true, y_pred)]
    if not pairs:
        return None
    return math.sqrt(sum((t - p) ** 2 for t, p in pairs) / len(pairs))


def compute_wmape(y_true: Iterable[float], y_pred: Iterable[float]) -> tuple[float | None, bool]:
    """Compute Weighted Mean Absolute Percentage Error.

    Returns (wmape, wmape_available). When total actual demand is zero,
    WMAPE is undefined and returns (None, False).
    """
    pairs = [(float(t), float(p)) for t, p in zip(y_true, y_pred)]
    if not pairs:
        return None, False
    denom = sum(abs(t) for t, _ in pairs)
    if denom <= 1e-9:
        return None, False
    num = sum(abs(t - p) for t, p in pairs)
    return num / denom, True


def compute_relative_wmape_change_pct(
    candidate_wmape: float | None, baseline_wmape: float | None
) -> tuple[float | None, bool | None]:
    """Return (% change vs baseline, meets 15-20%+ improvement target)."""
    if candidate_wmape is None or baseline_wmape is None or baseline_wmape <= 1e-9:
        return None, None
    rel_pct = ((candidate_wmape - baseline_wmape) / baseline_wmape) * 100.0
    # Negative relative change indicates error reduction; <= -15% meets/exceeds the 15-20% reduction target
    meets_target = rel_pct <= -15.0
    return round(rel_pct, 2), meets_target


def validate_forecast_quantiles(
    point_forecast: float,
    p10: float | None = None,
    p50: float | None = None,
    p90: float | None = None,
) -> None:
    """Validate that forecast outputs are finite, nonnegative, and ordered (P10 <= P50 <= P90)."""
    if not math.isfinite(point_forecast) or point_forecast < 0:
        raise ValueError(f"Invalid point_forecast={point_forecast}: must be finite and >= 0")

    quantiles = [q for q in (p10, p50, p90) if q is not None]
    for q in quantiles:
        if not math.isfinite(q) or q < 0:
            raise ValueError(f"Invalid quantile value={q}: must be finite and >= 0")

    if p10 is not None and p50 is not None and p10 > p50 + 1e-6:
        raise ValueError(f"Quantile ordering violated: p10 ({p10}) > p50 ({p50})")
    if p50 is not None and p90 is not None and p50 > p90 + 1e-6:
        raise ValueError(f"Quantile ordering violated: p50 ({p50}) > p90 ({p90})")
    if p10 is not None and p90 is not None and p10 > p90 + 1e-6:
        raise ValueError(f"Quantile ordering violated: p10 ({p10}) > p90 ({p90})")
