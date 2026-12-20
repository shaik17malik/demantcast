from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory, reset_engine
from app.main import create_app
from app.pg_runner import LocalPostgresManager
from app.seed import seed_database
from app.worker import run_worker_once


@pytest.fixture(scope="module")
def test_client():
    tmp_dir = Path(tempfile.mkdtemp(prefix="demandcast_test_"))
    pg_dir = tmp_dir / "pg"
    art_dir = tmp_dir / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)

    pg = LocalPostgresManager(pg_dir)
    uri = pg.start()
    settings = get_settings()
    orig_artifact_dir = settings.artifact_dir
    orig_embedded = settings.enable_embedded_worker
    orig_pgserver = settings.use_pgserver

    settings.artifact_dir = str(art_dir)
    settings.enable_embedded_worker = False
    settings.use_pgserver = False

    reset_engine(uri)
    Base.metadata.create_all(bind=get_engine())
    sf = get_session_factory()
    with sf() as db:
        from app.ml.pipeline import run_forecast_job, train_and_evaluate_models
        seed_database(db, train_models=False)
        train_and_evaluate_models(db, model_names=["sarima", "xgboost"], activate_best_if_none=True)
        run_forecast_job(db, horizon_days=14)

    app = create_app()
    with TestClient(app) as client:
        yield client

    settings.artifact_dir = orig_artifact_dir
    settings.enable_embedded_worker = orig_embedded
    settings.use_pgserver = orig_pgserver
    reset_engine(None)
    pg.stop()
    shutil.rmtree(tmp_dir, ignore_errors=True)


