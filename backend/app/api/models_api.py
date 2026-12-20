from __future__ import annotations

from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.ml.pipeline import activate_model_version
from app.models import Job, ModelVersion, MonitoringAlert, RetrainingPolicy, User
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
from app.services.monitoring import evaluate_monitoring_and_drift

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("/performance", response_model=ModelPerformanceResponse)
def get_model_performance(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ModelPerformanceResponse:
    models = db.scalars(
        select(ModelVersion)
        .options(selectinload(ModelVersion.metrics))
        .order_by(ModelVersion.created_at.desc(), ModelVersion.id.desc())
    ).all()

    alerts = db.scalars(
        select(MonitoringAlert).order_by(MonitoringAlert.created_at.desc(), MonitoringAlert.id.desc()).limit(20)
    ).all()
    jobs = db.scalars(
        select(Job).order_by(Job.created_at.desc(), Job.id.desc()).limit(25)
    ).all()
    policy = db.scalar(select(RetrainingPolicy).limit(1))

    return ModelPerformanceResponse(
        models=[
            ModelVersionOut(
                id=m.id,
                model_name=m.model_name,
                version_tag=m.version_tag,
                status=m.status,
                is_baseline=m.is_baseline,
                cutoff_date=m.cutoff_date,
                horizons_json=m.horizons_json,
                explainability_method=m.explainability_method,
                global_drivers_json=m.global_drivers_json,
                notes=m.notes,
                created_at=m.created_at,
                validated_at=m.validated_at,
                activated_at=m.activated_at,
                metrics=[
                    ModelMetricOut.model_validate(mt, from_attributes=True)
                    for mt in sorted(m.metrics, key=lambda x: x.horizon_days)
                ],
            )
            for m in models
        ],
        alerts=[MonitoringAlertOut.model_validate(a, from_attributes=True) for a in alerts],
        jobs=[JobOut.model_validate(j, from_attributes=True) for j in jobs],
        policy=RetrainingPolicyOut.model_validate(policy, from_attributes=True) if policy else None,
    )


@router.post("/train", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_training(
    payload: TrainModelsRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    if payload.idempotency_key:
        existing_idem = db.scalar(
            select(Job).where(Job.idempotency_key == payload.idempotency_key)
        )
        if existing_idem is not None:
            return JobOut.model_validate(existing_idem, from_attributes=True)

    dedup_key = "train:models"
    active_job = db.scalar(
        select(Job).where(Job.dedup_key == dedup_key, Job.status.in_(["queued", "running"]))
    )
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"A training job (#{active_job.id}) is already {active_job.status}.",
                "code": "DUPLICATE_ACTIVE_JOB",
                "active_job_id": active_job.id,
            },
        )

    job = Job(
        job_type="train",
        status="queued",
        dedup_key=dedup_key,
        idempotency_key=payload.idempotency_key,
        payload_json={"model_names": payload.model_names},
        created_by_id=admin.id,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "A training job is already queued or running.",
                "code": "DUPLICATE_ACTIVE_JOB",
            },
        ) from exc
    db.refresh(job)
    return JobOut.model_validate(job, from_attributes=True)


@router.post("/{model_version_id}/activate", response_model=ModelVersionOut)
def activate_model(
    model_version_id: int,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> ModelVersionOut:
    try:
        mv = activate_model_version(db, model_version_id)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": str(exc), "code": "MODEL_ACTIVATION_FAILED"},
        ) from exc

    mv_loaded = db.scalar(
        select(ModelVersion)
        .options(selectinload(ModelVersion.metrics))
        .where(ModelVersion.id == mv.id)
    )
    assert mv_loaded is not None
    return ModelVersionOut(
        id=mv_loaded.id,
        model_name=mv_loaded.model_name,
        version_tag=mv_loaded.version_tag,
        status=mv_loaded.status,
        is_baseline=mv_loaded.is_baseline,
        cutoff_date=mv_loaded.cutoff_date,
        horizons_json=mv_loaded.horizons_json,
        explainability_method=mv_loaded.explainability_method,
        global_drivers_json=mv_loaded.global_drivers_json,
        notes=mv_loaded.notes,
        created_at=mv_loaded.created_at,
        validated_at=mv_loaded.validated_at,
        activated_at=mv_loaded.activated_at,
        metrics=[
            ModelMetricOut.model_validate(mt, from_attributes=True)
            for mt in sorted(mv_loaded.metrics, key=lambda x: x.horizon_days)
        ],
    )


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job_status(
    job_id: int,
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return JobOut.model_validate(job, from_attributes=True)


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_job(
    job_id: int,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": f"Only failed jobs can be retried (current status: {job.status}).", "code": "JOB_NOT_RETRYABLE"},
        )
    job.status = "queued"
    job.error_message = None
    job.retry_count += 1
    job.started_at = None
    job.completed_at = None
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "An identical job is already active.", "code": "DUPLICATE_ACTIVE_JOB"},
        ) from exc
    db.refresh(job)
    return JobOut.model_validate(job, from_attributes=True)


@router.post("/evaluate")
def run_monitoring_evaluation(
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    trigger_retrain: bool = False,
) -> dict:
    return evaluate_monitoring_and_drift(db, trigger_retrain=trigger_retrain)
