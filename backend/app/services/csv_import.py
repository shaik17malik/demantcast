from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import date, datetime, timezone
from sqlalchemy import select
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

SALES_COLUMNS = [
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
]

INVENTORY_COLUMNS = [
    "sku_code",
    "warehouse_code",
    "snapshot_date",
    "on_hand_qty",
    "allocated_qty",
    "lead_time_days",
    "safety_stock_qty",
    "shipment_ref",
    "inbound_qty",
    "expected_arrival_date",
    "inbound_status",
]


def get_template_csv(import_type: str, sample: bool = False) -> tuple[str, str]:
    buf = io.StringIO()
    writer = csv.writer(buf)
    if import_type == "inventory":
        writer.writerow(INVENTORY_COLUMNS)
        if sample:
            today = date.today()
            writer.writerow(["SKU-101", "WH-NORTH", today.isoformat(), "85", "10", "5", "140", "PO-DEMO-901", "200", (today.replace(day=min(28, today.day))).isoformat(), "scheduled"])
            writer.writerow(["SKU-102", "WH-SOUTH", today.isoformat(), "420", "0", "4", "90", "", "", "", ""])
        return buf.getvalue(), ("sample_inventory.csv" if sample else "template_inventory.csv")

    writer.writerow(SALES_COLUMNS)
    if sample:
        writer.writerow(["SKU-101", "WH-NORTH", "2026-12-08", "48", "false", "false", "true", "15", "false", "12.99", "13.49", "72", "101.4"])
        writer.writerow(["SKU-101", "WH-NORTH", "2026-12-09", "52", "false", "false", "true", "15", "false", "12.99", "13.49", "74", "101.4"])
        writer.writerow(["SKU-102", "WH-SOUTH", "2026-12-09", "0", "false", "true", "false", "0", "false", "8.50", "8.25", "51", "101.4"])
    return buf.getvalue(), ("sample_sales.csv" if sample else "template_sales.csv")


def _parse_bool(raw: str | None, default: bool = False) -> tuple[bool, bool]:
    if raw is None or raw.strip() == "":
        return default, True
    val = raw.strip().lower()
    if val in ("true", "1", "yes", "y"):
        return True, True
    if val in ("false", "0", "no", "n"):
        return False, True
    return default, False


def _parse_float(raw: str | None) -> tuple[float | None, bool]:
    if raw is None or raw.strip() == "":
        return None, True
    try:
        return float(raw.strip()), True
    except ValueError:
        return None, False


def _parse_int(raw: str | None) -> tuple[int | None, bool]:
    if raw is None or raw.strip() == "":
        return None, True
    try:
        val = float(raw.strip())
        if not val.is_integer():
            return None, False
        return int(val), True
    except ValueError:
        return None, False


def _parse_date(raw: str | None) -> tuple[date | None, bool]:
    if raw is None or raw.strip() == "":
        return None, True
    try:
        return date.fromisoformat(raw.strip()), True
    except ValueError:
        return None, False


