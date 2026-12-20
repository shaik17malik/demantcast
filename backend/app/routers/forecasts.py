from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    DailySale,
    ForecastResult,
    ForecastRun,
    Job,
    ModelVersion,
    Sku,
    User,
    Warehouse,
)
from app.schemas import (
    DriverItem,
    FilterOptionsResponse,
    ForecastExplorerResponse,
    ForecastTableRow,
    JobOut,
    KpiMetric,
    OverviewChartPoint,
    OverviewResponse,
    RiskSummaryItem,
    SkuOption,
    TriggerForecastRequest,
    WarehouseOption,
)
from app.security import get_current_user, require_analyst
from app.services.inventory import compute_inventory_risks
from app.services.jobs import enqueue_job

router = APIRouter(prefix="/api", tags=["forecasts"])


def _to_sku_option(s: Sku) -> SkuOption:
    return SkuOption(
        id=s.id,
        sku_code=s.sku_code,
        name=s.name,
        category=s.category,
        unit_of_measure=s.unit_of_measure,
        unit_cost=s.unit_cost,
        selling_price=s.selling_price,
    )


def _to_wh_option(w: Warehouse) -> WarehouseOption:
    return WarehouseOption(
        id=w.id,
        code=w.code,
        name=w.name,
        region=w.region,
        default_lead_time_days=w.default_lead_time_days,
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


@router.get("/filters", response_model=FilterOptionsResponse)
def get_filter_options(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FilterOptionsResponse:
    skus = [_to_sku_option(s) for s in db.scalars(select(Sku).order_by(Sku.sku_code)).all()]
    warehouses = [
        _to_wh_option(w) for w in db.scalars(select(Warehouse).order_by(Warehouse.code)).all()
    ]
    min_date, max_date = db.execute(
        select(func.min(DailySale.sale_date), func.max(DailySale.sale_date))
    ).one()
    latest_run = db.scalar(
        select(ForecastRun)
        .where(ForecastRun.status == "published")
        .order_by(ForecastRun.published_at.desc(), ForecastRun.id.desc())
        .limit(1)
    )
    return FilterOptionsResponse(
        skus=skus,
        warehouses=warehouses,
        min_date=min_date,
        max_date=max_date,
        latest_cutoff_date=latest_run.cutoff_date if latest_run else max_date,
        horizons=[7, 14, 28],
    )


@router.get("/overview", response_model=OverviewResponse)
def get_overview(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    horizon_days: int = Query(14, ge=1, le=28),
    sku_id: int | None = Query(None),
    warehouse_id: int | None = Query(None),
) -> OverviewResponse:
    active_model = db.scalar(
        select(ModelVersion)
        .where(ModelVersion.status == "active")
        .order_by(ModelVersion.id.desc())
        .limit(1)
    )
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

    max_sale_date = db.scalar(select(func.max(DailySale.sale_date)))
    cutoff_date = latest_run.cutoff_date if latest_run else max_sale_date

    # Historical 35 days aggregated
    chart_map: dict[date, OverviewChartPoint] = {}
    if cutoff_date is not None:
        hist_start = cutoff_date - timedelta(days=34)
        hist_stmt = select(DailySale).where(
            DailySale.sale_date >= hist_start,
            DailySale.sale_date <= cutoff_date,
        )
        if sku_id is not None:
            hist_stmt = hist_stmt.where(DailySale.sku_id == sku_id)
        if warehouse_id is not None:
            hist_stmt = hist_stmt.where(DailySale.warehouse_id == warehouse_id)

        hist_rows = db.scalars(hist_stmt).all()
        by_date_hist: dict[date, list[DailySale]] = {}
        for r in hist_rows:
            by_date_hist.setdefault(r.sale_date, []).append(r)
        for d in sorted(by_date_hist.keys()):
            day_rows = by_date_hist[d]
            total_u = sum(float(x.units_sold) for x in day_rows if x.units_sold is not None and not x.is_missing)
            any_missing = all(x.is_missing or x.units_sold is None for x in day_rows)
            any_so = any(x.is_stockout_constrained for x in day_rows)
            chart_map[d] = OverviewChartPoint(
                date=d,
                actual_units=None if any_missing else round(total_u, 2),
                is_forecast=False,
                is_missing_actual=any_missing,
                is_stockout_constrained=any_so,
            )

    has_uncertainty = False
    total_forecast_units = 0.0
    forecast_start_date: date | None = None

    if latest_run is not None:
        fc_stmt = select(ForecastResult).where(
            ForecastResult.forecast_run_id == latest_run.id,
            ForecastResult.horizon_step <= horizon_days,
        )
        if sku_id is not None:
            fc_stmt = fc_stmt.where(ForecastResult.sku_id == sku_id)
        if warehouse_id is not None:
            fc_stmt = fc_stmt.where(ForecastResult.warehouse_id == warehouse_id)
        fc_rows = db.scalars(fc_stmt.order_by(ForecastResult.forecast_date.asc())).all()

        by_date_fc: dict[date, list[ForecastResult]] = {}
        for r in fc_rows:
            by_date_fc.setdefault(r.forecast_date, []).append(r)

        for d in sorted(by_date_fc.keys()):
            if forecast_start_date is None:
                forecast_start_date = d
            day_fc = by_date_fc[d]
            pt = round(sum(float(x.point_forecast) for x in day_fc), 2)
            total_forecast_units += pt
            unc = all(x.has_uncertainty and x.p10 is not None and x.p90 is not None for x in day_fc)
            if unc:
                has_uncertainty = True
            p10 = round(sum(float(x.p10) for x in day_fc), 2) if unc else None
            p50 = round(sum(float(x.p50 if x.p50 is not None else x.point_forecast) for x in day_fc), 2) if unc else None
            p90 = round(sum(float(x.p90) for x in day_fc), 2) if unc else None
            chart_map[d] = OverviewChartPoint(
                date=d,
                forecast_units=pt,
                p10=p10,
                p50=p50,
                p90=p90,
                is_forecast=True,
            )

    risk_items, _ = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    risk_summaries = [RiskSummaryItem(**item["summary"]) for item in risk_items]

    shortage_cnt = sum(1 for r in risk_summaries if r.risk_status == "shortage")
    watch_cnt = sum(1 for r in risk_summaries if r.risk_status == "watch")
    excess_cnt = sum(1 for r in risk_summaries if r.risk_status == "excess")

    # Active model 14d WMAPE
    active_wmape_str = "N/A"
    active_sub = "Train and activate a model"
    if active_model is not None:
        m_match = [m for m in active_model.metrics if m.horizon_days == horizon_days] or [
            m for m in active_model.metrics if m.horizon_days == 14
        ]
        if m_match and m_match[0].wmape is not None:
            active_wmape_str = f"{m_match[0].wmape * 100:.1f}%"
            if m_match[0].relative_wmape_change_pct is not None:
                active_sub = f"{m_match[0].relative_wmape_change_pct:+.1f}% vs SARIMA baseline"
            else:
                active_sub = f"{active_model.model_name.upper()} ({active_model.version_tag})"

    uom = "units"
    if sku_id is not None:
        sku_obj = db.scalar(select(Sku).where(Sku.id == sku_id))
        if sku_obj:
            uom = sku_obj.unit_of_measure

    as_of_str = cutoff_date.isoformat() if cutoff_date else "N/A"
    kpis = [
        KpiMetric(
            label=f"{horizon_days}-Day Forecast Demand",
            value=f"{total_forecast_units:,.0f}",
            unit=uom,
            as_of=f"Cutoff {as_of_str}",
            subtext=f"{len(risk_summaries)} SKU-warehouse pairs in scope",
        ),
        KpiMetric(
            label="Stockout Risk Pairs",
            value=str(shortage_cnt),
            unit="pairs",
            as_of=f"{horizon_days}d horizon",
            subtext=f"{watch_cnt} watch · {excess_cnt} excess",
        ),
        KpiMetric(
            label="Active Model WMAPE",
            value=active_wmape_str,
            unit=None,
            as_of=active_model.model_name.upper() if active_model else "No active model",
            subtext=active_sub,
        ),
        KpiMetric(
            label="Recommended Reorder Units",
            value=f"{sum(r.suggested_reorder_qty or 0.0 for r in risk_summaries):,.0f}",
            unit=uom,
            as_of=f"Lead-time + {horizon_days}d cover",
            subtext=f"Across {sum(1 for r in risk_summaries if (r.suggested_reorder_qty or 0) > 0)} replenishment orders",
        ),
    ]

    chart_series = [chart_map[d] for d in sorted(chart_map.keys())]
    return OverviewResponse(
        kpis=kpis,
        chart_series=chart_series,
        forecast_start_date=forecast_start_date,
        active_model_version=active_model.version_tag if active_model else None,
        active_model_name=active_model.model_name if active_model else None,
        has_uncertainty=has_uncertainty,
        unit_of_measure=uom,
        risks=risk_summaries[:10],
        last_forecast_run_at=latest_run.published_at if latest_run else None,
        data_cutoff_date=cutoff_date,
    )


@router.get("/forecasts/explorer", response_model=ForecastExplorerResponse)
def get_forecast_explorer(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    sku_id: int = Query(...),
    warehouse_id: int = Query(...),
    horizon_days: int = Query(14),
) -> ForecastExplorerResponse:
    if horizon_days not in (7, 14, 28):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="horizon_days must be 7, 14, or 28.",
        )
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

    max_sale_date = db.scalar(
        select(func.max(DailySale.sale_date)).where(
            DailySale.sku_id == sku_id, DailySale.warehouse_id == warehouse_id
        )
    )
    cutoff_date = latest_run.cutoff_date if latest_run else max_sale_date

    rows: list[ForecastTableRow] = []
    if cutoff_date is not None:
        hist_start = cutoff_date - timedelta(days=34)
        hist_sales = db.scalars(
            select(DailySale)
            .where(
                DailySale.sku_id == sku_id,
                DailySale.warehouse_id == warehouse_id,
                DailySale.sale_date >= hist_start,
                DailySale.sale_date <= cutoff_date,
            )
            .order_by(DailySale.sale_date.asc())
        ).all()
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
    has_uncertainty = False
    total_demand = 0.0
    forecast_start: date | None = None
    mv: ModelVersion | None = latest_run.model_version if latest_run else None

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
        for r in fc_rows:
            if forecast_start is None:
                forecast_start = r.forecast_date
            total_demand += float(r.point_forecast)
            if r.has_uncertainty:
                has_uncertainty = True
            if not drivers and r.drivers_json:
                drivers = [DriverItem(**d) for d in r.drivers_json]
            rows.append(
                ForecastTableRow(
                    date=r.forecast_date,
                    actual_units=None,
                    point_forecast=r.point_forecast,
                    p10=r.p10,
                    p50=r.p50,
                    p90=r.p90,
                    is_forecast=True,
                )
            )

    if not drivers and mv is not None and mv.global_drivers_json:
        drivers = [DriverItem(**d) for d in mv.global_drivers_json]

    uncertainty_label = (
        "P10–P90 quantile prediction band"
        if has_uncertainty
        else "Point forecast only (no quantile uncertainty produced by selected model)"
    )

    return ForecastExplorerResponse(
        sku=_to_sku_option(sku),
        warehouse=_to_wh_option(wh),
        horizon_days=horizon_days,
        forecast_run_id=latest_run.id if latest_run else None,
        model_version=mv.version_tag if mv else None,
        model_name=mv.model_name if mv else None,
        explainability_method=mv.explainability_method if mv else None,
        has_uncertainty=has_uncertainty,
        uncertainty_label=uncertainty_label,
        data_cutoff_date=cutoff_date,
        forecast_start_date=forecast_start,
        unit_of_measure=sku.unit_of_measure,
        total_forecast_demand=round(total_demand, 2),
        drivers=drivers,
        rows=rows,
    )


@router.post("/forecasts/trigger", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def trigger_forecast(
    payload: TriggerForecastRequest,
    current_user: Annotated[User, Depends(require_analyst)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    dedup_key = f"run_forecast:{payload.horizon_days}:{payload.model_version_id or 'active'}"
    job, _ = enqueue_job(
        db=db,
        job_type="run_forecast",
        payload={
            "horizon_days": payload.horizon_days,
            "model_version_id": payload.model_version_id,
        },
        created_by_id=current_user.id,
        dedup_key=dedup_key,
        idempotency_key=payload.idempotency_key,
    )
    return _to_job_out(job)


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(20, ge=1, le=100),
) -> list[JobOut]:
    jobs = db.scalars(select(Job).order_by(Job.id.desc()).limit(limit)).all()
    return [_to_job_out(j) for j in jobs]


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job_status(
    job_id: int,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return _to_job_out(job)