def _auth_header(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_and_auth_rbac(test_client: TestClient):
    assert test_client.get("/health").status_code == 200
    assert test_client.get("/ready").status_code == 200

    # Unauthenticated protected endpoint returns 401
    assert test_client.get("/api/overview").status_code == 401

    planner_headers = _auth_header(test_client, "planner@demandcast.local", "PlannerDemo!2026")
    admin_headers = _auth_header(test_client, "admin@demandcast.local", "AdminDemo!2026")

    # Planner cannot access admin-only training or policy updates
    r_forbid = test_client.post("/api/models/train", json={"model_names": ["xgboost"]}, headers=planner_headers)
    assert r_forbid.status_code == 403

    r_pol_forbid = test_client.patch(
        "/api/monitoring/policy",
        json={"wmape_threshold": 0.25, "drift_z_threshold": 2.5, "cooldown_hours": 12, "auto_retrain_enabled": True},
        headers=planner_headers,
    )
    assert r_pol_forbid.status_code == 403

    # Admin can update policy
    r_pol_ok = test_client.patch(
        "/api/monitoring/policy",
        json={"wmape_threshold": 0.25, "drift_z_threshold": 2.5, "cooldown_hours": 12, "auto_retrain_enabled": True},
        headers=admin_headers,
    )
    assert r_pol_ok.status_code == 200
    assert r_pol_ok.json()["cooldown_hours"] == 12


def test_overview_explorer_and_inventory_risks(test_client: TestClient):
    planner_headers = _auth_header(test_client, "planner@demandcast.local", "PlannerDemo!2026")

    filters = test_client.get("/api/filters", headers=planner_headers).json()
    assert len(filters["skus"]) >= 6
    assert len(filters["warehouses"]) >= 2

    ov = test_client.get("/api/overview?horizon_days=14", headers=planner_headers)
    assert ov.status_code == 200
    ov_data = ov.json()
    assert len(ov_data["kpis"]) == 4
    assert ov_data["active_model_version"] is not None
    assert len(ov_data["chart_series"]) > 20

    sku_id = filters["skus"][0]["id"]
    wh_id = filters["warehouses"][0]["id"]
    exp = test_client.get(
        f"/api/forecasts/explorer?sku_id={sku_id}&warehouse_id={wh_id}&horizon_days=14",
        headers=planner_headers,
    )
    assert exp.status_code == 200
    exp_data = exp.json()
    assert exp_data["total_forecast_demand"] > 0
    assert any(r["is_forecast"] for r in exp_data["rows"])

    # Inventory risks include shortage, excess, and insufficient_data (SKU-104 WH-WEST)
    risks = test_client.get("/api/inventory/risks?horizon_days=14", headers=planner_headers).json()
    statuses = {item["risk_status"] for item in risks["items"]}
    assert "shortage" in statuses
    assert "insufficient_data" in statuses

    insuff_list = [i for i in risks["items"] if i["risk_status"] == "insufficient_data"]
    assert len(insuff_list) >= 2
    sku104_insuff = [i for i in insuff_list if i["sku_code"] == "SKU-104"][0]
    assert sku104_insuff["suggested_reorder_qty"] is None
    assert "on_hand_qty" in sku104_insuff["missing_inputs"]
    insuff = sku104_insuff

    detail = test_client.get(
        f"/api/inventory/risks/{insuff['sku_id']}/{insuff['warehouse_id']}?horizon_days=14",
        headers=planner_headers,
    ).json()
    assert detail["recommendation_status"] == "withheld_insufficient_data"


def test_csv_import_validation_and_idempotency(test_client: TestClient):
    planner_headers = _auth_header(test_client, "planner@demandcast.local", "PlannerDemo!2026")

    csv_content = (
        "sku_code,warehouse_code,sale_date,units_sold,is_missing,is_stockout_constrained,promo_flag,discount_pct,holiday_flag\n"
        "SKU-101,WH-EAST,2026-12-10,61.5,false,false,true,10,false\n"
        "BAD-SKU,WH-EAST,2026-12-10,12,false,false,false,0,false\n"
        "SKU-101,WH-EAST,bad-date,-5,false,false,false,0,false\n"
    )
    prev = test_client.post(
        "/api/imports/preview",
        data={"import_type": "daily_sales"},
        files={"file": ("sales_update.csv", csv_content.encode("utf-8"), "text/csv")},
        headers=planner_headers,
    )
    assert prev.status_code == 200, prev.text
    p_data = prev.json()
    assert p_data["total_rows"] == 3
    assert p_data["valid_rows"] == 1
    assert p_data["error_rows"] == 2
    assert p_data["can_confirm"] is True
    assert all("correction" in e and e["correction"] for e in p_data["errors"])

    conf1 = test_client.post(
        "/api/imports/confirm",
        json={"import_id": p_data["import_id"], "idempotency_key": "idem-csv-1"},
        headers=planner_headers,
    )
    assert conf1.status_code == 200
    assert conf1.json()["status"] == "committed"
    assert conf1.json()["inserted_rows"] == 1

    # Repeated confirm with same idempotency_key returns same record without duplicate inserts
    conf2 = test_client.post(
        "/api/imports/confirm",
        json={"import_id": p_data["import_id"], "idempotency_key": "idem-csv-1"},
        headers=planner_headers,
    )
    assert conf2.status_code == 200
    assert conf2.json()["id"] == conf1.json()["id"]


def test_job_deduplication_and_worker_execution(test_client: TestClient):
    planner_headers = _auth_header(test_client, "planner@demandcast.local", "PlannerDemo!2026")

    j1 = test_client.post("/api/forecasts/trigger", json={"horizon_days": 7}, headers=planner_headers)
    j2 = test_client.post("/api/forecasts/trigger", json={"horizon_days": 7}, headers=planner_headers)
    assert j1.status_code == 202
    assert j2.status_code == 202
    # Active deduplication returns identical job id
    assert j1.json()["id"] == j2.json()["id"]

    # Process the queued job via worker
    processed = run_worker_once()
    assert processed is True

    j_done = test_client.get(f"/api/jobs/{j1.json()['id']}", headers=planner_headers).json()
    assert j_done["status"] == "completed"
    assert j_done["result_json"]["horizon_days"] == 7


def test_monitoring_evaluation_and_cooldown(test_client: TestClient):
    admin_headers = _auth_header(test_client, "admin@demandcast.local", "AdminDemo!2026")
    # Set very strict WMAPE threshold to force alert + auto retrain trigger
    r_pol = test_client.patch(
        "/api/monitoring/policy",
        json={"wmape_threshold": 0.01, "drift_z_threshold": 2.5, "cooldown_hours": 24, "auto_retrain_enabled": True},
        headers=admin_headers,
    )
    assert r_pol.status_code == 200
    eval1 = test_client.post("/api/monitoring/evaluate", headers=admin_headers).json()
    assert eval1["alerts_created"] >= 1
    assert eval1["retrain_triggered"] is True

    # Second immediate evaluation respects cooldown
    eval2 = test_client.post("/api/monitoring/evaluate", headers=admin_headers).json()
    assert eval2["retrain_triggered"] is False
    assert eval2["cooldown_blocked"] is True
