from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.ml.pipeline import activate_model_version
from app.models import Job, ModelVersion, MonitoringAlert, User
from app.schemas import (
    JobOut,
    ModelMetricOut,
    ModelPerformanceResponse,
    ModelVersionOut,
    MonitoringAlertOut,
    RetrainingPolicyOut,
    TrainModelsRequest,
)
from app.security import get_current_user, require_admin
from app.services.jobs import enqueue_job
from app.services.monitoring import evaluate_drift_and_trigger, get_or_create_policy

router = APIRouter(prefix="/api", tags=["models-monitoring"])


class PolicyUpdateRequest(BaseModel):
    wmape_threshold: float = Field(ge=0.01, le=2.0)
    drift_z_threshold: float = Field(gt=0.5, le=10.0)
    cooldown_hours: int = Field(ge=1, le=720)
    auto_retrain_enabled: bool


def _to_model_out(m: ModelVersion) -> ModelVersionOut:
    return ModelVersionOut(
        id=m.id,
        model_name=m.model_name,
        version_tag=m.version_tag,
        status=m.status,
        is_baseline=m.is_baseline,
        cutoff_date=m.cutoff_date,
        horizons_json=m.horizons_json or [7, 14, 28],
        explainability_method=m.explainability_method,
        global_drivers_json=m.global_drivers_json or [],
        notes=m.notes,
        created_at=m.created_at,
        validated_at=m.validated_at,
        activated_at=m.activated_at,
        metrics=[
            ModelMetricOut(
                horizon_days=met.horizon_days,
                eval_start_date=met.eval_start_date,
                eval_end_date=met.eval_end_date,
                n_series=met.n_series,
                n_points=met.n_points,
                mae=met.mae,
                rmse=met.rmse,
                wmape=met.wmape,
                wmape_available=met.wmape_available,
                baseline_wmape=met.baseline_wmape,
                relative_wmape_change_pct=met.relative_wmape_change_pct,
                meets_target_band=met.meets_target_band,
            )
            for met in sorted(m.metrics, key=lambda x: x.horizon_days)
        ],
    )


def _to_job_out(j: Job) -> JobOut:
    return JobOut(
        id=j.id,
        job_type=j.job_type,
        status=j.status,
        dedup_key=j.dedup_key,
        payload_json=j.payload_json or {},
        result_json=j.result_json,
        error_message=j.error_message,
        retry_count=j.retry_count,
        created_at=j.created_at,
        started_at=j.started_at,
        completed_at=j.completed_at,
    )


@router.get("/models/performance", response_model=ModelPerformanceResponse)
def get_model_performance(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ModelPerformanceResponse:
    models = db.scalars(
        select(ModelVersion)
        .options(joinedload(ModelVersion.metrics))
        .order_by(ModelVersion.id.desc())
        .limit(40)
    ).unique().all()
    alerts = db.scalars(
        select(MonitoringAlert).order_by(MonitoringAlert.id.desc()).limit(30)
    ).all()
    jobs = db.scalars(select(Job).order_by(Job.id.desc()).limit(20)).all()
    policy = get_or_create_policy(db)

    return ModelPerformanceResponse(
        models=[_to_model_out(m) for m in models],
        alerts=[
            MonitoringAlertOut(
                id=a.id,
                alert_type=a.alert_type,
                severity=a.severity,
                model_version_id=a.model_version_id,
                metric_name=a.metric_name,
                metric_value=a.metric_value,
                threshold_value=a.threshold_value,
                message=a.message,
                status=a.status,
                created_at=a.created_at,
            )
            for a in alerts
        ],
        jobs=[_to_job_out(j) for j in jobs],
        policy=RetrainingPolicyOut(
            wmape_threshold=policy.wmape_threshold,
            drift_z_threshold=policy.drift_z_threshold,
            cooldown_hours=policy.cooldown_hours,
            last_triggered_at=policy.last_triggered_at,
            auto_retrain_enabled=policy.auto_retrain_enabled,
        ),
    )


@router.post("/models/train", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_model_training(
    payload: TrainModelsRequest,
    admin_user: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    dedup_key = f"train_models:{','.join(sorted(payload.model_names))}"
    job, _ = enqueue_job(
        db=db,
        job_type="train_models",
        payload={"model_names": payload.model_names, "activate_best_if_none": True},
        created_by_id=admin_user.id,
        dedup_key=dedup_key,
        idempotency_key=payload.idempotency_key,
    )
    return _to_job_out(job)


@router.post("/models/{model_id}/activate", response_model=ModelVersionOut)
def activate_model(
    model_id: int,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> ModelVersionOut:
    try:
        mv = activate_model_version(db, model_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _to_model_out(mv)


@router.post("/monitoring/evaluate")
def evaluate_monitoring(
    admin_user: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    return evaluate_drift_and_trigger(db, triggered_by_id=admin_user.id)


@router.patch("/monitoring/policy", response_model=RetrainingPolicyOut)
def update_monitoring_policy(
    payload: PolicyUpdateRequest,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> RetrainingPolicyOut:
    policy = get_or_create_policy(db)
    policy.wmape_threshold = payload.wmape_threshold
    policy.drift_z_threshold = payload.drift_z_threshold
    policy.cooldown_hours = payload.cooldown_hours
    policy.auto_retrain_enabled = payload.auto_retrain_enabled
    db.commit()
    db.refresh(policy)
    return RetrainingPolicyOut(
        wmape_threshold=policy.wmape_threshold,
        drift_z_threshold=policy.drift_z_threshold,
        cooldown_hours=policy.cooldown_hours,
        last_triggered_at=policy.last_triggered_at,
        auto_retrain_enabled=policy.auto_retrain_enabled,
    )


@router.post("/monitoring/alerts/{alert_id}/resolve")
def resolve_alert(
    alert_id: int,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    alert = db.scalar(select(MonitoringAlert).where(MonitoringAlert.id == alert_id))
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    alert.status = "resolved"
    db.commit()
    return {"id": alert.id, "status": alert.status}
