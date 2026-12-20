import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import { ForecastFanChart } from '../components/ForecastFanChart'
import { RiskBadge } from '../components/StatusBadge'
import type { FilterOptionsResponse, OverviewResponse } from '../types/api'

export function OverviewPage() {
  const [filters, setFilters] = useState<FilterOptionsResponse | null>(null)
  const [horizon, setHorizon] = useState<number>(14)
  const [skuId, setSkuId] = useState<number | null>(null)
  const [warehouseId, setWarehouseId] = useState<number | null>(null)
  const [data, setData] = useState<OverviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.getFilters().then(setFilters).catch(() => {})
  }, [])

  const loadOverview = () => {
    setLoading(true)
    setError(null)
    api
      .getOverview({ horizon_days: horizon, sku_id: skuId, warehouse_id: warehouseId })
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load overview'))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    loadOverview()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [horizon, skuId, warehouseId])

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Executive Overview</h1>
          <p className="text-sm text-slate-500">
            Multi-horizon demand trajectory, uncertainty intervals, and priority inventory risks.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter by SKU"
            value={skuId ?? ''}
            onChange={(e) => setSkuId(e.target.value ? Number(e.target.value) : null)}
            className="px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
          >
            <option value="">All SKUs</option>
            {filters?.skus.map((s) => (
              <option key={s.id} value={s.id}>
                {s.sku_code} — {s.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Warehouse"
            value={warehouseId ?? ''}
            onChange={(e) => setWarehouseId(e.target.value ? Number(e.target.value) : null)}
            className="px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
          >
            <option value="">All Warehouses</option>
            {filters?.warehouses.map((w) => (
              <option key={w.id} value={w.id}>
                {w.code} — {w.name}
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-lg border border-slate-300 bg-white overflow-hidden">
            {[7, 14, 28].map((h) => (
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

          <button
            type="button"
            onClick={loadOverview}
            className="p-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-600 cursor-pointer"
            title="Refresh"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">
          {error}
        </div>
      )}

      {data && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {data.kpis.map((k) => (
              <div
                key={k.label}
                className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-1.5"
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                  <span>{k.label}</span>
                  <span className="text-[11px] bg-slate-100 px-2 py-0.5 rounded">{k.as_of}</span>
                </div>
                <div className="flex items-baseline gap-1.5">
                  <span className="text-2xl font-bold text-slate-900 tabular-nums">{k.value}</span>
                  {k.unit && <span className="text-xs text-slate-500">{k.unit}</span>}
                </div>
                {k.subtext && <div className="text-xs text-slate-500">{k.subtext}</div>}
              </div>
            ))}
          </div>

          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Historical Sales & {horizon}-Day Forecast
                </h2>
                <p className="text-xs text-slate-500">
                  Active model:{' '}
                  <span className="font-medium text-slate-700">
                    {data.active_model_name?.toUpperCase() || 'None'} ({data.active_model_version || 'N/A'})
                  </span>
                  {data.has_uncertainty ? ' · Shaded P10–P90 prediction interval' : ' · Point forecast'}
                </p>
              </div>
              <Link
                to="/forecasts"
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:text-indigo-700"
              >
                Open Forecast Explorer <ArrowRight className="w-3.5 h-3.5" />
              </Link>
            </div>

            <ForecastFanChart
              data={data.chart_series}
              forecastStartDate={data.forecast_start_date}
              hasUncertainty={data.has_uncertainty}
              unitOfMeasure={data.unit_of_measure}
            />
          </div>

          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Priority Inventory Risks</h2>
                <p className="text-xs text-slate-500">
                  Sorted by urgency across shortage, insufficient-data, watch, and excess pairs.
                </p>
              </div>
              <Link
                to="/inventory"
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:text-indigo-700"
              >
                View all risks <ArrowRight className="w-3.5 h-3.5" />
              </Link>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 text-xs font-semibold text-slate-600 uppercase">
                  <tr>
                    <th className="px-4 py-3">SKU</th>
                    <th className="px-4 py-3">Warehouse</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3 text-right">On Hand</th>
                    <th className="px-4 py-3 text-right">{horizon}d Demand</th>
                    <th className="px-4 py-3 text-right">Days of Supply</th>
                    <th className="px-4 py-3 text-right">Suggested Reorder</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.risks.map((r) => (
                    <tr key={`${r.sku_id}-${r.warehouse_id}`} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-900">{r.sku_code}</div>
                        <div className="text-xs text-slate-500">{r.sku_name}</div>
                      </td>
                      <td className="px-4 py-3 text-slate-700">{r.warehouse_code}</td>
                      <td className="px-4 py-3">
                        <RiskBadge status={r.risk_status} />
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {r.on_hand_qty !== null ? `${r.on_hand_qty.toLocaleString()} ${r.unit_of_measure}` : 'Missing'}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {r.expected_demand_horizon.toLocaleString()} {r.unit_of_measure}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {r.days_of_supply !== null ? `${r.days_of_supply}d` : '—'}
                      </td>
                      <td className="px-4 py-3 text-right font-semibold tabular-nums">
                        {r.suggested_reorder_qty !== null
                          ? `${r.suggested_reorder_qty.toLocaleString()} ${r.unit_of_measure}`
                          : r.risk_status === 'insufficient_data'
                          ? 'Withheld'
                          : '—'}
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
