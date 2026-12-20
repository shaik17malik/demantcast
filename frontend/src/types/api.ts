export type UserRole = 'admin' | 'analyst' | 'viewer'

export interface User {
  id: number
  email: string
  full_name: string
  role: UserRole
}

export interface LoginResponse {
  access_token: string
  token_type: string
  expires_at: string
  user: User
}

export interface SkuOption {
  id: number
  sku_code: string
  name: string
  category: string
  unit_of_measure: string
  unit_cost: number
  selling_price: number
}

export interface WarehouseOption {
  id: number
  code: string
  name: string
  region: string
  default_lead_time_days: number | null
}

export interface FilterOptionsResponse {
  skus: SkuOption[]
  warehouses: WarehouseOption[]
  min_date: string | null
  max_date: string | null
  latest_cutoff_date: string | null
  horizons: number[]
}

export interface KpiMetric {
  label: string
  value: string
  unit: string | null
  as_of: string
  subtext: string | null
}

export interface OverviewChartPoint {
  date: string
  actual_units: number | null
  forecast_units: number | null
  p10: number | null
  p50: number | null
  p90: number | null
  is_forecast: boolean
  is_missing_actual: boolean
  is_stockout_constrained: boolean
}

export type RiskStatus = 'shortage' | 'watch' | 'healthy' | 'excess' | 'insufficient_data'

export interface RiskSummaryItem {
  sku_id: number
  sku_code: string
  sku_name: string
  warehouse_id: number
  warehouse_code: string
  warehouse_name: string
  on_hand_qty: number | null
  inbound_qty: number
  next_inbound_date: string | null
  lead_time_days: number | null
  expected_demand_horizon: number
  earliest_stockout_date: string | null
  days_until_stockout: number | null
  days_of_supply: number | null
  risk_status: RiskStatus
  urgency_score: number
  missing_inputs: string[]
  suggested_reorder_qty: number | null
  unit_of_measure: string
}

export interface OverviewResponse {
  kpis: KpiMetric[]
  chart_series: OverviewChartPoint[]
  forecast_start_date: string | null
  active_model_version: string | null
  active_model_name: string | null
  has_uncertainty: boolean
  unit_of_measure: string
  risks: RiskSummaryItem[]
  last_forecast_run_at: string | null
  data_cutoff_date: string | null
}

export interface DriverItem {
  feature: string
  label: string
  importance: number
  direction: 'positive' | 'negative' | 'neutral'
  description: string
}

export interface ForecastTableRow {
  date: string
  actual_units: number | null
  point_forecast: number | null
  p10: number | null
  p50: number | null
  p90: number | null
  is_forecast: boolean
  is_missing_actual: boolean
  is_stockout_constrained: boolean
  promo_flag: boolean
  holiday_flag: boolean
}

export interface ForecastExplorerResponse {
  sku: SkuOption
  warehouse: WarehouseOption
  horizon_days: number
  forecast_run_id: number | null
  model_version: string | null
  model_name: string | null
  explainability_method: string | null
  has_uncertainty: boolean
  uncertainty_label: string
  data_cutoff_date: string | null
  forecast_start_date: string | null
  unit_of_measure: string
  total_forecast_demand: number
  drivers: DriverItem[]
  rows: ForecastTableRow[]
}

export interface JobOut {
  id: number
  job_type: string
  status: string
  dedup_key: string | null
  payload_json: Record<string, unknown>
  result_json: Record<string, unknown> | null
  error_message: string | null
  retry_count: number
  created_at: string
  started_at: string | null
  completed_at: string | null
}

export interface DailyInventoryProjection {
  date: string
  starting_stock: number | null
  expected_demand: number
  inbound_arriving: number
  ending_stock: number | null
  safety_stock_target: number | null
  is_stockout: boolean
}

export interface InboundShipmentItem {
  shipment_ref: string
  expected_arrival_date: string | null
  quantity: number
  status: string
}

export interface InventoryRiskDetailResponse {
  summary: RiskSummaryItem
  snapshot_date: string | null
  safety_stock_qty: number | null
  reorder_point_qty: number | null
  excess_threshold_days: number
  calculation_explanation: string
  recommendation_status: 'recommended' | 'none_needed' | 'withheld_insufficient_data'
  daily_projection: DailyInventoryProjection[]
  inbound_shipments: InboundShipmentItem[]
}

export interface InventoryRisksListResponse {
  items: RiskSummaryItem[]
  total: number
  page: number
  page_size: number
  as_of_date: string | null
}

export interface ValidationErrorItem {
  row_number: number
  field: string
  value: string | null
  message: string
  correction: string
}

export interface ImportPreviewResponse {
  import_id: number
  filename: string
  import_type: string
  total_rows: number
  valid_rows: number
  error_rows: number
  errors: ValidationErrorItem[]
  summary: Record<string, unknown>
  can_confirm: boolean
}

export interface ImportHistoryItem {
  id: number
  filename: string
  import_type: string
  status: string
  total_rows: number
  valid_rows: number
  error_rows: number
  inserted_rows: number
  updated_rows: number
  dataset_version_tag: string | null
  uploaded_by_email: string | null
  created_at: string
  completed_at: string | null
  summary_json: Record<string, unknown>
}

export interface ModelMetricOut {
  horizon_days: number
  eval_start_date: string
  eval_end_date: string
  n_series: number
  n_points: number
  mae: number | null
  rmse: number | null
  wmape: number | null
  wmape_available: boolean
  baseline_wmape: number | null
  relative_wmape_change_pct: number | null
  meets_target_band: boolean | null
}

export interface ModelVersionOut {
  id: number
  model_name: string
  version_tag: string
  status: string
  is_baseline: boolean
  cutoff_date: string | null
  horizons_json: number[]
  explainability_method: string | null
  global_drivers_json: DriverItem[]
  notes: string | null
  created_at: string
  validated_at: string | null
  activated_at: string | null
  metrics: ModelMetricOut[]
}

export interface MonitoringAlertOut {
  id: number
  alert_type: string
  severity: string
  model_version_id: number | null
  metric_name: string
  metric_value: number | null
  threshold_value: number | null
  message: string
  status: string
  created_at: string
}

export interface RetrainingPolicyOut {
  wmape_threshold: number
  drift_z_threshold: number
  cooldown_hours: number
  last_triggered_at: string | null
  auto_retrain_enabled: boolean
}

export interface ModelPerformanceResponse {
  models: ModelVersionOut[]
  alerts: MonitoringAlertOut[]
  jobs: JobOut[]
  policy: RetrainingPolicyOut | null
  target_band_description: string
}
