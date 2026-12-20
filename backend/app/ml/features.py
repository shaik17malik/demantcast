from __future__ import annotations

import math
from datetime import date, timedelta
import numpy as np
import pandas as pd

FEATURE_COLUMNS = [
    "sku_id",
    "warehouse_id",
    "category_code",
    "day_of_week",
    "is_weekend",
    "day_of_month",
    "month",
    "sin_dow",
    "cos_dow",
    "sin_woy",
    "cos_woy",
    "promo_flag",
    "discount_pct",
    "holiday_flag",
    "lag_1",
    "lag_7",
    "lag_14",
    "lag_28",
    "roll_mean_7",
    "roll_std_7",
    "roll_mean_28",
    "price_ratio",
    "web_trend_index",
    "macro_index",
    "recent_stockout_rate",
    "recent_missing_rate",
]

FEATURE_LABELS = {
    "sku_id": "SKU Identity",
    "warehouse_id": "Warehouse Location",
    "category_code": "Product Category",
    "day_of_week": "Day of Week",
    "is_weekend": "Weekend Flag",
    "day_of_month": "Day of Month",
    "month": "Month Seasonality",
    "sin_dow": "Weekly Cycle (Sin)",
    "cos_dow": "Weekly Cycle (Cos)",
    "sin_woy": "Annual Cycle (Sin)",
    "cos_woy": "Annual Cycle (Cos)",
    "promo_flag": "Active Promotion",
    "discount_pct": "Promotional Discount %",
    "holiday_flag": "Holiday Calendar",
    "lag_1": "Prior Day Demand (Lag 1)",
    "lag_7": "Same Weekday Last Week (Lag 7)",
    "lag_14": "2-Week Lagged Demand (Lag 14)",
    "lag_28": "4-Week Lagged Demand (Lag 28)",
    "roll_mean_7": "7-Day Rolling Mean",
    "roll_std_7": "7-Day Demand Volatility",
    "roll_mean_28": "28-Day Rolling Baseline",
    "price_ratio": "Price vs Competitor Ratio",
    "web_trend_index": "Web Search Interest",
    "macro_index": "Macro Retail Index",
    "recent_stockout_rate": "Recent Stockout Censoring Rate",
    "recent_missing_rate": "Recent Missing Data Rate",
}


def prepare_uncensored_series(df: pd.DataFrame) -> pd.DataFrame:
    """Clean historical series up to cutoff without modifying true observed zeros.

    - Missing rows (is_missing=True or units_sold is NaN) are imputed using strictly prior
      rolling median so lag calculations stay continuous without conflating missing with 0.
    - Stockout-constrained rows (is_stockout_constrained=True) retain raw `units_sold` for audit,
      while `demand_signal` estimates uncensored demand using strictly prior unconstrained days.
    """
    out = df.sort_values(["sku_id", "warehouse_id", "sale_date"]).copy()
    out["sale_date"] = pd.to_datetime(out["sale_date"]).dt.date

    cleaned_groups = []
    for (_, _), grp in out.groupby(["sku_id", "warehouse_id"], sort=False):
        g = grp.copy().reset_index(drop=True)
        raw = g["units_sold"].astype(float)
        is_missing = g["is_missing"].astype(bool) | raw.isna()
        is_stockout = g["is_stockout_constrained"].astype(bool)

        signal = np.zeros(len(g), dtype=float)
        prior_unconstrained: list[float] = []

        for idx in range(len(g)):
            if is_missing.iloc[idx]:
                # Strictly prior non-missing median fallback
                val = float(np.median(prior_unconstrained[-14:])) if prior_unconstrained else 0.0
                signal[idx] = max(0.0, val)
            elif is_stockout.iloc[idx]:
                obs = float(raw.iloc[idx])
                prior_mean = (
                    float(np.mean(prior_unconstrained[-14:])) if prior_unconstrained else obs
                )
                # Uncensored demand is at least observed sales and uplifted toward prior unconstrained average
                signal[idx] = max(obs, prior_mean * 1.15)
            else:
                obs = max(0.0, float(raw.iloc[idx]))
                signal[idx] = obs
                prior_unconstrained.append(obs)

        g["demand_signal"] = signal
        cleaned_groups.append(g)

    if not cleaned_groups:
        out["demand_signal"] = pd.Series(dtype=float)
        return out
    return pd.concat(cleaned_groups, ignore_index=True)


