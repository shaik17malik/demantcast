from __future__ import annotations

from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.schemas import InventoryRiskDetailResponse, InventoryRisksListResponse, RiskSummaryItem
from app.security import get_current_user
from app.services.inventory import compute_inventory_risks

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("/risks", response_model=InventoryRisksListResponse)
def list_inventory_risks(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    horizon_days: int = Query(default=14, ge=7, le=28),
    sku_id: int | None = Query(default=None),
    warehouse_id: int | None = Query(default=None),
    risk_status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> InventoryRisksListResponse:
    items_full, as_of_date = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    summaries = [RiskSummaryItem(**item["summary"]) for item in items_full]
    if risk_status and risk_status != "all":
        summaries = [s for s in summaries if s.risk_status == risk_status]

    total = len(summaries)
    start = (page - 1) * page_size
    paged = summaries[start : start + page_size]
    return InventoryRisksListResponse(
        items=paged,
        total=total,
        page=page,
        page_size=page_size,
        as_of_date=as_of_date,
    )


@router.get("/risks/{sku_id}/{warehouse_id}", response_model=InventoryRiskDetailResponse)
def get_inventory_risk_detail(
    sku_id: int,
    warehouse_id: int,
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    horizon_days: int = Query(default=14, ge=7, le=28),
) -> InventoryRiskDetailResponse:
    items_full, _ = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    if not items_full:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory risk record not found for this SKU and warehouse.",
        )
    return InventoryRiskDetailResponse(**items_full[0])
