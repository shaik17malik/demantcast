from __future__ import annotations

import hashlib
import logging
import pickle
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ml.metrics import (
    compute_mae,
    compute_relative_wmape_change_pct,
    compute_rmse,
    compute_wmape,
    validate_forecast_quantiles,
)
from app.models import (
    DailySale,
    DatasetVersion,
    ForecastResult,
    ForecastRun,
    ModelMetric,
    ModelVersion,
    Sku,
    Warehouse,
)

logger = logging.getLogger(__name__)

def load_model_class(name: str):
    """Import only the selected model implementation to keep API startup lightweight."""
    if name == "seasonal_naive":
        from app.ml.models_baseline import SeasonalNaiveModel
        return SeasonalNaiveModel
    if name == "sarima":
        from app.ml.models_baseline import SarimaBaselineModel
        return SarimaBaselineModel
    if name == "xgboost":
        from app.ml.models_ml import XGBoostQuantileModel
        return XGBoostQuantileModel
    if name == "lstm":
        from app.ml.models_ml import LSTMForecasterModel
        return LSTMForecasterModel
    if name == "tft":
        from app.ml.models_tft import TFTForecasterModel
        return TFTForecasterModel
    raise ValueError(f"Unknown model name: {name}")



HORIZONS = [7, 14, 28]


def load_sales_dataframe(db: Session, max_date: date | None = None) -> pd.DataFrame:
    stmt = (
        select(
            DailySale.sku_id,
            DailySale.warehouse_id,
            Sku.sku_code,
            Sku.category,
            Warehouse.code.label("warehouse_code"),
            DailySale.sale_date,
            DailySale.units_sold,
            DailySale.is_missing,
            DailySale.is_stockout_constrained,
            DailySale.promo_flag,
            DailySale.discount_pct,
            DailySale.holiday_flag,
            DailySale.unit_price,
            DailySale.competitor_price,
            DailySale.web_trend_index,
            DailySale.macro_index,
        )
        .join(Sku, DailySale.sku_id == Sku.id)
        .join(Warehouse, DailySale.warehouse_id == Warehouse.id)
    )
    if max_date is not None:
        stmt = stmt.where(DailySale.sale_date <= max_date)

    rows = db.execute(stmt).all()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=[
        "sku_id", "warehouse_id", "sku_code", "category", "warehouse_code",
        "sale_date", "units_sold", "is_missing", "is_stockout_constrained",
        "promo_flag", "discount_pct", "holiday_flag", "unit_price",
        "competitor_price", "web_trend_index", "macro_index",
    ])
    df["sale_date"] = pd.to_datetime(df["sale_date"]).dt.date
    return df


def save_model_artifact(model_obj: object, version_tag: str) -> tuple[str, str]:
    settings = get_settings()
    artifact_file = settings.artifact_path / f"{version_tag}.pkl"
    with open(artifact_file, "wb") as f:
        pickle.dump(model_obj, f)
    checksum = hashlib.sha256(artifact_file.read_bytes()).hexdigest()
    return str(artifact_file), checksum


def verify_and_load_artifact(
    artifact_path: str | None,
    expected_checksum: str | None,
    series_keys: list[tuple[int, int]],
    cutoff_date: date,
    sales_df: pd.DataFrame,
) -> object:
    if not artifact_path:
        raise FileNotFoundError("Model artifact path is missing.")
    path = Path(artifact_path)
    if not path.exists():
        raise FileNotFoundError(f"Model artifact not found at {artifact_path}")
    actual_checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected_checksum and actual_checksum != expected_checksum:
        raise ValueError("Model artifact checksum mismatch — checkpoint integrity check failed.")

    with open(path, "rb") as f:
        model_obj = pickle.load(f)

    # Verify the loaded model can produce valid finite, nonnegative, ordered forecasts
    probe_keys = series_keys[:2] if series_keys else []
    if probe_keys:
        sample_preds = model_obj.predict(probe_keys, cutoff_date, horizon_days=7, sales_df=sales_df)
        if not sample_preds:
            raise ValueError("Model verification returned empty predictions.")
        for row in sample_preds:
            validate_forecast_quantiles(
                row["point_forecast"], row["p10"], row["p50"], row["p90"]
            )
    return model_obj


