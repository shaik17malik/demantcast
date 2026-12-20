from __future__ import annotations

from datetime import datetime, timedelta, timezone
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ml.metrics import compute_wmape
from app.models import (
    DailySale,
    ForecastResult,
    ForecastRun,
    ModelVersion,
    MonitoringAlert,
    RetrainingPolicy,
)
from app.services.jobs import enqueue_job


def get_or_create_policy(db: Session) -> RetrainingPolicy:
    policy = db.scalar(select(RetrainingPolicy).order_by(RetrainingPolicy.id.asc()).limit(1))
    if policy is None:
        settings = get_settings()
        policy = RetrainingPolicy(
            wmape_threshold=settings.default_wmape_drift_threshold,
            drift_z_threshold=settings.default_drift_z_threshold,
            cooldown_hours=settings.default_retrain_cooldown_hours,
            auto_retrain_enabled=True,
        )
        db.add(policy)
        db.commit()
        db.refresh(policy)
    return policy


def evaluate_drift_and_trigger(
    db: Session,
    triggered_by_id: int | None = None,
) -> dict:
    """Evaluate realized vs forecast WMAPE and distribution z-score drift against policy."""
    policy = get_or_create_policy(db)
    active_model = db.scalar(
        select(ModelVersion).where(ModelVersion.status == "active").order_by(ModelVersion.id.desc()).limit(1)
    )
    if active_model is None:
        return {"status": "skipped", "reason": "No active model found.", "alerts_created": 0, "retrain_triggered": False}

    # Check distribution shift between recent 14 days vs prior 60 days
    all_sales = db.scalars(
        select(DailySale)
        .where(~DailySale.is_missing, DailySale.units_sold.is_not(None))
        .order_by(DailySale.sale_date.asc())
    ).all()

    alerts_created = 0
    drift_breach = False
    wmape_breach = False

    if len(all_sales) >= 30:
        max_dt = max(s.sale_date for s in all_sales)
        recent_cutoff = max_dt - timedelta(days=14)
        baseline_start = max_dt - timedelta(days=74)
        recent_vals = [float(s.units_sold) for s in all_sales if s.sale_date > recent_cutoff]
        base_vals = [
            float(s.units_sold)
            for s in all_sales
            if baseline_start <= s.sale_date <= recent_cutoff
        ]
        if recent_vals and len(base_vals) >= 10:
            base_mean = float(np.mean(base_vals))
            base_std = max(1e-3, float(np.std(base_vals)))
            recent_mean = float(np.mean(recent_vals))
            z_score = abs(recent_mean - base_mean) / base_std
            if z_score > policy.drift_z_threshold:
                drift_breach = True
                db.add(
                    MonitoringAlert(
                        alert_type="demand_distribution_drift",
                        severity="warning",
                        model_version_id=active_model.id,
                        metric_name="demand_z_score",
                        metric_value=round(z_score, 3),
                        threshold_value=policy.drift_z_threshold,
                        message=(
                            f"Recent 14-day demand mean ({recent_mean:.1f}) shifted by {z_score:.2f}σ "
                            f"from prior baseline ({base_mean:.1f}), exceeding threshold {policy.drift_z_threshold:.2f}σ."
                        ),
                        status="open",
                    )
                )
                alerts_created += 1

    # Check realized forecast accuracy on latest published run if actuals have arrived
    latest_run = db.scalar(
        select(ForecastRun)
        .where(ForecastRun.status == "published")
        .order_by(ForecastRun.published_at.desc(), ForecastRun.id.desc())
        .limit(1)
    )
    realized_wmape: float | None = None
    if latest_run is not None:
        fc_rows = db.scalars(
            select(ForecastResult).where(ForecastResult.forecast_run_id == latest_run.id)
        ).all()
        if fc_rows:
            sale_lookup = {
                (s.sku_id, s.warehouse_id, s.sale_date): float(s.units_sold)
                for s in all_sales
            }
            y_true, y_pred = [], []
            for r in fc_rows:
                actual = sale_lookup.get((r.sku_id, r.warehouse_id, r.forecast_date))
                if actual is not None:
                    y_true.append(actual)
                    y_pred.append(float(r.point_forecast))
            if y_true:
                realized_wmape, avail = compute_wmape(y_true, y_pred)
                if avail and realized_wmape is not None and realized_wmape > policy.wmape_threshold:
                    wmape_breach = True
                    db.add(
                        MonitoringAlert(
                            alert_type="accuracy_degradation",
                            severity="critical",
                            model_version_id=active_model.id,
                            metric_name="realized_wmape",
                            metric_value=round(realized_wmape, 4),
                            threshold_value=policy.wmape_threshold,
                            message=(
                                f"Realized WMAPE ({realized_wmape * 100:.1f}%) exceeded configured threshold "
                                f"({policy.wmape_threshold * 100:.1f}%) across {len(y_true)} realized forecast points."
                            ),
                            status="open",
                        )
                    )
                    alerts_created += 1

    # Also check latest model's 14-day backtest WMAPE if no realized overlap exists yet
    if not wmape_breach and realized_wmape is None:
        m14 = [m for m in active_model.metrics if m.horizon_days == 14]
        if m14 and m14[0].wmape is not None and m14[0].wmape > policy.wmape_threshold:
            wmape_breach = True
            db.add(
                MonitoringAlert(
                    alert_type="accuracy_threshold_breach",
                    severity="warning",
                    model_version_id=active_model.id,
                    metric_name="backtest_wmape_14d",
                    metric_value=round(m14[0].wmape, 4),
                    threshold_value=policy.wmape_threshold,
                    message=(
                        f"Active model 14-day WMAPE ({m14[0].wmape * 100:.1f}%) exceeds policy threshold "
                        f"({policy.wmape_threshold * 100:.1f}%)."
                    ),
                    status="open",
                )
            )
            alerts_created += 1

    db.commit()

    retrain_triggered = False
    retrain_job_id: int | None = None
    cooldown_blocked = False

    if (drift_breach or wmape_breach) and policy.auto_retrain_enabled:
        now = datetime.now(timezone.utc)
        in_cooldown = False
        if policy.last_triggered_at is not None:
            last_dt = policy.last_triggered_at
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            if now - last_dt < timedelta(hours=policy.cooldown_hours):
                in_cooldown = True
                cooldown_blocked = True

        if not in_cooldown:
            job, created = enqueue_job(
                db=db,
                job_type="train_models",
                payload={"model_names": ["sarima", "xgboost", "lstm", "tft"], "reason": "auto_drift_retrain"},
                created_by_id=triggered_by_id,
                dedup_key="train_models:auto_retrain",
            )
            policy.last_triggered_at = now
            db.commit()
            retrain_triggered = created
            retrain_job_id = job.id

    return {
        "status": "evaluated",
        "alerts_created": alerts_created,
        "drift_breach": drift_breach,
        "wmape_breach": wmape_breach,
        "realized_wmape": round(realized_wmape, 4) if realized_wmape is not None else None,
        "retrain_triggered": retrain_triggered,
        "retrain_job_id": retrain_job_id,
        "cooldown_blocked": cooldown_blocked,
    }
