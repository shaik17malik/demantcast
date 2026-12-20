from __future__ import annotations

from typing import Annotated
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import DailySale, ForecastRun, Sku, User, Warehouse
from app.schemas import FilterOptionsResponse, SkuOption, WarehouseOption
from app.security import get_current_user

router = APIRouter(prefix="/api/filters", tags=["filters"])


@router.get("", response_model=FilterOptionsResponse)
def get_filter_options(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FilterOptionsResponse:
    skus = db.scalars(select(Sku).order_by(Sku.sku_code.asc())).all()
    warehouses = db.scalars(select(Warehouse).order_by(Warehouse.code.asc())).all()
    bounds = db.execute(
        select(func.min(DailySale.sale_date), func.max(DailySale.sale_date)).where(
            DailySale.is_missing == False  # noqa: E712
        )
    ).one()
    latest_run = db.scalar(
        select(ForecastRun)
        .where(ForecastRun.status == "published")
        .order_by(ForecastRun.published_at.desc(), ForecastRun.id.desc())
        .limit(1)
    )
    return FilterOptionsResponse(
        skus=[
            SkuOption(
                id=s.id,
                sku_code=s.sku_code,
                name=s.name,
                category=s.category,
                unit_of_measure=s.unit_of_measure,
                unit_cost=s.unit_cost,
                selling_price=s.selling_price,
            )
            for s in skus
        ],
        warehouses=[
            WarehouseOption(
                id=w.id,
                code=w.code,
                name=w.name,
                region=w.region,
                default_lead_time_days=w.default_lead_time_days,
            )
            for w in warehouses
        ],
        min_date=bounds[0],
        max_date=bounds[1],
        latest_cutoff_date=latest_run.cutoff_date if latest_run else bounds[1],
    )
