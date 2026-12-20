from __future__ import annotations

import logging
from datetime import datetime, timezone
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Job

logger = logging.getLogger(__name__)


def enqueue_job(
    db: Session,
    job_type: str,
    payload: dict,
    created_by_id: int | None = None,
    dedup_key: str | None = None,
    idempotency_key: str | None = None,
) -> tuple[Job, bool]:
    """Enqueue a job atomically, deduplicating active jobs or matching idempotency_key.

    Returns (job, created_new).
    """
    if idempotency_key:
        existing_idem = db.scalar(
            select(Job).where(Job.idempotency_key == idempotency_key)
        )
        if existing_idem is not None:
            return existing_idem, False

    if dedup_key:
        existing_active = db.scalar(
            select(Job).where(
                Job.dedup_key == dedup_key,
                Job.status.in_(["queued", "running"]),
            )
        )
        if existing_active is not None:
            return existing_active, False

    job = Job(
        job_type=job_type,
        status="queued",
        dedup_key=dedup_key,
        idempotency_key=idempotency_key,
        payload_json=payload,
        created_by_id=created_by_id,
    )
    db.add(job)
    try:
        db.commit()
        db.refresh(job)
        return job, True
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
            if existing is not None:
                return existing, False
        if dedup_key:
            existing = db.scalar(
                select(Job).where(
                    Job.dedup_key == dedup_key,
                    Job.status.in_(["queued", "running"]),
                )
            )
            if existing is not None:
                return existing, False
        raise


def claim_next_queued_job(db: Session) -> Job | None:
    """Atomically claim the oldest queued job using FOR UPDATE SKIP LOCKED."""
    stmt = (
        select(Job)
        .where(Job.status == "queued")
        .order_by(Job.created_at.asc(), Job.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = db.scalar(stmt)
    if job is None:
        return None
    job.status = "running"
    job.started_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    return job


def mark_job_completed(db: Session, job_id: int, result_json: dict) -> Job | None:
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        return None
    job.status = "completed"
    job.result_json = result_json
    job.error_message = None
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    return job


def mark_job_failed(db: Session, job_id: int, error_message: str) -> Job | None:
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        return None
    job.status = "failed"
    job.error_message = error_message[:4000]
    job.retry_count = (job.retry_count or 0) + 1
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    return job
