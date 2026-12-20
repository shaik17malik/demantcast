from __future__ import annotations

import warnings
from datetime import date, timedelta
import numpy as np
import pandas as pd
from statsmodels.tsa.statespace.sarimax import SARIMAX

from app.ml.features import prepare_uncensored_series
from app.ml.metrics import validate_forecast_quantiles


class SeasonalNaiveModel:
    model_name = "seasonal_naive"
    is_baseline = True
    explainability_method = "none"

    def __init__(self) -> None:
        self.series_history: dict[tuple[int, int], list[float]] = {}
        self.cutoff_date: date | None = None

    def fit(self, sales_df: pd.DataFrame, cutoff_date: date) -> "SeasonalNaiveModel":
        self.cutoff_date = cutoff_date
        hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
        if hist.empty:
            self.series_history = {}
            return self
        cleaned = prepare_uncensored_series(hist)
        self.series_history = {}
        for (sku_id, wh_id), grp in cleaned.groupby(["sku_id", "warehouse_id"], sort=False):
            g = grp.sort_values("sale_date")
            self.series_history[(int(sku_id), int(wh_id))] = g["demand_signal"].tolist()
        return self

    def predict(
        self,
        series_keys: list[tuple[int, int]],
        cutoff_date: date,
        horizon_days: int,
        sales_df: pd.DataFrame | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        for sku_id, wh_id in series_keys:
            hist = self.series_history.get((sku_id, wh_id), [])
            for step in range(1, horizon_days + 1):
                f_date = cutoff_date + timedelta(days=step)
                if len(hist) >= 7:
                    # 7-day seasonal pattern cycling forward
                    idx = len(hist) - 7 + ((step - 1) % 7)
                    val = max(0.0, float(hist[idx]))
                elif hist:
                    val = max(0.0, float(np.mean(hist)))
                else:
                    val = 0.0
                val = round(val, 2)
                validate_forecast_quantiles(val)
                rows.append(
                    {
                        "sku_id": sku_id,
                        "warehouse_id": wh_id,
                        "forecast_date": f_date,
                        "horizon_step": step,
                        "point_forecast": val,
                        "p10": None,
                        "p50": None,
                        "p90": None,
                        "has_uncertainty": False,
                        "drivers": [],
                    }
                )
        return rows


class SarimaBaselineModel:
    model_name = "sarima"
    is_baseline = True
    explainability_method = "none"

    def __init__(self) -> None:
        self.series_models: dict[tuple[int, int], object] = {}
        self.fallback_histories: dict[tuple[int, int], list[float]] = {}
        self.cutoff_date: date | None = None

    def fit(self, sales_df: pd.DataFrame, cutoff_date: date) -> "SarimaBaselineModel":
        self.cutoff_date = cutoff_date
        self.series_models = {}
        self.fallback_histories = {}
        hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
        if hist.empty:
            return self
        cleaned = prepare_uncensored_series(hist)

        for (sku_id, wh_id), grp in cleaned.groupby(["sku_id", "warehouse_id"], sort=False):
            key = (int(sku_id), int(wh_id))
            g = grp.sort_values("sale_date")
            vals = np.asarray(g["demand_signal"].tolist(), dtype=float)
            self.fallback_histories[key] = vals.tolist()

            if len(vals) < 28 or float(np.std(vals)) < 1e-4:
                self.series_models[key] = None
                continue

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    model = SARIMAX(
                        vals,
                        order=(1, 0, 1),
                        seasonal_order=(1, 0, 1, 7),
                        trend="c",
                        enforce_stationarity=False,
                        enforce_invertibility=False,
                    )
                    fit_res = model.fit(disp=False, maxiter=40)
                    self.series_models[key] = fit_res
            except Exception:
                self.series_models[key] = None

        return self

    def predict(
        self,
        series_keys: list[tuple[int, int]],
        cutoff_date: date,
        horizon_days: int,
        sales_df: pd.DataFrame | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        for sku_id, wh_id in series_keys:
            key = (sku_id, wh_id)
            fit_res = self.series_models.get(key)
            hist = self.fallback_histories.get(key, [])

            if fit_res is not None:
                try:
                    fc = fit_res.get_forecast(steps=horizon_days)
                    mean = np.maximum(0.0, np.asarray(fc.predicted_mean, dtype=float))
                    ci = np.asarray(fc.conf_int(alpha=0.20), dtype=float)
                    for step in range(1, horizon_days + 1):
                        f_date = cutoff_date + timedelta(days=step)
                        pt = round(float(mean[step - 1]), 2)
                        lo = round(max(0.0, min(pt, float(ci[step - 1, 0]))), 2)
                        hi = round(max(pt, float(ci[step - 1, 1])), 2)
                        validate_forecast_quantiles(pt, lo, pt, hi)
                        rows.append(
                            {
                                "sku_id": sku_id,
                                "warehouse_id": wh_id,
                                "forecast_date": f_date,
                                "horizon_step": step,
                                "point_forecast": pt,
                                "p10": lo,
                                "p50": pt,
                                "p90": hi,
                                "has_uncertainty": True,
                                "drivers": [],
                            }
                        )
                    continue
                except Exception:
                    pass

            # Fallback for short/constant/failed series
            for step in range(1, horizon_days + 1):
                f_date = cutoff_date + timedelta(days=step)
                if len(hist) >= 7:
                    pt = round(max(0.0, float(hist[len(hist) - 7 + ((step - 1) % 7)])), 2)
                elif hist:
                    pt = round(max(0.0, float(np.mean(hist))), 2)
                else:
                    pt = 0.0
                validate_forecast_quantiles(pt)
                rows.append(
                    {
                        "sku_id": sku_id,
                        "warehouse_id": wh_id,
                        "forecast_date": f_date,
                        "horizon_step": step,
                        "point_forecast": pt,
                        "p10": None,
                        "p50": None,
                        "p90": None,
                        "has_uncertainty": False,
                        "drivers": [],
                    }
                )
        return rows
