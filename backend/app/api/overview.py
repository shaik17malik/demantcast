from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    DailySale,
    ForecastResult,
    ForecastRun,
    ModelMetric,
    ModelVersion,
    Sku,
    User,
    Warehouse,
)
from app.schemas import KpiMetric, OverviewChartPoint, OverviewResponse, RiskSummaryItem
from app.security import get_current_user
from app.services.inventory import compute_inventory_risks

router = APIRouter(prefix="/api/overview", tags=["overview"])


@router.get("", response_model=OverviewResponse)
def get_overview(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    sku_id: int | None = Query(default=None),
    warehouse_id: int | None = Query(default=None),
    horizon_days: int = Query(default=14, ge=7, le=28),
    date_from: date | None = Query(default=None),
) -> OverviewResponse:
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

    active_mv = db.scalar(
        select(ModelVersion)
        .where(ModelVersion.status == "active")
        .order_by(ModelVersion.id.desc())
        .limit(1)
    )
    if latest_run is not None:
        run_mv = db.scalar(select(ModelVersion).where(ModelVersion.id == latest_run.model_version_id))
        if run_mv is not None:
            active_mv = run_mv

    cutoff_date = latest_run.cutoff_date if latest_run else db.scalar(
        select(func.max(DailySale.sale_date)).where(DailySale.is_missing == False)  # noqa: E712
    )
    history_start = date_from or ((cutoff_date - timedelta(days=27)) if cutoff_date else date.today() - timedelta(days=28))

    # Determine unit label
    unit_label = "units"
    if sku_id is not None:
        selected_sku = db.scalar(select(Sku).where(Sku.id == sku_id))
        if selected_sku:
            unit_label = selected_sku.unit_of_measure

    # Historical actual series (aggregated if sku_id/warehouse_id omitted)
    sales_stmt = select(
        DailySale.sale_date,
        func.sum(func.coalesce(DailySale.units_sold, 0.0)).label("units"),
        func.bool_or(DailySale.is_missing).label("any_missing"),
        func.bool_or(DailySale.is_stockout_constrained).label("any_stockout"),
    ).where(DailySale.sale_date >= history_start)
    if cutoff_date:
        sales_stmt = sales_stmt.where(DailySale.sale_date <= cutoff_date)
    if sku_id is not None:
        sales_stmt = sales_stmt.where(DailySale.sku_id == sku_id)
    if warehouse_id is not None:
        sales_stmt = sales_stmt.where(DailySale.warehouse_id == warehouse_id)
    sales_stmt = sales_stmt.group_by(DailySale.sale_date).order_by(DailySale.sale_date.asc())
    hist_rows = db.execute(sales_stmt).all()

    chart_series: list[OverviewChartPoint] = []
    for r in hist_rows:
        # When filtered to a single SKU+warehouse and is_missing=True, show null actual
        is_single = sku_id is not None and warehouse_id is not None
        actual_val = None if (is_single and r.any_missing) else round(float(r.units or 0.0), 2)
        chart_series.append(
            OverviewChartPoint(
                date=r.sale_date,
                actual_units=actual_val,
                is_forecast=False,
                is_missing_actual=bool(r.any_missing),
                is_stockout_constrained=bool(r.any_stockout),
            )
        )

    total_forecast_demand = 0.0
    has_uncertainty = False
    forecast_start_date: date | None = None

    if latest_run is not None:
        fc_stmt = select(
            ForecastResult.forecast_date,
            func.sum(ForecastResult.point_forecast).label("pt"),
            func.sum(ForecastResult.p10).label("p10"),
            func.sum(ForecastResult.p50).label("p50"),
            func.sum(ForecastResult.p90).label("p90"),
            func.bool_and(ForecastResult.has_uncertainty).label("all_unc"),
        ).where(
            ForecastResult.forecast_run_id == latest_run.id,
            ForecastResult.horizon_step <= horizon_days,
        )
        if sku_id is not None:
            fc_stmt = fc_stmt.where(ForecastResult.sku_id == sku_id)
        if warehouse_id is not None:
            fc_stmt = fc_stmt.where(ForecastResult.warehouse_id == warehouse_id)
        fc_stmt = fc_stmt.group_by(ForecastResult.forecast_date).order_by(ForecastResult.forecast_date.asc())
        fc_rows = db.execute(fc_stmt).all()

        for r in fc_rows:
            if forecast_start_date is None:
                forecast_start_date = r.forecast_date
            pt = round(float(r.pt or 0.0), 2)
            total_forecast_demand += pt
            unc = bool(r.all_unc) and r.p10 is not None and r.p90 is not None
            if unc:
                has_uncertainty = True
            chart_series.append(
                OverviewChartPoint(
                    date=r.forecast_date,
                    forecast_units=pt,
                    p10=round(float(r.p10), 2) if unc else None,
                    p50=round(float(r.p50 or pt), 2) if unc else None,
                    p90=round(float(r.p90), 2) if unc else None,
                    is_forecast=True,
                )
            )

    risks_full, as_of_date = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    risk_summaries = [RiskSummaryItem(**item["summary"]) for item in risks_full]
    shortage_or_watch = [r for r in risk_summaries if r.risk_status in ("shortage", "watch")]

    # Latest backtest WMAPE for active model
    wmape_metric = None
    if active_mv is not None:
        wmape_metric = db.scalar(
            select(ModelMetric)
            .where(
                ModelMetric.model_version_id == active_mv.id,
                ModelMetric.horizon_days == (horizon_days if horizon_days in (7, 14, 28) else 14),
            )
            .limit(1)
        )

    wmape_val_str = "Unavailable"
    wmape_as_of = "No backtest yet"
    if wmape_metric is not None:
        wmape_as_of = f"{wmape_metric.eval_start_date.isoformat()} → {wmape_metric.eval_end_date.isoformat()}"
        if wmape_metric.wmape_available and wmape_metric.wmape is not None:
            wmape_val_str = f"{wmape_metric.wmape * 100:.1f}%"

    fc_end = (forecast_start_date + timedelta(days=horizon_days - 1)) if forecast_start_date else None
    kpis = [
        KpiMetric(
            label=f"Forecast Demand ({horizon_days}d)",
            value=f"{total_forecast_demand:,.0f}",
            unit=unit_label,
            as_of=(
                f"{forecast_start_date.isoformat()} → {fc_end.isoformat()}"
                if forecast_start_date and fc_end
                else "No published forecast"
            ),
            subtext="Active scope total",
        ),
        KpiMetric(
            label="Stockout-Risk SKUs",
            value=str(len(shortage_or_watch)),
            unit="SKU-locations",
            as_of=f"As of {as_of_date.isoformat()}" if as_of_date else "No snapshot",
            subtext=f"{sum(1 for r in risk_summaries if r.risk_status == 'shortage')} critical shortages",
        ),
        KpiMetric(
            label="Latest Backtest WMAPE",
            value=wmape_val_str,
            unit=f"{horizon_days}d horizon",
            as_of=wmape_as_of,
            subtext=active_mv.version_tag if active_mv else "No active model",
        ),
        KpiMetric(
            label="Last Successful Forecast",
            value=latest_run.cutoff_date.isoformat() if latest_run else "None",
            unit=f"Run #{latest_run.id}" if latest_run else None,
            as_of=(
                latest_run.published_at.strftime("%Y-%m-%d %H:%M UTC")
                if latest_run and latest_run.published_at
                else "Pending"
            ),
            subtext=active_mv.model_name.upper() if active_mv else None,
        ),
    ]

    return OverviewResponse(
        kpis=kpis,
        chart_series=chart_series,
        forecast_start_date=forecast_start_date,
        active_model_version=active_mv.version_tag if active_mv else None,
        active_model_name=active_mv.model_name if active_mv else None,
        has_uncertainty=has_uncertainty,
        unit_of_measure=unit_label,
        risks=risk_summaries[:12],
        last_forecast_run_at=latest_run.published_at if latest_run else None,
        data_cutoff_date=cutoff_date,
    )
