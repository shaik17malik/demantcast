"""Initial DemandCast schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-10
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('admin', 'planner')", name="ck_users_role"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "skus",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("unit_of_measure", sa.String(length=32), nullable=False, server_default="units"),
        sa.Column("unit_cost", sa.Float(), nullable=False),
        sa.Column("selling_price", sa.Float(), nullable=False),
        sa.Column("safety_stock_days", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("excess_days_threshold", sa.Integer(), nullable=False, server_default="45"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_skus_sku_code", "skus", ["sku_code"], unique=True)
    op.create_index("ix_skus_category", "skus", ["category"], unique=False)

    op.create_table(
        "warehouses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("region", sa.String(length=80), nullable=False),
        sa.Column("default_lead_time_days", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_warehouses_code", "warehouses", ["code"], unique=True)

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_tag", sa.String(length=64), nullable=False, unique=True),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("date_from", sa.Date(), nullable=True),
        sa.Column("date_to", sa.Date(), nullable=True),
        sa.Column("checksum", sa.String(length=64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "import_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("import_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valid_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("inserted_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors_json", sa.JSON(), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("preview_payload_json", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.Column("uploaded_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "daily_sales",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sale_date", sa.Date(), nullable=False),
        sa.Column("units_sold", sa.Float(), nullable=True),
        sa.Column("is_missing", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_stockout_constrained", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("promo_flag", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("discount_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("holiday_flag", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("unit_price", sa.Float(), nullable=True),
        sa.Column("competitor_price", sa.Float(), nullable=True),
        sa.Column("web_trend_index", sa.Float(), nullable=True),
        sa.Column("macro_index", sa.Float(), nullable=True),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.UniqueConstraint("sku_id", "warehouse_id", "sale_date", name="uq_daily_sales_sku_wh_date"),
        sa.CheckConstraint("units_sold IS NULL OR units_sold >= 0", name="ck_daily_sales_nonneg"),
    )
    op.create_index("ix_daily_sales_sku_id", "daily_sales", ["sku_id"])
    op.create_index("ix_daily_sales_warehouse_id", "daily_sales", ["warehouse_id"])
    op.create_index("ix_daily_sales_sale_date", "daily_sales", ["sale_date"])
    op.create_index("ix_daily_sales_lookup", "daily_sales", ["sku_id", "warehouse_id", "sale_date"])

    op.create_table(
        "inventory_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("on_hand_qty", sa.Float(), nullable=True),
        sa.Column("allocated_qty", sa.Float(), nullable=False, server_default="0"),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("safety_stock_qty", sa.Float(), nullable=True),
        sa.Column("reorder_point_qty", sa.Float(), nullable=True),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.UniqueConstraint("sku_id", "warehouse_id", "snapshot_date", name="uq_inv_snapshot_sku_wh_date"),
    )
    op.create_index("ix_inv_snapshot_lookup", "inventory_snapshots", ["sku_id", "warehouse_id", "snapshot_date"])

    op.create_table(
        "inbound_shipments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("shipment_ref", sa.String(length=64), nullable=False),
        sa.Column("expected_arrival_date", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="scheduled"),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.UniqueConstraint("sku_id", "warehouse_id", "shipment_ref", name="uq_inbound_sku_wh_ref"),
    )
    op.create_index("ix_inbound_lookup", "inbound_shipments", ["sku_id", "warehouse_id", "expected_arrival_date"])

    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("dedup_key", sa.String(length=128), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_jobs_status",
        ),
    )
    op.create_index("ix_jobs_job_type", "jobs", ["job_type"])
    op.create_index("ix_jobs_status", "jobs", ["status"])
    op.create_index(
        "ix_jobs_active_dedup",
        "jobs",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running') AND dedup_key IS NOT NULL"),
    )

    op.create_table(
        "model_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("model_name", sa.String(length=40), nullable=False),
        sa.Column("version_tag", sa.String(length=80), nullable=False, unique=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_baseline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.Column("training_config_json", sa.JSON(), nullable=False),
        sa.Column("cutoff_date", sa.Date(), nullable=True),
        sa.Column("horizons_json", sa.JSON(), nullable=False),
        sa.Column("artifact_path", sa.String(length=500), nullable=True),
        sa.Column("artifact_checksum", sa.String(length=64), nullable=True),
        sa.Column("explainability_method", sa.String(length=64), nullable=True),
        sa.Column("global_drivers_json", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('training', 'validated', 'active', 'failed', 'retired', 'blocked')",
            name="ck_model_versions_status",
        ),
    )
    op.create_index("ix_model_versions_model_name", "model_versions", ["model_name"])
    op.create_index("ix_model_versions_status", "model_versions", ["status"])

    op.create_table(
        "model_metrics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("model_version_id", sa.Integer(), sa.ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("eval_start_date", sa.Date(), nullable=False),
        sa.Column("eval_end_date", sa.Date(), nullable=False),
        sa.Column("n_series", sa.Integer(), nullable=False),
        sa.Column("n_points", sa.Integer(), nullable=False),
        sa.Column("mae", sa.Float(), nullable=True),
        sa.Column("rmse", sa.Float(), nullable=True),
        sa.Column("wmape", sa.Float(), nullable=True),
        sa.Column("wmape_available", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("baseline_wmape", sa.Float(), nullable=True),
        sa.Column("relative_wmape_change_pct", sa.Float(), nullable=True),
        sa.Column("meets_target_band", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("model_version_id", "horizon_days", name="uq_model_metric_horizon"),
    )
    op.create_index("ix_model_metrics_model_version_id", "model_metrics", ["model_version_id"])

    op.create_table(
        "forecast_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("model_version_id", sa.Integer(), sa.ForeignKey("model_versions.id"), nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id"), nullable=True),
        sa.Column("cutoff_date", sa.Date(), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('running', 'published', 'failed')", name="ck_forecast_run_status"),
    )
    op.create_index("ix_forecast_runs_cutoff_date", "forecast_runs", ["cutoff_date"])
    op.create_index("ix_forecast_runs_status", "forecast_runs", ["status"])

    op.create_table(
        "forecast_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("forecast_run_id", sa.Integer(), sa.ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sku_id", sa.Integer(), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("horizon_step", sa.Integer(), nullable=False),
        sa.Column("point_forecast", sa.Float(), nullable=False),
        sa.Column("p10", sa.Float(), nullable=True),
        sa.Column("p50", sa.Float(), nullable=True),
        sa.Column("p90", sa.Float(), nullable=True),
        sa.Column("has_uncertainty", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("drivers_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "forecast_run_id", "sku_id", "warehouse_id", "forecast_date",
            name="uq_forecast_res_run_sku_wh_dt",
        ),
        sa.CheckConstraint("point_forecast >= 0", name="ck_forecast_point_nonneg"),
    )
    op.create_index("ix_forecast_res_lookup", "forecast_results", ["forecast_run_id", "sku_id", "warehouse_id", "forecast_date"])

    op.create_table(
        "monitoring_alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("alert_type", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("model_version_id", sa.Integer(), sa.ForeignKey("model_versions.id"), nullable=True),
        sa.Column("metric_name", sa.String(length=64), nullable=False),
        sa.Column("metric_value", sa.Float(), nullable=True),
        sa.Column("threshold_value", sa.Float(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "retraining_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("wmape_threshold", sa.Float(), nullable=False, server_default="0.22"),
        sa.Column("drift_z_threshold", sa.Float(), nullable=False, server_default="2.5"),
        sa.Column("cooldown_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("auto_retrain_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("retraining_policies")
    op.drop_table("monitoring_alerts")
    op.drop_index("ix_forecast_res_lookup", table_name="forecast_results")
    op.drop_table("forecast_results")
    op.drop_index("ix_forecast_runs_status", table_name="forecast_runs")
    op.drop_index("ix_forecast_runs_cutoff_date", table_name="forecast_runs")
    op.drop_table("forecast_runs")
    op.drop_index("ix_model_metrics_model_version_id", table_name="model_metrics")
    op.drop_table("model_metrics")
    op.drop_index("ix_model_versions_status", table_name="model_versions")
    op.drop_index("ix_model_versions_model_name", table_name="model_versions")
    op.drop_table("model_versions")
    op.drop_index("ix_jobs_active_dedup", table_name="jobs")
    op.drop_index("ix_jobs_status", table_name="jobs")
    op.drop_index("ix_jobs_job_type", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("ix_inbound_lookup", table_name="inbound_shipments")
    op.drop_table("inbound_shipments")
    op.drop_index("ix_inv_snapshot_lookup", table_name="inventory_snapshots")
    op.drop_table("inventory_snapshots")
    op.drop_index("ix_daily_sales_lookup", table_name="daily_sales")
    op.drop_index("ix_daily_sales_sale_date", table_name="daily_sales")
    op.drop_index("ix_daily_sales_warehouse_id", table_name="daily_sales")
    op.drop_index("ix_daily_sales_sku_id", table_name="daily_sales")
    op.drop_table("daily_sales")
    op.drop_table("import_history")
    op.drop_table("dataset_versions")
    op.drop_index("ix_warehouses_code", table_name="warehouses")
    op.drop_table("warehouses")
    op.drop_index("ix_skus_category", table_name="skus")
    op.drop_index("ix_skus_sku_code", table_name="skus")
    op.drop_table("skus")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
