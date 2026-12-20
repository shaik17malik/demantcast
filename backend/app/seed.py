from __future__ import annotations

import logging
import math
import random
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session_factory
from app.ml.pipeline import run_forecast_job, train_and_evaluate_models
from app.models import (
    DailySale,
    DatasetVersion,
    ForecastRun,
    InboundShipment,
    InventorySnapshot,
    ModelVersion,
    RetrainingPolicy,
    Sku,
    User,
    Warehouse,
)
from app.security import hash_password

logger = logging.getLogger(__name__)


def seed_database(db: Session, train_models: bool = True) -> dict:
    """Idempotently populate users, master data, historical sales, inventory, and baseline/ML models."""
    settings = get_settings()

    # 1. Users
    admin = db.scalar(select(User).where(User.email == settings.demo_admin_email))
    if admin is None:
        admin = User(
            email=settings.demo_admin_email,
            full_name="Maya Chen (Admin)",
            hashed_password=hash_password(settings.demo_admin_password),
            role="admin",
            is_active=True,
        )
        db.add(admin)
    else:
        admin.role = "admin"
        admin.is_active = True

    analyst = db.scalar(select(User).where(User.email == settings.demo_analyst_email))
    legacy_planner = None
    if settings.demo_planner_email != settings.demo_analyst_email:
        legacy_planner = db.scalar(select(User).where(User.email == settings.demo_planner_email))

    if analyst is None and legacy_planner is not None:
        # Convert the old Planner demo account without losing its foreign-key history.
        analyst = legacy_planner
        analyst.email = settings.demo_analyst_email
        analyst.full_name = "Liam Patel (Analyst)"
        analyst.hashed_password = hash_password(settings.demo_analyst_password)
        analyst.role = "analyst"
        analyst.is_active = True
    elif analyst is None:
        analyst = User(
            email=settings.demo_analyst_email,
            full_name="Liam Patel (Analyst)",
            hashed_password=hash_password(settings.demo_analyst_password),
            role="analyst",
            is_active=True,
        )
        db.add(analyst)
    else:
        analyst.role = "analyst"
        analyst.is_active = True

    # If both an Analyst and a legacy Planner record exist, retire the old login.
    if legacy_planner is not None and analyst is not legacy_planner:
        legacy_planner.role = "analyst"
        legacy_planner.is_active = False

    viewer = db.scalar(select(User).where(User.email == settings.demo_viewer_email))
    if viewer is None:
        viewer = User(
            email=settings.demo_viewer_email,
            full_name="Ava Morgan (Viewer)",
            hashed_password=hash_password(settings.demo_viewer_password),
            role="viewer",
            is_active=True,
        )
        db.add(viewer)
    else:
        viewer.role = "viewer"
        viewer.is_active = True
    db.flush()

    # 2. Policy
    policy = db.scalar(select(RetrainingPolicy).limit(1))
    if policy is None:
        db.add(
            RetrainingPolicy(
                wmape_threshold=settings.default_wmape_drift_threshold,
                drift_z_threshold=settings.default_drift_z_threshold,
                cooldown_hours=settings.default_retrain_cooldown_hours,
                auto_retrain_enabled=True,
            )
        )

    # 3. SKUs
    sku_specs = [
        ("SKU-101", "AeroPure HEPA Filter Pack", "Home Appliances", "units", 14.5, 34.99, 6, 45, 55.0),
        ("SKU-102", "VoltEdge USB-C GaN 65W", "Electronics", "units", 12.0, 29.99, 5, 40, 72.0),
        ("SKU-103", "NordicBrew Espresso Pods (30ct)", "Beverages", "boxes", 6.2, 18.50, 7, 35, 95.0),
        ("SKU-104", "FlexGrip Ergonomic Desk Mat", "Office", "units", 8.0, 24.00, 5, 50, 38.0),
        ("SKU-105", "HydroLock Insulated Bottle 1L", "Outdoors", "units", 9.5, 27.50, 5, 45, 48.0),
        ("SKU-106", "LumenSmart LED Strip 5m", "Smart Home", "kits", 11.0, 32.00, 6, 45, 44.0),
    ]
    skus: dict[str, Sku] = {}
    for code, name, cat, uom, cost, price, ss_days, ex_days, _base in sku_specs:
        sku = db.scalar(select(Sku).where(Sku.sku_code == code))
        if sku is None:
            sku = Sku(
                sku_code=code,
                name=name,
                category=cat,
                unit_of_measure=uom,
                unit_cost=cost,
                selling_price=price,
                safety_stock_days=ss_days,
                excess_days_threshold=ex_days,
            )
            db.add(sku)
            db.flush()
        skus[code] = sku

    # 4. Warehouses
    wh_specs = [
        ("WH-EAST", "Newark Fulfillment Hub", "US-East", 4),
        ("WH-WEST", "Reno Distribution Center", "US-West", 6),
    ]
    warehouses: dict[str, Warehouse] = {}
    for code, name, region, lt in wh_specs:
        wh = db.scalar(select(Warehouse).where(Warehouse.code == code))
        if wh is None:
            wh = Warehouse(
                code=code,
                name=name,
                region=region,
                default_lead_time_days=lt,
            )
            db.add(wh)
            db.flush()
        warehouses[code] = wh

    # 5. Historical Daily Sales (110 days up to 2026-12-09)
    existing_sales = db.scalar(select(DailySale.id).limit(1))
    end_date = date(2026, 12, 9)
    n_days = 110
    start_date = end_date - timedelta(days=n_days - 1)

    if existing_sales is None:
        dv = DatasetVersion(
            version_tag="seed-v1",
            source_type="seed",
            record_count=len(sku_specs) * len(wh_specs) * n_days,
            date_from=start_date,
            date_to=end_date,
            notes="Initial seeded multi-warehouse retail & fulfillment dataset (110 days).",
            created_by_id=admin.id,
        )
        db.add(dv)
        db.flush()

        rng = random.Random(2026)
        base_map = {s[0]: s[8] for s in sku_specs}
        wh_mult = {"WH-EAST": 1.15, "WH-WEST": 0.85}

        for sku_code, sku in skus.items():
            for wh_code, wh in warehouses.items():
                base = base_map[sku_code] * wh_mult[wh_code]
                for i in range(n_days):
                    d = start_date + timedelta(days=i)
                    dow = d.weekday()
                    # Weekly pattern + mild seasonal wave
                    dow_factor = [0.92, 0.96, 1.00, 1.05, 1.18, 1.28, 1.10][dow]
                    seasonal = 1.0 + 0.12 * math.sin(2.0 * math.pi * i / 45.0)
                    trend = 1.0 + 0.0012 * i

                    # Deterministic promotional windows & holidays
                    promo = (i % 21 in (12, 13, 14)) or (sku_code == "SKU-102" and i in (88, 89, 90))
                    discount = 20.0 if promo else 0.0
                    holiday = (d.month == 11 and d.day in (26, 27, 28)) or (d.month == 10 and d.day == 12)

                    promo_lift = 1.48 if promo else 1.0
                    holiday_lift = 1.38 if holiday else 1.0
                    web_trend = 50.0 + (22.0 if promo else 0.0) + (15.0 if holiday else 0.0) + rng.gauss(0, 3.0)
                    macro_idx = 100.0 + 2.5 * math.sin(i / 20.0)
                    comp_price = round(sku.selling_price * (1.03 + rng.uniform(-0.04, 0.06)), 2)
                    unit_price = round(sku.selling_price * (1.0 - discount / 100.0), 2)

                    true_demand = base * dow_factor * seasonal * trend * promo_lift * holiday_lift
                    true_demand = max(2.0, true_demand + rng.gauss(0, base * 0.05))

                    is_missing = (sku_code == "SKU-104" and wh_code == "WH-WEST" and i in (44, 45))
                    is_stockout = (sku_code == "SKU-101" and wh_code == "WH-EAST" and i in (62, 63, 64))

                    if is_missing:
                        units = None
                    elif is_stockout:
                        units = round(true_demand * 0.35, 1)
                    else:
                        units = round(true_demand, 1)

                    db.add(
                        DailySale(
                            sku_id=sku.id,
                            warehouse_id=wh.id,
                            sale_date=d,
                            units_sold=units,
                            is_missing=is_missing,
                            is_stockout_constrained=is_stockout,
                            promo_flag=promo,
                            discount_pct=discount,
                            holiday_flag=holiday,
                            unit_price=unit_price,
                            competitor_price=comp_price,
                            web_trend_index=round(web_trend, 2),
                            macro_index=round(macro_idx, 2),
                            dataset_version_id=dv.id,
                        )
                    )
        db.flush()

        # 6. Inventory Snapshots covering shortage, watch, healthy, excess, and insufficient_data
        snapshot_configs = {
            ("SKU-101", "WH-EAST"): (180.0, 20.0, 4, None, None),     # shortage within ~3d
            ("SKU-102", "WH-EAST"): (310.0, 15.0, 4, None, None),     # watch / tight
            ("SKU-103", "WH-EAST"): (1500.0, 30.0, 4, None, None),    # healthy
            ("SKU-104", "WH-EAST"): (3200.0, 10.0, 4, None, None),    # excess (>45d)
            ("SKU-105", "WH-EAST"): (90.0, 10.0, 4, None, None),      # shortage
            ("SKU-106", "WH-EAST"): (720.0, 20.0, 4, None, None),     # healthy
            ("SKU-101", "WH-WEST"): (520.0, 15.0, 6, None, None),     # watch
            ("SKU-102", "WH-WEST"): (1150.0, 25.0, 6, None, None),    # healthy
            ("SKU-103", "WH-WEST"): (280.0, 20.0, 6, None, None),     # shortage
            ("SKU-104", "WH-WEST"): (None, 0.0, 6, None, None),       # insufficient_data (missing on_hand_qty)
            ("SKU-105", "WH-WEST"): (2400.0, 10.0, 6, None, None),    # excess
            ("SKU-106", "WH-WEST"): (650.0, 15.0, 6, None, None),     # healthy
        }
        for (sc, wc), (oh, alloc, lt, ss, rop) in snapshot_configs.items():
            db.add(
                InventorySnapshot(
                    sku_id=skus[sc].id,
                    warehouse_id=warehouses[wc].id,
                    snapshot_date=end_date,
                    on_hand_qty=oh,
                    allocated_qty=alloc,
                    lead_time_days=lt,
                    safety_stock_qty=ss,
                    reorder_point_qty=rop,
                    dataset_version_id=dv.id,
                )
            )

        # 7. Inbound Shipments
        inbound_specs = [
            ("SKU-101", "WH-EAST", "PO-2026-4101", end_date + timedelta(days=6), 400.0, "scheduled"),
            ("SKU-102", "WH-EAST", "PO-2026-4102", end_date + timedelta(days=4), 600.0, "scheduled"),
            ("SKU-103", "WH-WEST", "PO-2026-4103", None, 500.0, "delayed"),
            ("SKU-106", "WH-EAST", "PO-2026-4104", end_date + timedelta(days=3), 350.0, "scheduled"),
        ]
        for sc, wc, ref, arr, qty, status_val in inbound_specs:
            db.add(
                InboundShipment(
                    sku_id=skus[sc].id,
                    warehouse_id=warehouses[wc].id,
                    shipment_ref=ref,
                    expected_arrival_date=arr,
                    quantity=qty,
                    status=status_val,
                    dataset_version_id=dv.id,
                )
            )
        db.commit()

    # 8. Train Models & Publish Initial Forecast if missing
    if train_models:
        existing_model = db.scalar(select(ModelVersion.id).limit(1))
        if existing_model is None:
            logger.info("Training baseline and ML/TFT models on seeded dataset...")
            train_and_evaluate_models(
                db,
                model_names=["seasonal_naive", "sarima", "xgboost", "lstm", "tft"],
                activate_best_if_none=True,
            )

        existing_run = db.scalar(
            select(ForecastRun.id).where(ForecastRun.status == "published").limit(1)
        )
        if existing_run is None:
            logger.info("Publishing initial 14-day forecast run...")
            run_forecast_job(db, horizon_days=14, created_by_id=admin.id)

    return {
        "status": "seeded",
        "skus": len(skus),
        "warehouses": len(warehouses),
        "cutoff_date": end_date.isoformat(),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    settings = get_settings()
    pg = None
    if settings.use_pgserver:
        from app.pg_runner import LocalPostgresManager
        pg = LocalPostgresManager(settings.postgres_data_dir)
        uri = pg.start()
        from app.db import Base, get_engine, reset_engine
        reset_engine(uri)
        Base.metadata.create_all(bind=get_engine())

    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            res = seed_database(db, train_models=True)
            logger.info("Seed complete: %s", res)
    finally:
        if pg is not None:
            pg.stop()


if __name__ == "__main__":
    main()
