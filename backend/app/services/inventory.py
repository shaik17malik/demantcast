from __future__ import annotations

import math
from datetime import date, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DailySale,
    ForecastResult,
    ForecastRun,
    InboundShipment,
    InventorySnapshot,
    Sku,
    Warehouse,
)


def compute_inventory_risks(
    db: Session,
    horizon_days: int = 14,
    sku_id: int | None = None,
    warehouse_id: int | None = None,
) -> tuple[list[dict], date | None]:
    """Project stock day by day across SKU-warehouse pairs using published forecasts."""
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

    skus = {s.id: s for s in db.scalars(select(Sku)).all()}
    warehouses = {w.id: w for w in db.scalars(select(Warehouse)).all()}

    # Determine pairs from inventory snapshots or forecast results
    snap_rows = db.scalars(
        select(InventorySnapshot).order_by(InventorySnapshot.snapshot_date.desc())
    ).all()
    latest_snaps: dict[tuple[int, int], InventorySnapshot] = {}
    for snap in snap_rows:
        key = (snap.sku_id, snap.warehouse_id)
        if key not in latest_snaps:
            latest_snaps[key] = snap

    fc_map: dict[tuple[int, int], list[ForecastResult]] = {}
    if latest_run is not None:
        fc_rows = db.scalars(
            select(ForecastResult)
            .where(
                ForecastResult.forecast_run_id == latest_run.id,
                ForecastResult.horizon_step <= horizon_days,
            )
            .order_by(ForecastResult.forecast_date.asc())
        ).all()
        for r in fc_rows:
            fc_map.setdefault((r.sku_id, r.warehouse_id), []).append(r)

    all_pairs = sorted(set(latest_snaps.keys()) | set(fc_map.keys()))
    if sku_id is not None:
        all_pairs = [p for p in all_pairs if p[0] == sku_id]
    if warehouse_id is not None:
        all_pairs = [p for p in all_pairs if p[1] == warehouse_id]

    inbounds = db.scalars(
        select(InboundShipment).where(InboundShipment.status.in_(["scheduled", "delayed"]))
    ).all()
    inbound_by_pair: dict[tuple[int, int], list[InboundShipment]] = {}
    for ib in inbounds:
        inbound_by_pair.setdefault((ib.sku_id, ib.warehouse_id), []).append(ib)

    as_of_date = latest_run.cutoff_date if latest_run else None
    if as_of_date is None and latest_snaps:
        as_of_date = max(s.snapshot_date for s in latest_snaps.values())

    items: list[dict] = []
    for s_id, w_id in all_pairs:
        sku = skus.get(s_id)
        wh = warehouses.get(w_id)
        if sku is None or wh is None:
            continue

        snap = latest_snaps.get((s_id, w_id))
        fc_list = fc_map.get((s_id, w_id), [])
        pair_inbounds = inbound_by_pair.get((s_id, w_id), [])

        missing_inputs: list[str] = []
        if snap is None or snap.on_hand_qty is None:
            missing_inputs.append("on_hand_qty")
        lead_time = snap.lead_time_days if (snap and snap.lead_time_days is not None) else wh.default_lead_time_days
        if lead_time is None:
            missing_inputs.append("lead_time_days")
        if not fc_list:
            missing_inputs.append("published_forecast")

        delayed_unknown = [
            ib for ib in pair_inbounds if ib.status == "delayed" and ib.expected_arrival_date is None
        ]
        if delayed_unknown:
            missing_inputs.append("delayed_inbound_arrival_date")

        start_date = (latest_run.cutoff_date + timedelta(days=1)) if latest_run else (
            (snap.snapshot_date + timedelta(days=1)) if snap else date.today()
        )
        proj_days = len(fc_list) if fc_list else horizon_days
        end_date = start_date + timedelta(days=proj_days - 1)

        scheduled_in_window = [
            ib
            for ib in pair_inbounds
            if ib.expected_arrival_date is not None and start_date <= ib.expected_arrival_date <= end_date
        ]
        total_inbound_qty = round(sum(ib.quantity for ib in scheduled_in_window), 2)
        dated_inbounds = sorted(
            [ib for ib in pair_inbounds if ib.expected_arrival_date is not None and ib.expected_arrival_date >= start_date],
            key=lambda x: x.expected_arrival_date,
        )
        next_inbound_date = dated_inbounds[0].expected_arrival_date if dated_inbounds else None

        expected_demand = round(sum(f.point_forecast for f in fc_list), 2)
        avg_daily_demand = expected_demand / max(1, len(fc_list)) if fc_list else 0.0

        # If insufficient inputs, withhold recommendation and report missing inputs clearly
        if missing_inputs:
            net_on_hand = (
                round(max(0.0, float(snap.on_hand_qty) - float(snap.allocated_qty or 0.0)), 2)
                if snap and snap.on_hand_qty is not None
                else None
            )
            items.append(
                {
                    "summary": {
                        "sku_id": s_id,
                        "sku_code": sku.sku_code,
                        "sku_name": sku.name,
                        "warehouse_id": w_id,
                        "warehouse_code": wh.code,
                        "warehouse_name": wh.name,
                        "on_hand_qty": net_on_hand,
                        "inbound_qty": total_inbound_qty,
                        "next_inbound_date": next_inbound_date,
                        "lead_time_days": lead_time,
                        "expected_demand_horizon": expected_demand,
                        "earliest_stockout_date": None,
                        "days_until_stockout": None,
                        "days_of_supply": None,
                        "risk_status": "insufficient_data",
                        "urgency_score": 500.0,  # Surface near top for planner attention
                        "missing_inputs": missing_inputs,
                        "suggested_reorder_qty": None,
                        "unit_of_measure": sku.unit_of_measure,
                    },
                    "snapshot_date": snap.snapshot_date if snap else None,
                    "safety_stock_qty": snap.safety_stock_qty if snap else None,
                    "reorder_point_qty": snap.reorder_point_qty if snap else None,
                    "excess_threshold_days": sku.excess_days_threshold,
                    "calculation_explanation": (
                        f"Reorder calculation withheld because required inputs are missing or incomplete: "
                        f"{', '.join(missing_inputs)}. Update inventory snapshot or warehouse lead time to enable recommendations."
                    ),
                    "recommendation_status": "withheld_insufficient_data",
                    "daily_projection": [],
                    "inbound_shipments": [
                        {
                            "shipment_ref": ib.shipment_ref,
                            "expected_arrival_date": ib.expected_arrival_date.isoformat() if ib.expected_arrival_date else None,
                            "quantity": ib.quantity,
                            "status": ib.status,
                        }
                        for ib in pair_inbounds
                    ],
                }
            )
            continue

        net_on_hand = round(max(0.0, float(snap.on_hand_qty) - float(snap.allocated_qty or 0.0)), 2)
        safety_stock_qty = (
            float(snap.safety_stock_qty)
            if snap.safety_stock_qty is not None
            else round(sku.safety_stock_days * avg_daily_demand, 2)
        )
        reorder_point_qty = (
            float(snap.reorder_point_qty)
            if snap.reorder_point_qty is not None
            else round((lead_time * avg_daily_demand) + safety_stock_qty, 2)
        )

        # Day-by-day simulation
        inbound_by_date: dict[date, float] = {}
        for ib in pair_inbounds:
            if ib.expected_arrival_date is not None:
                inbound_by_date[ib.expected_arrival_date] = (
                    inbound_by_date.get(ib.expected_arrival_date, 0.0) + float(ib.quantity)
                )

        running_stock = net_on_hand
        earliest_stockout: date | None = None
        days_until_stockout: int | None = None
        min_projected_stock = running_stock
        daily_projection: list[dict] = []

        for idx, fc in enumerate(fc_list):
            d = fc.forecast_date
            arriving = round(inbound_by_date.get(d, 0.0), 2)
            start_stk = round(running_stock, 2)
            available = start_stk + arriving
            demand = round(float(fc.point_forecast), 2)
            ending = round(available - demand, 2)
            is_stockout = ending <= 0.0
            if is_stockout and earliest_stockout is None:
                earliest_stockout = d
                days_until_stockout = idx + 1
            min_projected_stock = min(min_projected_stock, ending)
            running_stock = max(0.0, ending)
            daily_projection.append(
                {
                    "date": d,
                    "starting_stock": start_stk,
                    "expected_demand": demand,
                    "inbound_arriving": arriving,
                    "ending_stock": ending,
                    "safety_stock_target": round(safety_stock_qty, 2),
                    "is_stockout": is_stockout,
                }
            )

        days_of_supply = (
            round(net_on_hand / avg_daily_demand, 1) if avg_daily_demand > 0.05 else (999.0 if net_on_hand > 0 else 0.0)
        )

        if earliest_stockout is not None or net_on_hand <= 0:
            risk_status = "shortage"
            urgency_score = 1000.0 - float(days_until_stockout or 0) * 10.0
        elif min_projected_stock < safety_stock_qty:
            risk_status = "watch"
            urgency_score = 400.0 - min(300.0, min_projected_stock)
        elif days_of_supply > sku.excess_days_threshold:
            risk_status = "excess"
            urgency_score = 150.0 + min(100.0, days_of_supply - sku.excess_days_threshold)
        else:
            risk_status = "healthy"
            urgency_score = max(1.0, 100.0 - days_of_supply)

        # Suggested reorder calculation for shortage/watch
        suggested_reorder: float | None = None
        if risk_status in ("shortage", "watch"):
            cover_days = lead_time + max(14, horizon_days)
            target_cover_demand = avg_daily_demand * cover_days
            lead_end = start_date + timedelta(days=max(0, lead_time - 1))
            inbound_in_cover = sum(
                ib.quantity
                for ib in pair_inbounds
                if ib.expected_arrival_date is not None and start_date <= ib.expected_arrival_date <= end_date
            )
            needed = max(0.0, target_cover_demand + safety_stock_qty - (net_on_hand + inbound_in_cover))
            suggested_reorder = float(math.ceil(needed / 5.0) * 5) if needed > 0 else 0.0
            rec_status = "recommended" if suggested_reorder > 0 else "none_needed"
            explanation = (
                f"Net stock on hand is {net_on_hand:.0f} {sku.unit_of_measure} (safety target {safety_stock_qty:.0f}, "
                f"lead time {lead_time}d). Projected {len(fc_list)}-day demand is {expected_demand:.0f} "
                f"({avg_daily_demand:.1f}/day) with {inbound_in_cover:.0f} inbound arriving in window "
                f"(next arrival before lead cutoff {lead_end.isoformat()} checked). "
                + (
                    f"Earliest projected stockout on {earliest_stockout.isoformat()}. "
                    if earliest_stockout
                    else "Projected stock dips below safety stock. "
                )
                + f"Recommended order quantity: {suggested_reorder:.0f} {sku.unit_of_measure} (rounded to lot size 5) "
                f"to cover {cover_days} days plus safety stock."
            )
        elif risk_status == "excess":
            rec_status = "none_needed"
            explanation = (
                f"Net stock on hand ({net_on_hand:.0f} {sku.unit_of_measure}) equals ~{days_of_supply:.1f} days of supply "
                f"at {avg_daily_demand:.1f}/day expected demand, exceeding the {sku.excess_days_threshold}-day excess threshold. "
                f"Hold replenishment and consider rebalancing or promotional markdown."
            )
        else:
            rec_status = "none_needed"
            explanation = (
                f"Net stock ({net_on_hand:.0f} {sku.unit_of_measure}, {days_of_supply:.1f} days of supply) plus scheduled "
                f"inbound ({total_inbound_qty:.0f}) remains above safety stock ({safety_stock_qty:.0f}) throughout the {len(fc_list)}-day horizon."
            )

        items.append(
            {
                "summary": {
                    "sku_id": s_id,
                    "sku_code": sku.sku_code,
                    "sku_name": sku.name,
                    "warehouse_id": w_id,
                    "warehouse_code": wh.code,
                    "warehouse_name": wh.name,
                    "on_hand_qty": net_on_hand,
                    "inbound_qty": total_inbound_qty,
                    "next_inbound_date": next_inbound_date,
                    "lead_time_days": lead_time,
                    "expected_demand_horizon": expected_demand,
                    "earliest_stockout_date": earliest_stockout,
                    "days_until_stockout": days_until_stockout,
                    "days_of_supply": days_of_supply,
                    "risk_status": risk_status,
                    "urgency_score": round(urgency_score, 2),
                    "missing_inputs": [],
                    "suggested_reorder_qty": suggested_reorder,
                    "unit_of_measure": sku.unit_of_measure,
                },
                "snapshot_date": snap.snapshot_date,
                "safety_stock_qty": round(safety_stock_qty, 2),
                "reorder_point_qty": round(reorder_point_qty, 2),
                "excess_threshold_days": sku.excess_days_threshold,
                "calculation_explanation": explanation,
                "recommendation_status": rec_status,
                "daily_projection": daily_projection,
                "inbound_shipments": [
                    {
                        "shipment_ref": ib.shipment_ref,
                        "expected_arrival_date": ib.expected_arrival_date.isoformat() if ib.expected_arrival_date else None,
                        "quantity": ib.quantity,
                        "status": ib.status,
                    }
                    for ib in pair_inbounds
                ],
            }
        )

    items.sort(key=lambda x: (-x["summary"]["urgency_score"], x["summary"]["sku_code"]))
    return items, as_of_date