def evaluate_rolling_origin(
    model_cls,
    sales_df: pd.DataFrame,
    fold_cutoffs: list[date],
    horizons: list[int] = HORIZONS,
) -> dict[int, dict]:
    """Chronological rolling-origin backtest evaluated identically across models."""
    all_keys = sorted(
        {(int(r.sku_id), int(r.warehouse_id)) for r in sales_df[["sku_id", "warehouse_id"]].drop_duplicates().itertuples()}
    )
    max_horizon = max(horizons)
    eval_pairs: dict[int, dict[str, list[float]]] = {h: {"y_true": [], "y_pred": []} for h in horizons}
    eval_dates: dict[int, list[date]] = {h: [] for h in horizons}

    for cutoff in fold_cutoffs:
        model = model_cls()
        model.fit(sales_df, cutoff)
        preds = model.predict(all_keys, cutoff, max_horizon, sales_df=sales_df)
        pred_lookup = {
            (p["sku_id"], p["warehouse_id"], p["forecast_date"]): p["point_forecast"]
            for p in preds
        }

        actuals_window = sales_df[
            (sales_df["sale_date"] > cutoff)
            & (sales_df["sale_date"] <= cutoff + timedelta(days=max_horizon))
            & (~sales_df["is_missing"])
            & (sales_df["units_sold"].notna())
        ]

        for row in actuals_window.itertuples():
            step = (row.sale_date - cutoff).days
            p_val = pred_lookup.get((int(row.sku_id), int(row.warehouse_id), row.sale_date))
            if p_val is None:
                continue
            actual = float(row.units_sold)
            for h in horizons:
                if 1 <= step <= h:
                    eval_pairs[h]["y_true"].append(actual)
                    eval_pairs[h]["y_pred"].append(float(p_val))
                    eval_dates[h].append(row.sale_date)

    results: dict[int, dict] = {}
    for h in horizons:
        yt = eval_pairs[h]["y_true"]
        yp = eval_pairs[h]["y_pred"]
        wmape_val, wmape_avail = compute_wmape(yt, yp)
        dates = eval_dates[h]
        results[h] = {
            "horizon_days": h,
            "eval_start_date": min(dates) if dates else fold_cutoffs[0] + timedelta(days=1),
            "eval_end_date": max(dates) if dates else fold_cutoffs[-1] + timedelta(days=h),
            "n_series": len(all_keys),
            "n_points": len(yt),
            "mae": round(compute_mae(yt, yp), 4) if yt else None,
            "rmse": round(compute_rmse(yt, yp), 4) if yt else None,
            "wmape": round(wmape_val, 4) if wmape_val is not None else None,
            "wmape_available": wmape_avail,
        }
    return results


