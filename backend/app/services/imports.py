from __future__ import annotations

import csv
import hashlib
import io
from datetime import date, datetime, timezone
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import (
    DailySale,
    DatasetVersion,
    ImportHistory,
    InboundShipment,
    InventorySnapshot,
    Sku,
    Warehouse,
)

IMPORT_TEMPLATES: dict[str, list[str]] = {
    "daily_sales": [
        "sku_code",
        "warehouse_code",
        "sale_date",
        "units_sold",
        "is_missing",
        "is_stockout_constrained",
        "promo_flag",
        "discount_pct",
        "holiday_flag",
        "unit_price",
        "competitor_price",
        "web_trend_index",
        "macro_index",
    ],
    "inventory_snapshots": [
        "sku_code",
        "warehouse_code",
        "snapshot_date",
        "on_hand_qty",
        "allocated_qty",
        "lead_time_days",
        "safety_stock_qty",
        "reorder_point_qty",
    ],
    "inbound_shipments": [
        "sku_code",
        "warehouse_code",
        "shipment_ref",
        "expected_arrival_date",
        "quantity",
        "status",
    ],
}

REQUIRED_COLUMNS: dict[str, set[str]] = {
    "daily_sales": {"sku_code", "warehouse_code", "sale_date"},
    "inventory_snapshots": {"sku_code", "warehouse_code", "snapshot_date"},
    "inbound_shipments": {"sku_code", "warehouse_code", "shipment_ref", "quantity"},
}


def _parse_bool(raw: str | None, default: bool = False) -> tuple[bool, bool]:
    if raw is None or str(raw).strip() == "":
        return default, True
    val = str(raw).strip().lower()
    if val in {"true", "1", "yes", "y", "t"}:
        return True, True
    if val in {"false", "0", "no", "n", "f"}:
        return False, True
    return default, False


def _parse_date(raw: str | None) -> tuple[date | None, bool]:
    if raw is None or str(raw).strip() == "":
        return None, True
    s = str(raw).strip()
    try:
        return date.fromisoformat(s[:10]), True
    except ValueError:
        return None, False


def _parse_float(raw: str | None) -> tuple[float | None, bool]:
    if raw is None or str(raw).strip() == "":
        return None, True
    try:
        v = float(str(raw).strip())
        if v != v:  # NaN
            return None, False
        return v, True
    except ValueError:
        return None, False


def _parse_int(raw: str | None) -> tuple[int | None, bool]:
    if raw is None or str(raw).strip() == "":
        return None, True
    try:
        return int(float(str(raw).strip())), True
    except ValueError:
        return None, False


def generate_template_csv(import_type: str) -> str:
    if import_type not in IMPORT_TEMPLATES:
        raise ValueError(f"Unsupported import_type '{import_type}'.")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(IMPORT_TEMPLATES[import_type])
    if import_type == "daily_sales":
        writer.writerow([
            "SKU-101", "WH-EAST", "2026-12-01", "42", "false", "false",
            "true", "15", "false", "29.99", "31.50", "68.5", "101.2",
        ])
    elif import_type == "inventory_snapshots":
        writer.writerow(["SKU-101", "WH-EAST", "2026-12-01", "180", "15", "5", "90", "210"])
    elif import_type == "inbound_shipments":
        writer.writerow(["SKU-101", "WH-EAST", "PO-2026-991", "2026-12-05", "150", "scheduled"])
    return buf.getvalue()


