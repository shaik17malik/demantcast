from __future__ import annotations

import logging
import signal
import sys
import threading
import time

from app.config import get_settings
from app.db import get_session_factory
from app.ml.pipeline import run_forecast_job, train_and_evaluate_models
from app.models import Job
from app.services.jobs import claim_next_queued_job, mark_job_completed, mark_job_failed
from app.services.monitoring import evaluate_drift_and_trigger

logger = logging.getLogger(__name__)


def process_single_job(job: Job) -> None:
    session_factory = get_session_factory()
    db = session_factory()
    try:
        payload = job.payload_json or {}
        if job.job_type == "run_forecast":
            horizon_days = int(payload.get("horizon_days", 14))
            model_version_id = payload.get("model_version_id")
            run = run_forecast_job(
                db=db,
                horizon_days=horizon_days,
                model_version_id=model_version_id,
                created_by_id=job.created_by_id,
                job_id=job.id,
            )
            mark_job_completed(
                db,
                job.id,
                {
                    "forecast_run_id": run.id,
                    "horizon_days": run.horizon_days,
                    "cutoff_date": run.cutoff_date.isoformat(),
                    "summary": run.summary_json,
                },
            )
        elif job.job_type == "train_models":
            model_names = payload.get(
                "model_names", ["seasonal_naive", "sarima", "xgboost", "lstm", "tft"]
            )
            activate_best = bool(payload.get("activate_best_if_none", True))
            models = train_and_evaluate_models(
                db=db,
                model_names=model_names,
                activate_best_if_none=activate_best,
            )
            mark_job_completed(
                db,
                job.id,
                {
                    "trained_models": [
                        {
                            "id": m.id,
                            "model_name": m.model_name,
                            "version_tag": m.version_tag,
                            "status": m.status,
                        }
                        for m in models
                    ]
                },
            )
        elif job.job_type == "evaluate_drift":
            res = evaluate_drift_and_trigger(db, triggered_by_id=job.created_by_id)
            mark_job_completed(db, job.id, res)
        else:
            mark_job_failed(db, job.id, f"Unknown job_type '{job.job_type}'")
    except Exception as exc:
        logger.exception("Job %s (%s) failed", job.id, job.job_type)
        db.rollback()
        mark_job_failed(db, job.id, str(exc))
    finally:
        db.close()


def run_worker_once() -> bool:
    session_factory = get_session_factory()
    db = session_factory()
    try:
        job = claim_next_queued_job(db)
    finally:
        db.close()

    if job is None:
        return False

    logger.info("Processing job id=%s type=%s", job.id, job.job_type)
    process_single_job(job)
    return True


class EmbeddedWorkerThread:
    def __init__(self, poll_interval: float = 1.0):
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="demandcast-worker", daemon=True)
        self._thread.start()
        logger.info("Embedded background worker started.")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
            logger.info("Embedded background worker stopped.")

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                did_work = run_worker_once()
                if not did_work:
                    self._stop_event.wait(self.poll_interval)
            except Exception:
                logger.exception("Embedded worker loop error")
                self._stop_event.wait(self.poll_interval)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    settings = get_settings()
    stop_flag = False

    def _handle_sig(_signum, _frame):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    logger.info("DemandCast standalone worker listening for jobs...")
    while not stop_flag:
        try:
            did_work = run_worker_once()
            if not did_work:
                time.sleep(settings.worker_poll_interval_seconds)
        except Exception:
            logger.exception("Worker error")
            time.sleep(settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    main()
    sys.exit(0)
