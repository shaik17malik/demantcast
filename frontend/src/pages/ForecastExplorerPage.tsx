import { useEffect, useState } from 'react'
import { Play, Sparkles } from 'lucide-react'
import { api } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { ForecastFanChart } from '../components/ForecastFanChart'
import type {
  FilterOptionsResponse,
  ForecastExplorerResponse,
  JobOut,
  OverviewChartPoint,
} from '../types/api'

export function ForecastExplorerPage() {
  const { user } = useAuth()
  const [filters, setFilters] = useState<FilterOptionsResponse | null>(null)
  const [skuId, setSkuId] = useState<number | null>(null)
  const [warehouseId, setWarehouseId] = useState<number | null>(null)
  const [horizon, setHorizon] = useState<7 | 14 | 28>(14)
  const [data, setData] = useState<ForecastExplorerResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [activeJob, setActiveJob] = useState<JobOut | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.getFilters().then((f) => {
      setFilters(f)
      if (f.skus.length && skuId === null) setSkuId(f.skus[0].id)
      if (f.warehouses.length && warehouseId === null) setWarehouseId(f.warehouses[0].id)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const loadExplorer = () => {
    if (!skuId || !warehouseId) return
    setLoading(true)
    setError(null)
    api
      .getForecastExplorer(skuId, warehouseId, horizon)
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load forecast'))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    loadExplorer()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skuId, warehouseId, horizon])

  const handleRunForecast = async () => {
    setError(null)
    try {
      const job = await api.triggerForecast(horizon)
      setActiveJob(job)
      const poll = setInterval(async () => {
        try {
          const updated = await api.getJob(job.id)
          setActiveJob(updated)
          if (updated.status === 'completed' || updated.status === 'failed') {
            clearInterval(poll)
            if (updated.status === 'completed') loadExplorer()
          }
        } catch {
          clearInterval(poll)
        }
      }, 1200)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to trigger forecast')
    }
  }

  const chartSeries: OverviewChartPoint[] = (data?.rows || []).map((r) => ({
    date: r.date,
    actual_units: r.actual_units,
    forecast_units: r.point_forecast,
    p10: r.p10,
    p50: r.p50,
    p90: r.p90,
    is_forecast: r.is_forecast,
    is_missing_actual: r.is_missing_actual,
    is_stockout_constrained: r.is_stockout_constrained,
  }))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Forecast Explorer</h1>
          <p className="text-sm text-slate-500">
            SKU-warehouse level demand projections, uncertainty intervals, and non-causal driver attribution.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Select SKU"
            value={skuId ?? ''}
            onChange={(e) => setSkuId(Number(e.target.value))}
            className="px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
          >
            {filters?.skus.map((s) => (
              <option key={s.id} value={s.id}>
                {s.sku_code} — {s.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Select Warehouse"
            value={warehouseId ?? ''}
            onChange={(e) => setWarehouseId(Number(e.target.value))}
            className="px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
          >
            {filters?.warehouses.map((w) => (
              <option key={w.id} value={w.id}>
                {w.code} — {w.name}
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-lg border border-slate-300 bg-white overflow-hidden">
            {([7, 14, 28] as const).map((h) => (
              <button
                key={h}
                type="button"
                onClick={() => setHorizon(h)}
                className={`px-3 py-1.5 text-xs font-semibold cursor-pointer ${
                  horizon === h ? 'bg-indigo-600 text-white' : 'text-slate-700 hover:bg-slate-50'
                }`}
              >
                {h}d
              </button>
            ))}
          </div>

          {user?.role !== 'viewer' && (
            <button
              type="button"
              onClick={handleRunForecast}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold cursor-pointer"
            >
              <Play className="w-3.5 h-3.5" />
              Run {horizon}d Forecast
            </button>
          )}
        </div>
      </div>

      {activeJob && (
        <div className="px-4 py-2.5 rounded-lg bg-indigo-50 border border-indigo-200 text-indigo-800 text-xs flex items-center justify-between">
          <span>
            Forecast job #{activeJob.id} status: <strong className="uppercase">{activeJob.status}</strong>
            {activeJob.error_message ? ` — ${activeJob.error_message}` : ''}
          </span>
        </div>
      )}

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">
          {error}
        </div>
      )}

      {data && (
        <>
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    {data.sku.sku_code} @ {data.warehouse.code} ({horizon}-Day Horizon)
                  </h2>
                  <p className="text-xs text-slate-500">
                    Total predicted demand:{' '}
                    <strong className="text-slate-800 tabular-nums">
                      {data.total_forecast_demand.toLocaleString()} {data.unit_of_measure}
                    </strong>{' '}
                    · {data.uncertainty_label}
                  </p>
                </div>
                {loading && <span className="text-xs text-indigo-600 font-medium">Updating...</span>}
              </div>

              <ForecastFanChart
                data={chartSeries}
                forecastStartDate={data.forecast_start_date}
                hasUncertainty={data.has_uncertainty}
                unitOfMeasure={data.unit_of_measure}
                height={320}
              />
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-indigo-600" />
                <div>
                  <h2 className="text-base font-semibold text-slate-900">Demand Drivers</h2>
                  <p className="text-[11px] text-slate-500">
                    Method: {data.explainability_method || 'N/A'} (associative, non-causal)
                  </p>
                </div>
              </div>

              {data.drivers.length === 0 ? (
                <p className="text-xs text-slate-500">
                  Selected baseline model does not produce feature-level attributions.
                </p>
              ) : (
                <div className="space-y-3">
                  {data.drivers.map((d) => (
                    <div key={d.feature} className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-slate-800">{d.label}</span>
                        <span className="tabular-nums font-semibold text-indigo-700">
                          {d.importance.toFixed(1)}%
                        </span>
                      </div>
                      <div className="w-full h-2 bg-slate-100 rounded-full overflow-hidden">
                        <div
                          className="h-full bg-indigo-500 rounded-full"
                          style={{ width: `${Math.min(100, d.importance)}%` }}
                        />
                      </div>
                      <p className="text-[11px] text-slate-500">{d.description}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Daily Actual & Forecast Schedule</h2>
              <span className="text-xs text-slate-500">
                Cutoff: {data.data_cutoff_date || 'N/A'} · Model: {data.model_version || 'N/A'}
              </span>
            </div>
            <div className="overflow-x-auto max-h-96">
              <table className="w-full text-xs text-left">
                <thead className="bg-slate-50 text-slate-600 uppercase sticky top-0">
                  <tr>
                    <th className="px-4 py-2.5">Date</th>
                    <th className="px-4 py-2.5">Type</th>
                    <th className="px-4 py-2.5 text-right">Actual</th>
                    <th className="px-4 py-2.5 text-right">Point / P50</th>
                    <th className="px-4 py-2.5 text-right">P10</th>
                    <th className="px-4 py-2.5 text-right">P90</th>
                    <th className="px-4 py-2.5">Signals / Flags</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.rows.map((r) => (
                    <tr key={r.date} className={r.is_forecast ? 'bg-indigo-50/30' : ''}>
                      <td className="px-4 py-2 font-medium tabular-nums text-slate-800">{r.date}</td>
                      <td className="px-4 py-2">
                        <span
                          className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                            r.is_forecast ? 'bg-indigo-100 text-indigo-700' : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {r.is_forecast ? 'Forecast' : 'Actual'}
                        </span>
                      </td>
                      <td className="px-4 py-2 text-right tabular-nums">
                        {r.actual_units !== null ? r.actual_units.toLocaleString() : r.is_missing_actual ? 'Missing' : '—'}
                      </td>
                      <td className="px-4 py-2 text-right tabular-nums font-semibold text-slate-900">
                        {r.point_forecast !== null ? r.point_forecast.toLocaleString() : '—'}
                      </td>
                      <td className="px-4 py-2 text-right tabular-nums text-slate-600">
                        {r.p10 !== null ? r.p10.toLocaleString() : '—'}
                      </td>
                      <td className="px-4 py-2 text-right tabular-nums text-slate-600">
                        {r.p90 !== null ? r.p90.toLocaleString() : '—'}
                      </td>
                      <td className="px-4 py-2 space-x-1">
                        {r.promo_flag && (
                          <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[10px] font-medium">
                            Promo
                          </span>
                        )}
                        {r.holiday_flag && (
                          <span className="px-1.5 py-0.5 rounded bg-purple-100 text-purple-700 text-[10px] font-medium">
                            Holiday
                          </span>
                        )}
                        {r.is_stockout_constrained && (
                          <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 text-[10px] font-medium">
                            Stockout Censored
                          </span>
                        )}
                        {r.is_missing_actual && (
                          <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 text-[10px] font-medium">
                            Missing
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  )
}