def preview_csv_import(
    db: Session,
    filename: str,
    import_type: str,
    csv_bytes: bytes,
    uploaded_by_id: int,
) -> ImportHistory:
    if import_type not in IMPORT_TEMPLATES:
        raise ValueError(f"Unsupported import_type '{import_type}'. Allowed: {', '.join(IMPORT_TEMPLATES)}")

    try:
        text_data = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(text_data))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing header row.")

    headers = {h.strip() for h in reader.fieldnames if h}
    missing_cols = sorted(REQUIRED_COLUMNS[import_type] - headers)
    if missing_cols:
        raise ValueError(
            f"CSV is missing required columns for {import_type}: {', '.join(missing_cols)}."
        )

    sku_map = {s.sku_code.upper(): s.id for s in db.scalars(select(Sku)).all()}
    wh_map = {w.code.upper(): w.id for w in db.scalars(select(Warehouse)).all()}

    errors: list[dict] = []
    valid_payload: list[dict] = []
    total_rows = 0
    seen_keys: set[tuple] = set()
    dates_seen: list[date] = []

    for row_idx, raw_row in enumerate(reader, start=2):
        total_rows += 1
        row = {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items() if k}

        sku_code = (row.get("sku_code") or "").upper()
        wh_code = (row.get("warehouse_code") or "").upper()
        sku_id = sku_map.get(sku_code)
        wh_id = wh_map.get(wh_code)

        row_errors_start = len(errors)
        if not sku_code or sku_id is None:
            errors.append({
                "row_number": row_idx,
                "field": "sku_code",
                "value": row.get("sku_code"),
                "message": f"Unknown or missing SKU code '{row.get('sku_code', '')}'.",
                "correction": "Use a valid sku_code from the catalog (e.g. SKU-101).",
            })
        if not wh_code or wh_id is None:
            errors.append({
                "row_number": row_idx,
                "field": "warehouse_code",
                "value": row.get("warehouse_code"),
                "message": f"Unknown or missing warehouse code '{row.get('warehouse_code', '')}'.",
                "correction": "Use a valid warehouse_code (e.g. WH-EAST, WH-WEST).",
            })

        if import_type == "daily_sales":
            s_date, ok_date = _parse_date(row.get("sale_date"))
            if not ok_date or s_date is None:
                errors.append({
                    "row_number": row_idx,
                    "field": "sale_date",
                    "value": row.get("sale_date"),
                    "message": "Invalid or missing sale_date.",
                    "correction": "Provide an ISO date formatted YYYY-MM-DD.",
                })
            units, ok_units = _parse_float(row.get("units_sold"))
            is_missing, ok_miss = _parse_bool(row.get("is_missing"), default=(units is None))
            if not ok_units or (units is not None and units < 0):
                errors.append({
                    "row_number": row_idx,
                    "field": "units_sold",
                    "value": row.get("units_sold"),
                    "message": "units_sold must be a non-negative number or blank when is_missing=true.",
                    "correction": "Enter a number >= 0, or leave blank with is_missing=true.",
                })
            if not ok_miss:
                errors.append({
                    "row_number": row_idx,
                    "field": "is_missing",
                    "value": row.get("is_missing"),
                    "message": "is_missing must be true/false.",
                    "correction": "Use true or false.",
                })
            if units is None and not is_missing:
                is_missing = True

            is_stockout, ok_so = _parse_bool(row.get("is_stockout_constrained"), default=False)
            promo_flag, ok_promo = _parse_bool(row.get("promo_flag"), default=False)
            holiday_flag, ok_hol = _parse_bool(row.get("holiday_flag"), default=False)
            if not (ok_so and ok_promo and ok_hol):
                errors.append({
                    "row_number": row_idx,
                    "field": "flags",
                    "value": f"stockout={row.get('is_stockout_constrained')}, promo={row.get('promo_flag')}",
                    "message": "Boolean flags must be true/false.",
                    "correction": "Use true or false for flag columns.",
                })

            discount_pct, ok_disc = _parse_float(row.get("discount_pct"))
            discount_val = discount_pct if discount_pct is not None else 0.0
            if not ok_disc or discount_val < 0 or discount_val > 100:
                errors.append({
                    "row_number": row_idx,
                    "field": "discount_pct",
                    "value": row.get("discount_pct"),
                    "message": "discount_pct must be between 0 and 100.",
                    "correction": "Specify a percentage from 0 to 100.",
                })

            unit_price, ok_up = _parse_float(row.get("unit_price"))
            comp_price, ok_cp = _parse_float(row.get("competitor_price"))
            web_trend, ok_wt = _parse_float(row.get("web_trend_index"))
            macro_idx, ok_mi = _parse_float(row.get("macro_index"))
            if not (ok_up and ok_cp and ok_wt and ok_mi):
                errors.append({
                    "row_number": row_idx,
                    "field": "numeric_covariates",
                    "value": row.get("unit_price"),
                    "message": "Optional covariate columns must be numeric when provided.",
                    "correction": "Provide valid decimal numbers or leave blank.",
                })

            if sku_id and wh_id and s_date:
                key = (sku_id, wh_id, s_date.isoformat())
                if key in seen_keys:
                    errors.append({
                        "row_number": row_idx,
                        "field": "sale_date",
                        "value": s_date.isoformat(),
                        "message": f"Duplicate (sku_code, warehouse_code, sale_date) within CSV.",
                        "correction": "Deduplicate rows so each SKU, warehouse, and date appears once.",
                    })
                seen_keys.add(key)

            if len(errors) == row_errors_start and s_date is not None:
                dates_seen.append(s_date)
                valid_payload.append({
                    "sku_id": sku_id,
                    "warehouse_id": wh_id,
                    "sale_date": s_date.isoformat(),
                    "units_sold": units if not is_missing else None,
                    "is_missing": is_missing,
                    "is_stockout_constrained": is_stockout,
                    "promo_flag": promo_flag,
                    "discount_pct": discount_val,
                    "holiday_flag": holiday_flag,
                    "unit_price": unit_price,
                    "competitor_price": comp_price,
                    "web_trend_index": web_trend,
                    "macro_index": macro_idx,
                })

        elif import_type == "inventory_snapshots":
            snap_date, ok_date = _parse_date(row.get("snapshot_date"))
            if not ok_date or snap_date is None:
                errors.append({
                    "row_number": row_idx,
                    "field": "snapshot_date",
                    "value": row.get("snapshot_date"),
                    "message": "Invalid or missing snapshot_date.",
                    "correction": "Provide an ISO date formatted YYYY-MM-DD.",
                })
            on_hand, ok_oh = _parse_float(row.get("on_hand_qty"))
            if not ok_oh or (on_hand is not None and on_hand < 0):
                errors.append({
                    "row_number": row_idx,
                    "field": "on_hand_qty",
                    "value": row.get("on_hand_qty"),
                    "message": "on_hand_qty must be >= 0 or blank.",
                    "correction": "Provide a non-negative quantity or leave blank if unavailable.",
                })
            allocated, ok_al = _parse_float(row.get("allocated_qty"))
            alloc_val = allocated if allocated is not None else 0.0
            if not ok_al or alloc_val < 0:
                errors.append({
                    "row_number": row_idx,
                    "field": "allocated_qty",
                    "value": row.get("allocated_qty"),
                    "message": "allocated_qty must be >= 0.",
                    "correction": "Provide a non-negative number.",
                })
            lead_time, ok_lt = _parse_int(row.get("lead_time_days"))
            if not ok_lt or (lead_time is not None and lead_time < 0):
                errors.append({
                    "row_number": row_idx,
                    "field": "lead_time_days",
                    "value": row.get("lead_time_days"),
                    "message": "lead_time_days must be a non-negative integer.",
                    "correction": "Enter an integer >= 0 or leave blank to use warehouse default.",
                })
            safety_qty, ok_ss = _parse_float(row.get("safety_stock_qty"))
            rop_qty, ok_rop = _parse_float(row.get("reorder_point_qty"))
            if not (ok_ss and ok_rop):
                errors.append({
                    "row_number": row_idx,
                    "field": "safety_stock_qty",
                    "value": row.get("safety_stock_qty"),
                    "message": "safety_stock_qty and reorder_point_qty must be numeric.",
                    "correction": "Provide numeric quantities or leave blank.",
                })

            if sku_id and wh_id and snap_date:
                key = (sku_id, wh_id, snap_date.isoformat())
                if key in seen_keys:
                    errors.append({
                        "row_number": row_idx,
                        "field": "snapshot_date",
                        "value": snap_date.isoformat(),
                        "message": "Duplicate snapshot row for same SKU, warehouse, and date.",
                        "correction": "Keep only one snapshot row per SKU, warehouse, and date.",
                    })
                seen_keys.add(key)

            if len(errors) == row_errors_start and snap_date is not None:
                dates_seen.append(snap_date)
                valid_payload.append({
                    "sku_id": sku_id,
                    "warehouse_id": wh_id,
                    "snapshot_date": snap_date.isoformat(),
                    "on_hand_qty": on_hand,
                    "allocated_qty": alloc_val,
                    "lead_time_days": lead_time,
                    "safety_stock_qty": safety_qty,
                    "reorder_point_qty": rop_qty,
                })

        elif import_type == "inbound_shipments":
            ship_ref = (row.get("shipment_ref") or "").strip()
            if not ship_ref:
                errors.append({
                    "row_number": row_idx,
                    "field": "shipment_ref",
                    "value": row.get("shipment_ref"),
                    "message": "shipment_ref is required.",
                    "correction": "Provide a unique PO or shipment reference ID.",
                })
            arr_date, ok_arr = _parse_date(row.get("expected_arrival_date"))
            if not ok_arr:
                errors.append({
                    "row_number": row_idx,
                    "field": "expected_arrival_date",
                    "value": row.get("expected_arrival_date"),
                    "message": "Invalid expected_arrival_date.",
                    "correction": "Use YYYY-MM-DD or leave blank if delayed with unknown ETA.",
                })
            qty, ok_qty = _parse_float(row.get("quantity"))
            if not ok_qty or qty is None or qty <= 0:
                errors.append({
                    "row_number": row_idx,
                    "field": "quantity",
                    "value": row.get("quantity"),
                    "message": "quantity must be > 0.",
                    "correction": "Enter a positive shipment quantity.",
                })
            status_val = (row.get("status") or "scheduled").lower()
            if status_val not in {"scheduled", "delayed", "received", "cancelled"}:
                errors.append({
                    "row_number": row_idx,
                    "field": "status",
                    "value": row.get("status"),
                    "message": f"Invalid shipment status '{status_val}'.",
                    "correction": "Use one of: scheduled, delayed, received, cancelled.",
                })
            if sku_id and wh_id and ship_ref:
                key = (sku_id, wh_id, ship_ref)
                if key in seen_keys:
                    errors.append({
                        "row_number": row_idx,
                        "field": "shipment_ref",
                        "value": ship_ref,
                        "message": "Duplicate shipment_ref for the same SKU and warehouse.",
                        "correction": "Ensure each shipment_ref is unique per SKU and warehouse.",
                    })
                seen_keys.add(key)

            if len(errors) == row_errors_start and qty is not None:
                if arr_date is not None:
                    dates_seen.append(arr_date)
                valid_payload.append({
                    "sku_id": sku_id,
                    "warehouse_id": wh_id,
                    "shipment_ref": ship_ref,
                    "expected_arrival_date": arr_date.isoformat() if arr_date else None,
                    "quantity": qty,
                    "status": status_val,
                })

    error_row_nums = {e["row_number"] for e in errors}
    summary = {
        "checksum": hashlib.sha256(csv_bytes).hexdigest()[:16],
        "date_from": min(dates_seen).isoformat() if dates_seen else None,
        "date_to": max(dates_seen).isoformat() if dates_seen else None,
        "unique_skus": len({r["sku_id"] for r in valid_payload}),
        "unique_warehouses": len({r["warehouse_id"] for r in valid_payload}),
    }

    hist = ImportHistory(
        filename=filename,
        import_type=import_type,
        status="previewed",
        total_rows=total_rows,
        valid_rows=len(valid_payload),
        error_rows=len(error_row_nums),
        inserted_rows=0,
        updated_rows=0,
        errors_json=errors[:200],
        summary_json=summary,
        preview_payload_json=valid_payload,
        uploaded_by_id=uploaded_by_id,
    )
    db.add(hist)
    db.commit()
    db.refresh(hist)
    return hist


