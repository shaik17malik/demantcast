from __future__ import annotations

import csv
import io
from datetime import timedelta
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import DailySale, ForecastResult, ForecastRun, Job, ModelVersion, Sku, User, Warehouse
from app.schemas import (
    DriverItem,
    ForecastExplorerResponse,
    ForecastTableRow,
    JobOut,
    SkuOption,
    TriggerForecastRequest,
    WarehouseOption,
)
from app.security import get_current_user, require_admin

router = APIRouter(prefix="/api/forecasts", tags=["forecasts"])


def _build_explorer_data(
    db: Session,
    sku_id: int,
    warehouse_id: int,
    horizon_days: int,
) -> ForecastExplorerResponse:
    sku = db.scalar(select(Sku).where(Sku.id == sku_id))
    wh = db.scalar(select(Warehouse).where(Warehouse.id == warehouse_id))
    if sku is None or wh is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SKU or Warehouse not found.")

    latest_run = db.scalar(
        select(ForecastRun)
        .where(ForecastRun.status == "published", ForecastRun.horizon_days >= horizon_days)
        .order_by(ForecastRun.published_at.desc(), ForecastRun.id.desc())
        .limit(1)
    )
    if latest_run is None:
        latest_run = db.scalar(
            select(ForecastRun)
            .where(ForecastRun.status == "published")
            .order_by(ForecastRun.published_at.desc(), ForecastRun.id.desc())
            .limit(1)
        )

    mv = (
        db.scalar(select(ModelVersion).where(ModelVersion.id == latest_run.model_version_id))
        if latest_run
        else None
    )

    cutoff = latest_run.cutoff_date if latest_run else None
    hist_start = (cutoff - timedelta(days=34)) if cutoff else None

    sales_q = select(DailySale).where(
        DailySale.sku_id == sku_id, DailySale.warehouse_id == warehouse_id
    )
    if hist_start:
        sales_q = sales_q.where(DailySale.sale_date >= hist_start)
    if cutoff:
        sales_q = sales_q.where(DailySale.sale_date <= cutoff)
    sales_q = sales_q.order_by(DailySale.sale_date.asc())
    hist_sales = db.scalars(sales_q).all()

    rows: list[ForecastTableRow] = []
    for s in hist_sales:
        rows.append(
            ForecastTableRow(
                date=s.sale_date,
                actual_units=None if s.is_missing else s.units_sold,
                point_forecast=None,
                p10=None,
                p50=None,
                p90=None,
                is_forecast=False,
                is_missing_actual=s.is_missing,
                is_stockout_constrained=s.is_stockout_constrained,
                promo_flag=s.promo_flag,
                holiday_flag=s.holiday_flag,
            )
        )

    drivers: list[DriverItem] = []
    total_fc = 0.0
    has_uncertainty = False
    forecast_start = None

    if latest_run is not None:
        fc_rows = db.scalars(
            select(ForecastResult)
            .where(
                ForecastResult.forecast_run_id == latest_run.id,
                ForecastResult.sku_id == sku_id,
                ForecastResult.warehouse_id == warehouse_id,
                ForecastResult.horizon_step <= horizon_days,
            )
            .order_by(ForecastResult.forecast_date.asc())
        ).all()

        # Fetch known schedule flags for future dates
        future_cal = {
            s.sale_date: (s.promo_flag, s.holiday_flag)
            for s in db.scalars(
                select(DailySale).where(
                    DailySale.sku_id == sku_id,
                    DailySale.warehouse_id == warehouse_id,
                    DailySale.sale_date > latest_run.cutoff_date,
                )
            ).all()
        }

        for r in fc_rows:
            if forecast_start is None:
                forecast_start = r.forecast_date
            if r.has_uncertainty and r.p10 is not None and r.p90 is not None:
                has_uncertainty = True
            if not drivers and r.drivers_json:
                drivers = [DriverItem(**d) for d in r.drivers_json]
            total_fc += float(r.point_forecast)
            promo_f, hol_f = future_cal.get(r.forecast_date, (False, False))
            rows.append(
                ForecastTableRow(
                    date=r.forecast_date,
                    actual_units=None,
                    point_forecast=r.point_forecast,
                    p10=r.p10,
                    p50=r.p50,
                    p90=r.p90,
                    is_forecast=True,
                    promo_flag=promo_f,
                    holiday_flag=hol_f,
                )
            )

    if not drivers and mv and mv.global_drivers_json:
        drivers = [DriverItem(**d) for d in mv.global_drivers_json[:5]]

    uncertainty_label = (
        "Probabilistic P10–P90 band with P50 median forecast"
        if has_uncertainty
        else "Point forecast only (uncertainty intervals unavailable for this model)"
    )

    return ForecastExplorerResponse(
        sku=SkuOption(
            id=sku.id,
            sku_code=sku.sku_code,
            name=sku.name,
            category=sku.category,
            unit_of_measure=sku.unit_of_measure,
            unit_cost=sku.unit_cost,
            selling_price=sku.selling_price,
        ),
        warehouse=WarehouseOption(
            id=wh.id,
            code=wh.code,
            name=wh.name,
            region=wh.region,
            default_lead_time_days=wh.default_lead_time_days,
        ),
        horizon_days=horizon_days,
        forecast_run_id=latest_run.id if latest_run else None,
        model_version=mv.version_tag if mv else None,
        model_name=mv.model_name if mv else None,
        explainability_method=mv.explainability_method if mv else "none",
        has_uncertainty=has_uncertainty,
        uncertainty_label=uncertainty_label,
        data_cutoff_date=cutoff,
        forecast_start_date=forecast_start,
        unit_of_measure=sku.unit_of_measure,
        total_forecast_demand=round(total_fc, 2),
        drivers=drivers,
        rows=rows,
    )