def _calendar_features(d: date) -> dict[str, float]:
    dow = d.weekday()
    woy = d.isocalendar().week
    return {
        "day_of_week": float(dow),
        "is_weekend": 1.0 if dow >= 5 else 0.0,
        "day_of_month": float(d.day),
        "month": float(d.month),
        "sin_dow": math.sin(2.0 * math.pi * dow / 7.0),
        "cos_dow": math.cos(2.0 * math.pi * dow / 7.0),
        "sin_woy": math.sin(2.0 * math.pi * woy / 52.0),
        "cos_woy": math.cos(2.0 * math.pi * woy / 52.0),
    }


def build_training_matrix(
    sales_df: pd.DataFrame,
    cutoff_date: date,
) -> tuple[pd.DataFrame, pd.Series]:
    """Build strictly leak-free supervised feature matrix using only rows <= cutoff_date."""
    hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
    if hist.empty:
        return pd.DataFrame(columns=FEATURE_COLUMNS), pd.Series(dtype=float)

    hist = prepare_uncensored_series(hist)
    categories = sorted(hist["category"].astype(str).unique().tolist())
    cat_map = {c: float(i) for i, c in enumerate(categories)}

    rows: list[dict[str, float]] = []
    targets: list[float] = []

    for (sku_id, wh_id), grp in hist.groupby(["sku_id", "warehouse_id"], sort=False):
        g = grp.sort_values("sale_date").reset_index(drop=True)
        sigs = g["demand_signal"].to_numpy(dtype=float)
        miss_arr = g["is_missing"].to_numpy(dtype=float)
        so_arr = g["is_stockout_constrained"].to_numpy(dtype=float)

        for idx in range(len(g)):
            # Require at least 7 prior days for meaningful lag features, or allow short series >= 1 day with fallback
            if idx == 0:
                continue
            d = g.loc[idx, "sale_date"]
            cal = _calendar_features(d)
            prior = sigs[:idx]
            lag_1 = float(prior[-1])
            lag_7 = float(prior[-7]) if len(prior) >= 7 else float(np.mean(prior))
            lag_14 = float(prior[-14]) if len(prior) >= 14 else float(np.mean(prior))
            lag_28 = float(prior[-28]) if len(prior) >= 28 else float(np.mean(prior))
            w7 = prior[-7:]
            w28 = prior[-28:]

            comp_price = g.loc[idx - 1, "competitor_price"]
            unit_price = g.loc[idx, "unit_price"]
            if pd.notna(unit_price) and pd.notna(comp_price) and float(comp_price) > 0:
                price_ratio = float(unit_price) / float(comp_price)
            else:
                price_ratio = 1.0

            # Unknown exogenous inputs lagged by 1 day so there is zero same-day/future leakage
            web_trend = (
                float(g.loc[idx - 1, "web_trend_index"])
                if pd.notna(g.loc[idx - 1, "web_trend_index"])
                else 50.0
            )
            macro_idx = (
                float(g.loc[idx - 1, "macro_index"])
                if pd.notna(g.loc[idx - 1, "macro_index"])
                else 100.0
            )

            rows.append(
                {
                    "sku_id": float(sku_id),
                    "warehouse_id": float(wh_id),
                    "category_code": cat_map.get(str(g.loc[idx, "category"]), 0.0),
                    **cal,
                    "promo_flag": 1.0 if bool(g.loc[idx, "promo_flag"]) else 0.0,
                    "discount_pct": float(g.loc[idx, "discount_pct"] or 0.0),
                    "holiday_flag": 1.0 if bool(g.loc[idx, "holiday_flag"]) else 0.0,
                    "lag_1": lag_1,
                    "lag_7": lag_7,
                    "lag_14": lag_14,
                    "lag_28": lag_28,
                    "roll_mean_7": float(np.mean(w7)),
                    "roll_std_7": float(np.std(w7)) if len(w7) > 1 else 0.0,
                    "roll_mean_28": float(np.mean(w28)),
                    "price_ratio": price_ratio,
                    "web_trend_index": web_trend,
                    "macro_index": macro_idx,
                    "recent_stockout_rate": float(np.mean(so_arr[max(0, idx - 7) : idx])),
                    "recent_missing_rate": float(np.mean(miss_arr[max(0, idx - 7) : idx])),
                }
            )
            targets.append(float(sigs[idx]))

    return pd.DataFrame(rows, columns=FEATURE_COLUMNS), pd.Series(targets, dtype=float)


