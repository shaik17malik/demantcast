from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.schemas import (
    DailyInventoryProjection,
    InventoryRiskDetailResponse,
    InventoryRisksListResponse,
    RiskSummaryItem,
)
from app.security import get_current_user
from app.services.inventory import compute_inventory_risks

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("/risks", response_model=InventoryRisksListResponse)
def list_inventory_risks(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    horizon_days: int = Query(14, ge=1, le=28),
    sku_id: int | None = Query(None),
    warehouse_id: int | None = Query(None),
    risk_status: str | None = Query(None),
    search: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> InventoryRisksListResponse:
    all_items, as_of_date = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    filtered = [item["summary"] for item in all_items]
    if risk_status:
        filtered = [x for x in filtered if x["risk_status"] == risk_status]
    if search:
        q = search.strip().lower()
        filtered = [
            x
            for x in filtered
            if q in x["sku_code"].lower()
            or q in x["sku_name"].lower()
            or q in x["warehouse_code"].lower()
            or q in x["warehouse_name"].lower()
        ]

    total = len(filtered)
    start = (page - 1) * page_size
    page_items = [RiskSummaryItem(**x) for x in filtered[start : start + page_size]]
    return InventoryRisksListResponse(
        items=page_items,
        total=total,
        page=page,
        page_size=page_size,
        as_of_date=as_of_date,
    )


@router.get("/risks/{sku_id}/{warehouse_id}", response_model=InventoryRiskDetailResponse)
def get_inventory_risk_detail(
    sku_id: int,
    warehouse_id: int,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    horizon_days: int = Query(14, ge=1, le=28),
) -> InventoryRiskDetailResponse:
    items, _ = compute_inventory_risks(
        db, horizon_days=horizon_days, sku_id=sku_id, warehouse_id=warehouse_id
    )
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory risk record not found for SKU and warehouse.",
        )
    detail = items[0]
    return InventoryRiskDetailResponse(
        summary=RiskSummaryItem(**detail["summary"]),
        snapshot_date=detail["snapshot_date"],
        safety_stock_qty=detail["safety_stock_qty"],
        reorder_point_qty=detail["reorder_point_qty"],
        excess_threshold_days=detail["excess_threshold_days"],
        calculation_explanation=detail["calculation_explanation"],
        recommendation_status=detail["recommendation_status"],
        daily_projection=[DailyInventoryProjection(**p) for p in detail["daily_projection"]],
        inbound_shipments=detail["inbound_shipments"],
    )
