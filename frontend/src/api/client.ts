import type {
  FilterOptionsResponse,
  ForecastExplorerResponse,
  ImportHistoryItem,
  ImportPreviewResponse,
  InventoryRiskDetailResponse,
  InventoryRisksListResponse,
  JobOut,
  LoginResponse,
  ModelPerformanceResponse,
  ModelVersionOut,
  OverviewResponse,
  RetrainingPolicyOut,
  User,
} from '../types/api'

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')
const TOKEN_KEY = 'demandcast_token'

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken()
  const headers = new Headers(init.headers)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  if (!(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  })

  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`
    try {
      const data = await resp.json()
      if (typeof data?.detail === 'string') {
        msg = data.detail
      } else if (data?.detail?.message) {
        msg = data.detail.message
      }
    } catch {
      // ignore non-json error
    }
    if (resp.status === 401) {
      setStoredToken(null)
    }
    throw new ApiError(resp.status, msg)
  }

  return (await resp.json()) as T
}

export const api = {
  login: (email: string, password: string) =>
    request<LoginResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  me: () => request<User>('/api/auth/me'),

  getFilters: () => request<FilterOptionsResponse>('/api/filters'),

  getOverview: (params: { horizon_days?: number; sku_id?: number | null; warehouse_id?: number | null }) => {
    const qs = new URLSearchParams()
    if (params.horizon_days) qs.set('horizon_days', String(params.horizon_days))
    if (params.sku_id) qs.set('sku_id', String(params.sku_id))
    if (params.warehouse_id) qs.set('warehouse_id', String(params.warehouse_id))
    return request<OverviewResponse>(`/api/overview?${qs.toString()}`)
  },

  getForecastExplorer: (skuId: number, warehouseId: number, horizonDays: number) =>
    request<ForecastExplorerResponse>(
      `/api/forecasts/explorer?sku_id=${skuId}&warehouse_id=${warehouseId}&horizon_days=${horizonDays}`
    ),

  triggerForecast: (horizonDays: number, modelVersionId?: number | null) =>
    request<JobOut>('/api/forecasts/trigger', {
      method: 'POST',
      body: JSON.stringify({
        horizon_days: horizonDays,
        model_version_id: modelVersionId ?? null,
      }),
    }),

  getJob: (jobId: number) => request<JobOut>(`/api/jobs/${jobId}`),

  getInventoryRisks: (params: {
    horizon_days?: number
    sku_id?: number | null
    warehouse_id?: number | null
    risk_status?: string
    search?: string
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.horizon_days) qs.set('horizon_days', String(params.horizon_days))
    if (params.sku_id) qs.set('sku_id', String(params.sku_id))
    if (params.warehouse_id) qs.set('warehouse_id', String(params.warehouse_id))
    if (params.risk_status) qs.set('risk_status', params.risk_status)
    if (params.search) qs.set('search', params.search)
    if (params.page) qs.set('page', String(params.page))
    if (params.page_size) qs.set('page_size', String(params.page_size))
    return request<InventoryRisksListResponse>(`/api/inventory/risks?${qs.toString()}`)
  },

  getInventoryRiskDetail: (skuId: number, warehouseId: number, horizonDays = 14) =>
    request<InventoryRiskDetailResponse>(
      `/api/inventory/risks/${skuId}/${warehouseId}?horizon_days=${horizonDays}`
    ),

  previewCsvImport: (file: File, importType: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('import_type', importType)
    return request<ImportPreviewResponse>('/api/imports/preview', {
      method: 'POST',
      body: fd,
    })
  },

  confirmCsvImport: (importId: number, idempotencyKey?: string) =>
    request<ImportHistoryItem>('/api/imports/confirm', {
      method: 'POST',
      body: JSON.stringify({ import_id: importId, idempotency_key: idempotencyKey }),
    }),

  getImportHistory: () => request<ImportHistoryItem[]>('/api/imports/history'),

  downloadTemplate: async (importType: string) => {
    const token = getStoredToken()
    const resp = await fetch(`${API_BASE}/api/imports/template/${importType}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!resp.ok) throw new Error('Failed to download template')
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${importType}_template.csv`
    a.click()
    URL.revokeObjectURL(url)
  },

  getModelPerformance: () => request<ModelPerformanceResponse>('/api/models/performance'),

  trainModels: (modelNames: string[]) =>
    request<JobOut>('/api/models/train', {
      method: 'POST',
      body: JSON.stringify({ model_names: modelNames }),
    }),

  activateModel: (modelId: number) =>
    request<ModelVersionOut>(`/api/models/${modelId}/activate`, {
      method: 'POST',
    }),

  evaluateMonitoring: () =>
    request<Record<string, unknown>>('/api/monitoring/evaluate', { method: 'POST' }),

  updatePolicy: (policy: Omit<RetrainingPolicyOut, 'last_triggered_at'>) =>
    request<RetrainingPolicyOut>('/api/monitoring/policy', {
      method: 'PATCH',
      body: JSON.stringify(policy),
    }),

  resolveAlert: (alertId: number) =>
    request<{ id: number; status: string }>(`/api/monitoring/alerts/${alertId}/resolve`, {
      method: 'POST',
    }),
}