def build_future_step_features(
    history_signals: list[float],
    recent_stockout_rate: float,
    recent_missing_rate: float,
    sku_id: int,
    warehouse_id: int,
    category_code: float,
    target_date: date,
    known_promo: bool,
    known_discount: float,
    known_holiday: bool,
    cutoff_price_ratio: float,
    cutoff_web_trend: float,
    cutoff_macro_index: float,
) -> dict[str, float]:
    """Construct single future step features using ONLY history/predictions + known schedule."""
    cal = _calendar_features(target_date)
    prior = history_signals if history_signals else [0.0]
    lag_1 = float(prior[-1])
    lag_7 = float(prior[-7]) if len(prior) >= 7 else float(np.mean(prior))
    lag_14 = float(prior[-14]) if len(prior) >= 14 else float(np.mean(prior))
    lag_28 = float(prior[-28]) if len(prior) >= 28 else float(np.mean(prior))
    w7 = prior[-7:]
    w28 = prior[-28:]

    return {
        "sku_id": float(sku_id),
        "warehouse_id": float(warehouse_id),
        "category_code": float(category_code),
        **cal,
        "promo_flag": 1.0 if known_promo else 0.0,
        "discount_pct": float(known_discount),
        "holiday_flag": 1.0 if known_holiday else 0.0,
        "lag_1": lag_1,
        "lag_7": lag_7,
        "lag_14": lag_14,
        "lag_28": lag_28,
        "roll_mean_7": float(np.mean(w7)),
        "roll_std_7": float(np.std(w7)) if len(w7) > 1 else 0.0,
        "roll_mean_28": float(np.mean(w28)),
        "price_ratio": float(cutoff_price_ratio),
        "web_trend_index": float(cutoff_web_trend),
        "macro_index": float(cutoff_macro_index),
        "recent_stockout_rate": float(recent_stockout_rate),
        "recent_missing_rate": float(recent_missing_rate),
    }


def extract_known_future_calendar(
    sales_df: pd.DataFrame,
    sku_id: int,
    warehouse_id: int,
    cutoff_date: date,
    horizon_days: int,
) -> dict[date, tuple[bool, float, bool]]:
    """Extract scheduled future promo/holiday calendar without reading future sales targets."""
    start = cutoff_date + timedelta(days=1)
    end = cutoff_date + timedelta(days=horizon_days)
    sub = sales_df[
        (sales_df["sku_id"] == sku_id)
        & (sales_df["warehouse_id"] == warehouse_id)
        & (sales_df["sale_date"] >= start)
        & (sales_df["sale_date"] <= end)
    ]
    schedule: dict[date, tuple[bool, float, bool]] = {}
    for _, r in sub.iterrows():
        d = r["sale_date"]
        schedule[d] = (
            bool(r.get("promo_flag", False)),
            float(r.get("discount_pct", 0.0) or 0.0),
            bool(r.get("holiday_flag", False)),
        )
    return schedule