def preview_csv_import(
    db: Session,
    filename: str,
    content_bytes: bytes,
    import_type: str,
    user_id: int,
) -> ImportHistory:
    text_data = content_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text_data))
    headers = [h.strip() for h in (reader.fieldnames or [])]

    skus_by_code = {s.sku_code: s for s in db.scalars(select(Sku)).all()}
    wh_by_code = {w.code: w for w in db.scalars(select(Warehouse)).all()}

    errors: list[dict] = []
    valid_records: list[dict] = []
    total_rows = 0

    required_cols = (
        {"sku_code", "warehouse_code", "snapshot_date"}
        if import_type == "inventory"
        else {"sku_code", "warehouse_code", "sale_date"}
    )
    missing_cols = sorted(required_cols - set(headers))
    if missing_cols:
        errors.append(
            {
                "row_number": 1,
                "field": ", ".join(missing_cols),
                "value": ", ".join(headers) if headers else None,
                "message": f"Missing required CSV header column(s): {', '.join(missing_cols)}.",
                "correction": f"Download the {import_type} CSV template and include columns: {', '.join(sorted(required_cols))}.",
            }
        )
    else:
        for row_idx, raw_row in enumerate(reader, start=2):
            total_rows += 1
            row = {k.strip(): (v.strip() if v is not None else "") for k, v in raw_row.items() if k}
            row_errors_before = len(errors)

            sku_code = row.get("sku_code", "")
            wh_code = row.get("warehouse_code", "")
            if not sku_code or sku_code not in skus_by_code:
                errors.append(
                    {
                        "row_number": row_idx,
                        "field": "sku_code",
                        "value": sku_code or None,
                        "message": f"Unknown or empty SKU code '{sku_code}'.",
                        "correction": f"Use an existing SKU code (e.g. {', '.join(sorted(skus_by_code.keys())[:3])}).",
                    }
                )
            if not wh_code or wh_code not in wh_by_code:
                errors.append(
                    {
                        "row_number": row_idx,
                        "field": "warehouse_code",
                        "value": wh_code or None,
                        "message": f"Unknown or empty warehouse code '{wh_code}'.",
                        "correction": f"Use an existing warehouse code (e.g. {', '.join(sorted(wh_by_code.keys()))}).",
                    }
                )

            if import_type == "inventory":
                snap_dt, ok_dt = _parse_date(row.get("snapshot_date"))
                if not ok_dt or snap_dt is None:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "snapshot_date",
                            "value": row.get("snapshot_date") or None,
                            "message": "Invalid or missing snapshot_date.",
                            "correction": "Use ISO format YYYY-MM-DD (e.g. 2026-12-10).",
                        }
                    )
                on_hand, ok_oh = _parse_float(row.get("on_hand_qty"))
                if not ok_oh or (on_hand is not None and on_hand < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "on_hand_qty",
                            "value": row.get("on_hand_qty") or None,
                            "message": "on_hand_qty must be a nonnegative number or blank.",
                            "correction": "Provide a nonnegative number >= 0 (e.g. 120) or leave blank if uncounted.",
                        }
                    )
                allocated, ok_al = _parse_float(row.get("allocated_qty"))
                if not ok_al or (allocated is not None and allocated < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "allocated_qty",
                            "value": row.get("allocated_qty") or None,
                            "message": "allocated_qty must be a nonnegative number.",
                            "correction": "Use 0 or a positive numeric quantity.",
                        }
                    )
                lead_time, ok_lt = _parse_int(row.get("lead_time_days"))
                if not ok_lt or (lead_time is not None and lead_time < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "lead_time_days",
                            "value": row.get("lead_time_days") or None,
                            "message": "lead_time_days must be a nonnegative integer.",
                            "correction": "Provide whole days >= 0 (e.g. 5) or leave blank.",
                        }
                    )
                safety_qty, ok_ss = _parse_float(row.get("safety_stock_qty"))
                if not ok_ss or (safety_qty is not None and safety_qty < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "safety_stock_qty",
                            "value": row.get("safety_stock_qty") or None,
                            "message": "safety_stock_qty must be nonnegative.",
                            "correction": "Use a number >= 0 or leave blank.",
                        }
                    )
                inbound_qty, ok_iq = _parse_float(row.get("inbound_qty"))
                if not ok_iq or (inbound_qty is not None and inbound_qty < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "inbound_qty",
                            "value": row.get("inbound_qty") or None,
                            "message": "inbound_qty must be nonnegative.",
                            "correction": "Use a number >= 0 or leave blank.",
                        }
                    )
                arrival_dt, ok_arr = _parse_date(row.get("expected_arrival_date"))
                if not ok_arr:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "expected_arrival_date",
                            "value": row.get("expected_arrival_date") or None,
                            "message": "Invalid expected_arrival_date format.",
                            "correction": "Use ISO format YYYY-MM-DD or leave blank.",
                        }
                    )
                inbound_status = (row.get("inbound_status") or "scheduled").lower()
                if inbound_status not in ("scheduled", "delayed", "received", "cancelled"):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "inbound_status",
                            "value": inbound_status,
                            "message": "Invalid inbound_status.",
                            "correction": "Use one of: scheduled, delayed, received, cancelled.",
                        }
                    )

                if len(errors) == row_errors_before:
                    valid_records.append(
                        {
                            "sku_id": skus_by_code[sku_code].id,
                            "warehouse_id": wh_by_code[wh_code].id,
                            "sku_code": sku_code,
                            "warehouse_code": wh_code,
                            "snapshot_date": snap_dt.isoformat(),
                            "on_hand_qty": on_hand,
                            "allocated_qty": allocated or 0.0,
                            "lead_time_days": lead_time,
                            "safety_stock_qty": safety_qty,
                            "shipment_ref": row.get("shipment_ref") or None,
                            "inbound_qty": inbound_qty,
                            "expected_arrival_date": arrival_dt.isoformat() if arrival_dt else None,
                            "inbound_status": inbound_status,
                        }
                    )
            else:
                sale_dt, ok_dt = _parse_date(row.get("sale_date"))
                if not ok_dt or sale_dt is None:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "sale_date",
                            "value": row.get("sale_date") or None,
                            "message": "Invalid or missing sale_date.",
                            "correction": "Use ISO format YYYY-MM-DD (e.g. 2026-12-09).",
                        }
                    )
                is_missing, ok_miss = _parse_bool(row.get("is_missing"), default=False)
                if not ok_miss:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "is_missing",
                            "value": row.get("is_missing") or None,
                            "message": "Invalid boolean for is_missing.",
                            "correction": "Use true or false.",
                        }
                    )
                units_sold, ok_units = _parse_float(row.get("units_sold"))
                if not ok_units or (units_sold is not None and units_sold < 0):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "units_sold",
                            "value": row.get("units_sold") or None,
                            "message": "units_sold must be a nonnegative number.",
                            "correction": "Enter a number >= 0 (or leave blank when is_missing=true).",
                        }
                    )
                if not is_missing and units_sold is None:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "units_sold",
                            "value": None,
                            "message": "units_sold is required unless is_missing=true.",
                            "correction": "Enter 0 for zero-sale days or set is_missing=true for unrecorded days.",
                        }
                    )
                is_stockout, ok_so = _parse_bool(row.get("is_stockout_constrained"), default=False)
                if not ok_so:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "is_stockout_constrained",
                            "value": row.get("is_stockout_constrained") or None,
                            "message": "Invalid boolean for is_stockout_constrained.",
                            "correction": "Use true or false.",
                        }
                    )
                promo_flag, ok_pr = _parse_bool(row.get("promo_flag"), default=False)
                if not ok_pr:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "promo_flag",
                            "value": row.get("promo_flag") or None,
                            "message": "Invalid boolean for promo_flag.",
                            "correction": "Use true or false.",
                        }
                    )
                discount_pct, ok_dp = _parse_float(row.get("discount_pct"))
                if not ok_dp or (discount_pct is not None and not (0.0 <= discount_pct <= 100.0)):
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "discount_pct",
                            "value": row.get("discount_pct") or None,
                            "message": "discount_pct must be between 0 and 100.",
                            "correction": "Use a percentage from 0 to 100 (e.g. 15).",
                        }
                    )
                holiday_flag, ok_hf = _parse_bool(row.get("holiday_flag"), default=False)
                if not ok_hf:
                    errors.append(
                        {
                            "row_number": row_idx,
                            "field": "holiday_flag",
                            "value": row.get("holiday_flag") or None,
                            "message": "Invalid boolean for holiday_flag.",
                            "correction": "Use true or false.",
                        }
                    )
                unit_price, ok_up = _parse_float(row.get("unit_price"))
                comp_price, ok_cp = _parse_float(row.get("competitor_price"))
                web_trend, ok_wt = _parse_float(row.get("web_trend_index"))
                macro_idx, ok_mi = _parse_float(row.get("macro_index"))
                for fname, ok_f, raw_f in [
                    ("unit_price", ok_up, row.get("unit_price")),
                    ("competitor_price", ok_cp, row.get("competitor_price")),
                    ("web_trend_index", ok_wt, row.get("web_trend_index")),
                    ("macro_index", ok_mi, row.get("macro_index")),
                ]:
                    if not ok_f:
                        errors.append(
                            {
                                "row_number": row_idx,
                                "field": fname,
                                "value": raw_f or None,
                                "message": f"{fname} must be numeric.",
                                "correction": f"Provide a valid decimal number for {fname} or leave blank.",
                            }
                        )

                if len(errors) == row_errors_before:
                    valid_records.append(
                        {
                            "sku_id": skus_by_code[sku_code].id,
                            "warehouse_id": wh_by_code[wh_code].id,
                            "sku_code": sku_code,
                            "warehouse_code": wh_code,
                            "sale_date": sale_dt.isoformat(),
                            "units_sold": None if is_missing else units_sold,
                            "is_missing": is_missing,
                            "is_stockout_constrained": is_stockout,
                            "promo_flag": promo_flag,
                            "discount_pct": discount_pct or 0.0,
                            "holiday_flag": holiday_flag,
                            "unit_price": unit_price,
                            "competitor_price": comp_price,
                            "web_trend_index": web_trend,
                            "macro_index": macro_idx,
                        }
                    )

    dates = [
        r.get("sale_date") or r.get("snapshot_date")
        for r in valid_records
        if (r.get("sale_date") or r.get("snapshot_date"))
    ]
    summary = {
        "eligible_records": len(valid_records),
        "unique_skus": len({r["sku_code"] for r in valid_records}),
        "unique_warehouses": len({r["warehouse_code"] for r in valid_records}),
        "date_from": min(dates) if dates else None,
        "date_to": max(dates) if dates else None,
        "has_errors": len(errors) > 0,
    }

    imp = ImportHistory(
        filename=filename,
        import_type=import_type,
        status="previewed",
        total_rows=total_rows,
        valid_rows=len(valid_records),
        error_rows=len(errors),
        errors_json=errors,
        summary_json=summary,
        preview_payload_json=valid_records,
        uploaded_by_id=user_id,
    )
    db.add(imp)
    db.commit()
    db.refresh(imp)
    return imp