def train_and_evaluate_models(
    db: Session,
    model_names: list[str],
    activate_best_if_none: bool = False,
) -> list[ModelVersion]:
    """Train requested models, run chronological backtests, verify checkpoints, and persist."""
    sales_df = load_sales_dataframe(db)
    if sales_df.empty:
        raise ValueError("Cannot train models: no daily sales data is present.")

    max_date = max(sales_df["sale_date"])
    min_date = min(sales_df["sale_date"])
    total_days = (max_date - min_date).days + 1

    # Choose two chronological rolling-origin cutoffs when sufficient history exists
    if total_days >= 90:
        fold_cutoffs = [max_date - timedelta(days=42), max_date - timedelta(days=28)]
    elif total_days >= 45:
        fold_cutoffs = [max_date - timedelta(days=28)]
    else:
        fold_cutoffs = [max_date - timedelta(days=min(14, max(7, total_days // 3)))]

    latest_dataset = db.scalar(
        select(DatasetVersion).order_by(DatasetVersion.id.desc()).limit(1)
    )
    all_keys = sorted(
        {(int(r.sku_id), int(r.warehouse_id)) for r in sales_df[["sku_id", "warehouse_id"]].drop_duplicates().itertuples()}
    )

    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    # Ensure baseline SARIMA is evaluated if present in DB or current batch so relative comparison works
    baseline_wmape_by_horizon: dict[int, float | None] = {}
    existing_sarima = db.scalar(
        select(ModelVersion)
        .where(ModelVersion.model_name == "sarima", ModelVersion.status.in_(["validated", "active"]))
        .order_by(ModelVersion.id.desc())
        .limit(1)
    )
    if existing_sarima is not None:
        for m in existing_sarima.metrics:
            baseline_wmape_by_horizon[m.horizon_days] = m.wmape

    # Order training so baselines run first
    ordered_names = [n for n in ["seasonal_naive", "sarima", "xgboost", "lstm", "tft"] if n in model_names]
    created_models: list[ModelVersion] = []

    for name in ordered_names:
        model_cls = load_model_class(name)
        version_tag = f"{name}-{ts_tag}"
        mv = ModelVersion(
            model_name=name,
            version_tag=version_tag,
            status="training",
            is_baseline=(name in ("seasonal_naive", "sarima")),
            dataset_version_id=latest_dataset.id if latest_dataset else None,
            training_config_json={
                "fold_cutoffs": [c.isoformat() for c in fold_cutoffs],
                "horizons": HORIZONS,
            },
            cutoff_date=max_date,
            horizons_json=HORIZONS,
            explainability_method=getattr(model_cls, "explainability_method", "none"),
            global_drivers_json=[],
        )
        db.add(mv)
        db.flush()

        try:
            eval_metrics = evaluate_rolling_origin(model_cls, sales_df, fold_cutoffs, HORIZONS)
            # Fit final model on all data up to max_date
            final_model = model_cls()
            final_model.fit(sales_df, max_date)
            artifact_path, checksum = save_model_artifact(final_model, version_tag)
            verify_and_load_artifact(artifact_path, checksum, all_keys, max_date, sales_df)

            mv.artifact_path = artifact_path
            mv.artifact_checksum = checksum
            mv.global_drivers_json = getattr(final_model, "global_drivers", [])
            mv.status = "validated"
            mv.validated_at = datetime.now(timezone.utc)

            if name == "sarima":
                for h, res in eval_metrics.items():
                    baseline_wmape_by_horizon[h] = res["wmape"]

            for h, res in eval_metrics.items():
                base_w = baseline_wmape_by_horizon.get(h)
                rel_pct, meets_band = compute_relative_wmape_change_pct(res["wmape"], base_w)
                if name == "sarima":
                    rel_pct = 0.0
                    meets_band = False
                db.add(
                    ModelMetric(
                        model_version_id=mv.id,
                        horizon_days=h,
                        eval_start_date=res["eval_start_date"],
                        eval_end_date=res["eval_end_date"],
                        n_series=res["n_series"],
                        n_points=res["n_points"],
                        mae=res["mae"],
                        rmse=res["rmse"],
                        wmape=res["wmape"],
                        wmape_available=res["wmape_available"],
                        baseline_wmape=base_w,
                        relative_wmape_change_pct=rel_pct,
                        meets_target_band=meets_band,
                    )
                )
            db.flush()
            created_models.append(mv)
        except Exception as exc:
            logger.exception("Model training failed for %s", name)
            mv.status = "failed"
            mv.notes = f"Training failed: {exc}"
            db.flush()
            created_models.append(mv)

    if activate_best_if_none:
        active_exists = db.scalar(
            select(ModelVersion).where(ModelVersion.status == "active").limit(1)
        )
        if active_exists is None:
            # Prefer lowest 14-day WMAPE among validated non-baseline models, else sarima
            validated = [m for m in created_models if m.status == "validated"]
            if validated:
                def score_mv(m: ModelVersion) -> float:
                    m14 = [x for x in m.metrics if x.horizon_days == 14]
                    if m14 and m14[0].wmape is not None:
                        return m14[0].wmape
                    return 999.0
                best = sorted(validated, key=score_mv)[0]
                best.status = "active"
                best.activated_at = datetime.now(timezone.utc)
                db.flush()

    db.commit()
    return created_models


def activate_model_version(db: Session, model_version_id: int) -> ModelVersion:
    mv = db.scalar(select(ModelVersion).where(ModelVersion.id == model_version_id))
    if mv is None:
        raise ValueError(f"Model version {model_version_id} not found.")
    if mv.status not in ("validated", "active", "retired"):
        raise ValueError(
            f"Cannot activate model {mv.version_tag} with status '{mv.status}'. Only validated models can be activated."
        )

    sales_df = load_sales_dataframe(db)
    all_keys = sorted(
        {(int(r.sku_id), int(r.warehouse_id)) for r in sales_df[["sku_id", "warehouse_id"]].drop_duplicates().itertuples()}
    )
    cutoff = mv.cutoff_date or (max(sales_df["sale_date"]) if not sales_df.empty else date.today())

    # Verify artifact loads & generates valid quantiles BEFORE deactivating the current model
    verify_and_load_artifact(
        mv.artifact_path, mv.artifact_checksum, all_keys, cutoff, sales_df
    )

    # Retire existing active models atomically
    currently_active = db.scalars(
        select(ModelVersion).where(ModelVersion.status == "active", ModelVersion.id != mv.id)
    ).all()
    for prev in currently_active:
        prev.status = "retired"

    mv.status = "active"
    mv.activated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(mv)
    return mv


def run_forecast_job(
    db: Session,
    horizon_days: int = 14,
    model_version_id: int | None = None,
    created_by_id: int | None = None,
    job_id: int | None = None,
) -> ForecastRun:
    if model_version_id is not None:
        mv = db.scalar(select(ModelVersion).where(ModelVersion.id == model_version_id))
    else:
        mv = db.scalar(
            select(ModelVersion).where(ModelVersion.status == "active").order_by(ModelVersion.id.desc()).limit(1)
        )
    if mv is None:
        raise ValueError("No active model version is available. Train and activate a model first.")

    sales_df = load_sales_dataframe(db)
    if sales_df.empty:
        raise ValueError("No historical sales data available to generate a forecast.")

    cutoff_date = max(sales_df["sale_date"])
    all_keys = sorted(
        {(int(r.sku_id), int(r.warehouse_id)) for r in sales_df[["sku_id", "warehouse_id"]].drop_duplicates().itertuples()}
    )

    model_obj = verify_and_load_artifact(
        mv.artifact_path, mv.artifact_checksum, all_keys, cutoff_date, sales_df
    )
    latest_dataset = db.scalar(select(DatasetVersion).order_by(DatasetVersion.id.desc()).limit(1))

    run = ForecastRun(
        model_version_id=mv.id,
        dataset_version_id=latest_dataset.id if latest_dataset else None,
        job_id=job_id,
        cutoff_date=cutoff_date,
        horizon_days=horizon_days,
        status="running",
        summary_json={},
        created_by_id=created_by_id,
    )
    db.add(run)
    db.flush()

    try:
        preds = model_obj.predict(all_keys, cutoff_date, horizon_days, sales_df=sales_df)
        total_demand = 0.0
        has_uncertainty = any(p["has_uncertainty"] for p in preds)
        for p in preds:
            validate_forecast_quantiles(p["point_forecast"], p["p10"], p["p50"], p["p90"])
            total_demand += float(p["point_forecast"])
            db.add(
                ForecastResult(
                    forecast_run_id=run.id,
                    sku_id=p["sku_id"],
                    warehouse_id=p["warehouse_id"],
                    forecast_date=p["forecast_date"],
                    horizon_step=p["horizon_step"],
                    point_forecast=p["point_forecast"],
                    p10=p["p10"],
                    p50=p["p50"],
                    p90=p["p90"],
                    has_uncertainty=p["has_uncertainty"],
                    drivers_json=p["drivers"],
                )
            )

        run.status = "published"
        run.published_at = datetime.now(timezone.utc)
        run.summary_json = {
            "total_forecast_units": round(total_demand, 2),
            "series_count": len(all_keys),
            "result_rows": len(preds),
            "has_uncertainty": has_uncertainty,
        }
        db.commit()
        db.refresh(run)
        return run
    except Exception:
        db.rollback()
        raise