def confirm_csv_import(
    db: Session,
    import_id: int,
    user_id: int,
    idempotency_key: str | None = None,
) -> ImportHistory:
    if idempotency_key:
        existing = db.scalar(
            select(ImportHistory).where(ImportHistory.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing

    hist = db.scalar(select(ImportHistory).where(ImportHistory.id == import_id))
    if hist is None:
        raise ValueError(f"Import preview {import_id} not found.")
    if hist.status == "committed":
        return hist
    if not hist.preview_payload_json:
        raise ValueError("Import has no valid rows to commit.")

    if idempotency_key:
        hist.idempotency_key = idempotency_key

    payload = hist.preview_payload_json
    version_tag = f"csv-{hist.import_type}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{hist.id}"
    date_from = (
        date.fromisoformat(hist.summary_json["date_from"])
        if hist.summary_json.get("date_from")
        else None
    )
    date_to = (
        date.fromisoformat(hist.summary_json["date_to"])
        if hist.summary_json.get("date_to")
        else None
    )

    dv = DatasetVersion(
        version_tag=version_tag,
        source_type=f"csv_{hist.import_type}",
        record_count=len(payload),
        date_from=date_from,
        date_to=date_to,
        checksum=hist.summary_json.get("checksum"),
        notes=f"Uploaded via {hist.filename}",
        created_by_id=user_id,
    )
    db.add(dv)
    db.flush()

    inserted = 0
    updated = 0

    if hist.import_type == "daily_sales":
        for item in payload:
            s_date = date.fromisoformat(item["sale_date"])
            existing_row = db.scalar(
                select(DailySale).where(
                    DailySale.sku_id == item["sku_id"],
                    DailySale.warehouse_id == item["warehouse_id"],
                    DailySale.sale_date == s_date,
                )
            )
            if existing_row is None:
                db.add(
                    DailySale(
                        sku_id=item["sku_id"],
                        warehouse_id=item["warehouse_id"],
                        sale_date=s_date,
                        units_sold=item["units_sold"],
                        is_missing=item["is_missing"],
                        is_stockout_constrained=item["is_stockout_constrained"],
                        promo_flag=item["promo_flag"],
                        discount_pct=item["discount_pct"],
                        holiday_flag=item["holiday_flag"],
                        unit_price=item["unit_price"],
                        competitor_price=item["competitor_price"],
                        web_trend_index=item["web_trend_index"],
                        macro_index=item["macro_index"],
                        dataset_version_id=dv.id,
                    )
                )
                inserted += 1
            else:
                existing_row.units_sold = item["units_sold"]
                existing_row.is_missing = item["is_missing"]
                existing_row.is_stockout_constrained = item["is_stockout_constrained"]
                existing_row.promo_flag = item["promo_flag"]
                existing_row.discount_pct = item["discount_pct"]
                existing_row.holiday_flag = item["holiday_flag"]
                existing_row.unit_price = item["unit_price"]
                existing_row.competitor_price = item["competitor_price"]
                existing_row.web_trend_index = item["web_trend_index"]
                existing_row.macro_index = item["macro_index"]
                existing_row.dataset_version_id = dv.id
                updated += 1

    elif hist.import_type == "inventory_snapshots":
        for item in payload:
            snap_date = date.fromisoformat(item["snapshot_date"])
            existing_row = db.scalar(
                select(InventorySnapshot).where(
                    InventorySnapshot.sku_id == item["sku_id"],
                    InventorySnapshot.warehouse_id == item["warehouse_id"],
                    InventorySnapshot.snapshot_date == snap_date,
                )
            )
            if existing_row is None:
                db.add(
                    InventorySnapshot(
                        sku_id=item["sku_id"],
                        warehouse_id=item["warehouse_id"],
                        snapshot_date=snap_date,
                        on_hand_qty=item["on_hand_qty"],
                        allocated_qty=item["allocated_qty"],
                        lead_time_days=item["lead_time_days"],
                        safety_stock_qty=item["safety_stock_qty"],
                        reorder_point_qty=item["reorder_point_qty"],
                        dataset_version_id=dv.id,
                    )
                )
                inserted += 1
            else:
                existing_row.on_hand_qty = item["on_hand_qty"]
                existing_row.allocated_qty = item["allocated_qty"]
                existing_row.lead_time_days = item["lead_time_days"]
                existing_row.safety_stock_qty = item["safety_stock_qty"]
                existing_row.reorder_point_qty = item["reorder_point_qty"]
                existing_row.dataset_version_id = dv.id
                updated += 1

    elif hist.import_type == "inbound_shipments":
        for item in payload:
            arr_date = (
                date.fromisoformat(item["expected_arrival_date"])
                if item["expected_arrival_date"]
                else None
            )
            existing_row = db.scalar(
                select(InboundShipment).where(
                    InboundShipment.sku_id == item["sku_id"],
                    InboundShipment.warehouse_id == item["warehouse_id"],
                    InboundShipment.shipment_ref == item["shipment_ref"],
                )
            )
            if existing_row is None:
                db.add(
                    InboundShipment(
                        sku_id=item["sku_id"],
                        warehouse_id=item["warehouse_id"],
                        shipment_ref=item["shipment_ref"],
                        expected_arrival_date=arr_date,
                        quantity=item["quantity"],
                        status=item["status"],
                        dataset_version_id=dv.id,
                    )
                )
                inserted += 1
            else:
                existing_row.expected_arrival_date = arr_date
                existing_row.quantity = item["quantity"]
                existing_row.status = item["status"]
                existing_row.dataset_version_id = dv.id
                updated += 1

    hist.status = "committed"
    hist.inserted_rows = inserted
    hist.updated_rows = updated
    hist.dataset_version_id = dv.id
    hist.completed_at = datetime.now(timezone.utc)
    hist.preview_payload_json = None  # Free JSON storage once persisted
    db.commit()
    db.refresh(hist)
    return hist