@router.get("/explorer", response_model=ForecastExplorerResponse)
def get_forecast_explorer(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    sku_id: int = Query(...),
    warehouse_id: int = Query(...),
    horizon_days: int = Query(default=14, ge=7, le=28),
) -> ForecastExplorerResponse:
    return _build_explorer_data(db, sku_id, warehouse_id, horizon_days)


@router.get("/export.csv")
def export_forecast_csv(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    sku_id: int = Query(...),
    warehouse_id: int = Query(...),
    horizon_days: int = Query(default=14, ge=7, le=28),
) -> StreamingResponse:
    data = _build_explorer_data(db, sku_id, warehouse_id, horizon_days)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "sku_code",
            "sku_name",
            "warehouse_code",
            "model_version",
            "data_cutoff_date",
            "horizon_days",
            "date",
            "record_type",
            "unit_of_measure",
            "actual_units",
            "point_forecast",
            "p10",
            "p50",
            "p90",
            "promo_flag",
            "holiday_flag",
            "is_stockout_constrained",
        ]
    )
    for row in data.rows:
        writer.writerow(
            [
                data.sku.sku_code,
                data.sku.name,
                data.warehouse.code,
                data.model_version or "none",
                data.data_cutoff_date.isoformat() if data.data_cutoff_date else "",
                data.horizon_days,
                row.date.isoformat(),
                "forecast" if row.is_forecast else "actual",
                data.unit_of_measure,
                "" if row.actual_units is None else row.actual_units,
                "" if row.point_forecast is None else row.point_forecast,
                "" if row.p10 is None else row.p10,
                "" if row.p50 is None else row.p50,
                "" if row.p90 is None else row.p90,
                row.promo_flag,
                row.holiday_flag,
                row.is_stockout_constrained,
            ]
        )
    filename = f"demandcast_{data.sku.sku_code}_{data.warehouse.code}_{data.horizon_days}d.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/runs", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_forecast_run(
    payload: TriggerForecastRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    if payload.idempotency_key:
        existing_idem = db.scalar(
            select(Job).where(Job.idempotency_key == payload.idempotency_key)
        )
        if existing_idem is not None:
            return JobOut.model_validate(existing_idem, from_attributes=True)

    dedup_key = f"forecast:{payload.horizon_days}:{payload.model_version_id or 'active'}"
    active_job = db.scalar(
        select(Job).where(Job.dedup_key == dedup_key, Job.status.in_(["queued", "running"]))
    )
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"A forecast job (#{active_job.id}) for this configuration is already {active_job.status}.",
                "code": "DUPLICATE_ACTIVE_JOB",
                "active_job_id": active_job.id,
            },
        )

    job = Job(
        job_type="forecast",
        status="queued",
        dedup_key=dedup_key,
        idempotency_key=payload.idempotency_key,
        payload_json={
            "horizon_days": payload.horizon_days,
            "model_version_id": payload.model_version_id,
        },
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
                "message": "An identical forecast job is already queued or running.",
                "code": "DUPLICATE_ACTIVE_JOB",
            },
        ) from exc
    db.refresh(job)
    return JobOut.model_validate(job, from_attributes=True)
