from __future__ import annotations

from datetime import date, timedelta
import math
import random
import pandas as pd
import pytest

from app.ml.features import build_training_matrix, prepare_uncensored_series
from app.ml.metrics import (
    compute_relative_wmape_change_pct,
    compute_wmape,
    validate_forecast_quantiles,
)
from app.ml.models_baseline import SarimaBaselineModel, SeasonalNaiveModel
from app.ml.models_ml import LSTMForecasterModel, XGBoostQuantileModel
from app.ml.models_tft import TFTForecasterModel


def _make_synthetic_df(n_days: int = 85) -> pd.DataFrame:
    start = date(2026, 9, 1)
    rng = random.Random(123)
    rows = []
    for sku_id, wh_id, base in [(1, 1, 50.0), (2, 1, 35.0)]:
        for i in range(n_days):
            d = start + timedelta(days=i)
            promo = i % 14 in (5, 6)
            holiday = i in (30, 60)
            dow_f = 1.2 if d.weekday() >= 5 else 1.0
            val = base * dow_f * (1.4 if promo else 1.0) * (1.3 if holiday else 1.0) + rng.gauss(0, 2.0)
            is_missing = (sku_id == 2 and i == 20)
            is_so = (sku_id == 1 and i == 25)
            rows.append({
                "sku_id": sku_id,
                "warehouse_id": wh_id,
                "sku_code": f"SKU-{sku_id}",
                "category": "TestCat",
                "warehouse_code": "WH-1",
                "sale_date": d,
                "units_sold": None if is_missing else round(max(1.0, val * (0.4 if is_so else 1.0)), 2),
                "is_missing": is_missing,
                "is_stockout_constrained": is_so,
                "promo_flag": promo,
                "discount_pct": 15.0 if promo else 0.0,
                "holiday_flag": holiday,
                "unit_price": 25.0,
                "competitor_price": 27.0,
                "web_trend_index": 55.0 + (15.0 if promo else 0.0),
                "macro_index": 100.0,
            })
    return pd.DataFrame(rows)


def test_wmape_zero_demand_handling():
    val, avail = compute_wmape([0.0, 0.0, 0.0], [1.0, 0.5, 0.0])
    assert val is None
    assert avail is False

    val2, avail2 = compute_wmape([10.0, 20.0], [8.0, 22.0])
    assert avail2 is True
    assert val2 == pytest.approx(4.0 / 30.0)

    rel, meets = compute_relative_wmape_change_pct(0.16, 0.20)
    assert rel == pytest.approx(-20.0)
    assert meets is True


def test_validate_quantiles_enforces_constraints():
    validate_forecast_quantiles(10.0, 5.0, 10.0, 15.0)
    with pytest.raises(ValueError):
        validate_forecast_quantiles(-1.0)
    with pytest.raises(ValueError):
        validate_forecast_quantiles(10.0, 12.0, 10.0, 15.0)
    with pytest.raises(ValueError):
        validate_forecast_quantiles(math.nan)


def test_zero_leakage_training_matrix_and_uncensored_series():
    df = _make_synthetic_df(60)
    cutoff = date(2026, 9, 30)
    # Poison future rows with massive demand to verify cutoff isolation
    poisoned = df.copy()
    poisoned.loc[poisoned["sale_date"] > cutoff, "units_sold"] = 999999.0

    X_clean, y_clean = build_training_matrix(df, cutoff)
    X_pois, y_pois = build_training_matrix(poisoned, cutoff)
    pd.testing.assert_frame_equal(X_clean, X_pois)
    pd.testing.assert_series_equal(y_clean, y_pois)

    cleaned = prepare_uncensored_series(df[df["sale_date"] <= cutoff])
    # Missing row should receive non-zero prior median signal while raw units_sold stays NaN
    miss_row = cleaned[(cleaned["sku_id"] == 2) & (cleaned["is_missing"])].iloc[0]
    assert pd.isna(miss_row["units_sold"])
    assert miss_row["demand_signal"] > 0

    # Stockout row should uplift demand_signal above constrained observation
    so_row = cleaned[(cleaned["sku_id"] == 1) & (cleaned["is_stockout_constrained"])].iloc[0]
    assert so_row["demand_signal"] >= float(so_row["units_sold"])


def test_all_model_families_fit_and_predict_valid_quantiles():
    df = _make_synthetic_df(85)
    cutoff = date(2026, 11, 10)
    keys = [(1, 1), (2, 1)]

    for model in [
        SeasonalNaiveModel(),
        SarimaBaselineModel(),
        XGBoostQuantileModel(n_estimators=40),
        LSTMForecasterModel(seq_len=10, epochs=4),
        TFTForecasterModel(max_encoder_length=14, max_prediction_length=14, max_epochs=2, hidden_size=8),
    ]:
        model.fit(df, cutoff)
        preds = model.predict(keys, cutoff, horizon_days=7, sales_df=df)
        assert len(preds) == 14
        for p in preds:
            validate_forecast_quantiles(p["point_forecast"], p["p10"], p["p50"], p["p90"])
