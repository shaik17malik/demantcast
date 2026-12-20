from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: Literal["admin", "analyst", "viewer"]


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=255)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserOut


class SkuOption(BaseModel):
    id: int
    sku_code: str
    name: str
    category: str
    unit_of_measure: str
    unit_cost: float
    selling_price: float


class WarehouseOption(BaseModel):
    id: int
    code: str
    name: str
    region: str
    default_lead_time_days: int | None


class FilterOptionsResponse(BaseModel):
    skus: list[SkuOption]
    warehouses: list[WarehouseOption]
    min_date: date | None
    max_date: date | None
    latest_cutoff_date: date | None
    horizons: list[int] = [7, 14, 28]


class KpiMetric(BaseModel):
    label: str
    value: str
    unit: str | None = None
    as_of: str
    subtext: str | None = None


class OverviewChartPoint(BaseModel):
    date: date
    actual_units: float | None = None
    forecast_units: float | None = None
    p10: float | None = None
    p50: float | None = None
    p90: float | None = None
    is_forecast: bool = False
    is_missing_actual: bool = False
    is_stockout_constrained: bool = False


class RiskSummaryItem(BaseModel):
    sku_id: int
    sku_code: str
    sku_name: str
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    on_hand_qty: float | None
    inbound_qty: float
    next_inbound_date: date | None
    lead_time_days: int | None
    expected_demand_horizon: float
    earliest_stockout_date: date | None
    days_until_stockout: int | None
    days_of_supply: float | None
    risk_status: Literal["shortage", "watch", "healthy", "excess", "insufficient_data"]
    urgency_score: float
    missing_inputs: list[str]
    suggested_reorder_qty: float | None
    unit_of_measure: str


class OverviewResponse(BaseModel):
    kpis: list[KpiMetric]
    chart_series: list[OverviewChartPoint]
    forecast_start_date: date | None
    active_model_version: str | None
    active_model_name: str | None
    has_uncertainty: bool
    unit_of_measure: str
    risks: list[RiskSummaryItem]
    last_forecast_run_at: datetime | None
    data_cutoff_date: date | None


class DriverItem(BaseModel):
    feature: str
    label: str
    importance: float
    direction: Literal["positive", "negative", "neutral"]
    description: str


class ForecastTableRow(BaseModel):
    date: date
    actual_units: float | None
    point_forecast: float | None
    p10: float | None
    p50: float | None
    p90: float | None
    is_forecast: bool
    is_missing_actual: bool = False
    is_stockout_constrained: bool = False
    promo_flag: bool = False
    holiday_flag: bool = False


class ForecastExplorerResponse(BaseModel):
    sku: SkuOption
    warehouse: WarehouseOption
    horizon_days: int
    forecast_run_id: int | None
    model_version: str | None
    model_name: str | None
    explainability_method: str | None
    has_uncertainty: bool
    uncertainty_label: str
    data_cutoff_date: date | None
    forecast_start_date: date | None
    unit_of_measure: str
    total_forecast_demand: float
    drivers: list[DriverItem]
    rows: list[ForecastTableRow]


class TriggerForecastRequest(BaseModel):
    horizon_days: Literal[7, 14, 28] = 14
    model_version_id: int | None = None
    idempotency_key: str | None = None


class JobOut(BaseModel):
    id: int
    job_type: str
    status: str
    dedup_key: str | None
    payload_json: dict
    result_json: dict | None
    error_message: str | None
    retry_count: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class DailyInventoryProjection(BaseModel):
    date: date
    starting_stock: float | None
    expected_demand: float
    inbound_arriving: float
    ending_stock: float | None
    safety_stock_target: float | None
    is_stockout: bool


class InventoryRiskDetailResponse(BaseModel):
    summary: RiskSummaryItem
    snapshot_date: date | None
    safety_stock_qty: float | None
    reorder_point_qty: float | None
    excess_threshold_days: int
    calculation_explanation: str
    recommendation_status: Literal["recommended", "none_needed", "withheld_insufficient_data"]
    daily_projection: list[DailyInventoryProjection]
    inbound_shipments: list[dict]


class InventoryRisksListResponse(BaseModel):
    items: list[RiskSummaryItem]
    total: int
    page: int
    page_size: int
    as_of_date: date | None


class ValidationErrorItem(BaseModel):
    row_number: int
    field: str
    value: str | None
    message: str
    correction: str


class ImportPreviewResponse(BaseModel):
    import_id: int
    filename: str
    import_type: str
    total_rows: int
    valid_rows: int
    error_rows: int
    errors: list[ValidationErrorItem]
    summary: dict
    can_confirm: bool


class ImportConfirmRequest(BaseModel):
    import_id: int
    idempotency_key: str | None = None


class ImportHistoryItem(BaseModel):
    id: int
    filename: str
    import_type: str
    status: str
    total_rows: int
    valid_rows: int
    error_rows: int
    inserted_rows: int
    updated_rows: int
    dataset_version_tag: str | None
    uploaded_by_email: str | None
    created_at: datetime
    completed_at: datetime | None
    summary_json: dict


class ModelMetricOut(BaseModel):
    horizon_days: int
    eval_start_date: date
    eval_end_date: date
    n_series: int
    n_points: int
    mae: float | None
    rmse: float | None
    wmape: float | None
    wmape_available: bool
    baseline_wmape: float | None
    relative_wmape_change_pct: float | None
    meets_target_band: bool | None


class ModelVersionOut(BaseModel):
    id: int
    model_name: str
    version_tag: str
    status: str
    is_baseline: bool
    cutoff_date: date | None
    horizons_json: list[int]
    explainability_method: str | None
    global_drivers_json: list[dict]
    notes: str | None
    created_at: datetime
    validated_at: datetime | None
    activated_at: datetime | None
    metrics: list[ModelMetricOut]


class MonitoringAlertOut(BaseModel):
    id: int
    alert_type: str
    severity: str
    model_version_id: int | None
    metric_name: str
    metric_value: float | None
    threshold_value: float | None
    message: str
    status: str
    created_at: datetime


class RetrainingPolicyOut(BaseModel):
    wmape_threshold: float
    drift_z_threshold: float
    cooldown_hours: int
    last_triggered_at: datetime | None
    auto_retrain_enabled: bool


class ModelPerformanceResponse(BaseModel):
    models: list[ModelVersionOut]
    alerts: list[MonitoringAlertOut]
    jobs: list[JobOut]
    policy: RetrainingPolicyOut | None
    target_band_description: str = "15–20% WMAPE reduction vs. statistical baseline (SARIMA)"


class TrainModelsRequest(BaseModel):
    model_names: list[Literal["seasonal_naive", "sarima", "xgboost", "lstm", "tft"]] = [
        "seasonal_naive",
        "sarima",
        "xgboost",
        "lstm",
        "tft",
    ]
    idempotency_key: str | None = None