def confirm_csv_import(
    db: Session,
    import_id: int,
    user_id: int,
    idempotency_key: str | None = None,
) -> ImportHistory:
    imp = db.scalar(select(ImportHistory).where(ImportHistory.id == import_id))
    if imp is None:
        raise ValueError(f"Import preview {import_id} not found.")

    if idempotency_key:
        existing_idem = db.scalar(
            select(ImportHistory).where(ImportHistory.idempotency_key == idempotency_key)
        )
        if existing_idem is not None and existing_idem.status == "completed":
            return existing_idem

    if imp.status == "completed":
        return imp

    records = imp.preview_payload_json or []
    if not records:
        raise ValueError("No eligible valid records found to import. Fix validation errors first.")

    try:
        checksum = hashlib.sha256(str(records).encode("utf-8")).hexdigest()[:16]
        dates = [
            date.fromisoformat(r.get("sale_date") or r.get("snapshot_date"))
            for r in records
            if (r.get("sale_date") or r.get("snapshot_date"))
        ]
        ds_ver = DatasetVersion(
            version_tag=f"csv-{imp.import_type}-{uuid.uuid4().hex[:8]}",
            source_type="csv_import",
            record_count=len(records),
            date_from=min(dates) if dates else None,
            date_to=max(dates) if dates else None,
            checksum=checksum,
            notes=f"Imported from {imp.filename}",
            created_by_id=user_id,
        )
        db.add(ds_ver)
        db.flush()

        inserted = 0
        updated = 0

        if imp.import_type == "inventory":
            for rec in records:
                snap_dt = date.fromisoformat(rec["snapshot_date"])
                existing = db.scalar(
                    select(InventorySnapshot).where(
                        InventorySnapshot.sku_id == rec["sku_id"],
                        InventorySnapshot.warehouse_id == rec["warehouse_id"],
                        InventorySnapshot.snapshot_date == snap_dt,
                    )
                )
                if existing is None:
                    db.add(
                        InventorySnapshot(
                            sku_id=rec["sku_id"],
                            warehouse_id=rec["warehouse_id"],
                            snapshot_date=snap_dt,
                            on_hand_qty=rec["on_hand_qty"],
                            allocated_qty=rec["allocated_qty"],
                            lead_time_days=rec["lead_time_days"],
                            safety_stock_qty=rec["safety_stock_qty"],
                            dataset_version_id=ds_ver.id,
                        )
                    )
                    inserted += 1
                else:
                    existing.on_hand_qty = rec["on_hand_qty"]
                    existing.allocated_qty = rec["allocated_qty"]
                    existing.lead_time_days = rec["lead_time_days"]
                    existing.safety_stock_qty = rec["safety_stock_qty"]
                    existing.dataset_version_id = ds_ver.id
                    updated += 1

                if rec.get("shipment_ref") and rec.get("inbound_qty") is not None:
                    ib_stmt = pg_insert(InboundShipment).values(
                        sku_id=rec["sku_id"],
                        warehouse_id=rec["warehouse_id"],
                        shipment_ref=rec["shipment_ref"],
                        expected_arrival_date=(
                            date.fromisoformat(rec["expected_arrival_date"])
                            if rec.get("expected_arrival_date")
                            else None
                        ),
                        quantity=rec["inbound_qty"],
                        status=rec.get("inbound_status") or "scheduled",
                        dataset_version_id=ds_ver.id,
                    )
                    ib_stmt = ib_stmt.on_conflict_do_update(
                        constraint="uq_inbound_sku_wh_ref",
                        set_={
                            "expected_arrival_date": ib_stmt.excluded.expected_arrival_date,
                            "quantity": ib_stmt.excluded.quantity,
                            "status": ib_stmt.excluded.status,
                            "dataset_version_id": ds_ver.id,
                        },
                    )
                    db.execute(ib_stmt)
        else:
            for rec in records:
                sale_dt = date.fromisoformat(rec["sale_date"])
                existing = db.scalar(
                    select(DailySale).where(
                        DailySale.sku_id == rec["sku_id"],
                        DailySale.warehouse_id == rec["warehouse_id"],
                        DailySale.sale_date == sale_dt,
                    )
                )
                if existing is None:
                    db.add(
                        DailySale(
                            sku_id=rec["sku_id"],
                            warehouse_id=rec["warehouse_id"],
                            sale_date=sale_dt,
                            units_sold=rec["units_sold"],
                            is_missing=rec["is_missing"],
                            is_stockout_constrained=rec["is_stockout_constrained"],
                            promo_flag=rec["promo_flag"],
                            discount_pct=rec["discount_pct"],
                            holiday_flag=rec["holiday_flag"],
                            unit_price=rec["unit_price"],
                            competitor_price=rec["competitor_price"],
                            web_trend_index=rec["web_trend_index"],
                            macro_index=rec["macro_index"],
                            dataset_version_id=ds_ver.id,
                        )
                    )
                    inserted += 1
                else:
                    existing.units_sold = rec["units_sold"]
                    existing.is_missing = rec["is_missing"]
                    existing.is_stockout_constrained = rec["is_stockout_constrained"]
                    existing.promo_flag = rec["promo_flag"]
                    existing.discount_pct = rec["discount_pct"]
                    existing.holiday_flag = rec["holiday_flag"]
                    existing.unit_price = rec["unit_price"]
                    existing.competitor_price = rec["competitor_price"]
                    existing.web_trend_index = rec["web_trend_index"]
                    existing.macro_index = rec["macro_index"]
                    existing.dataset_version_id = ds_ver.id
                    updated += 1

        imp.status = "completed"
        imp.inserted_rows = inserted
        imp.updated_rows = updated
        imp.dataset_version_id = ds_ver.id
        if idempotency_key:
            imp.idempotency_key = idempotency_key
        imp.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(imp)
        return imp
    except Exception:
        db.rollback()
        imp_fail = db.scalar(select(ImportHistory).where(ImportHistory.id == import_id))
        if imp_fail is not None:
            imp_fail.status = "failed"
            db.commit()
        raise
