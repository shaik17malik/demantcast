import { useEffect, useState } from 'react'
import { AlertTriangle, Search, Truck, X } from 'lucide-react'
import { api } from '../api/client'
import { RiskBadge } from '../components/StatusBadge'
import type {
  InventoryRiskDetailResponse,
  RiskStatus,
  RiskSummaryItem,
} from '../types/api'

export function InventoryRisksPage() {
  const [horizon, setHorizon] = useState<number>(14)
  const [statusFilter, setStatusFilter] = useState<string>('')
  const [search, setSearch] = useState<string>('')
  const [items, setItems] = useState<RiskSummaryItem[]>([])
  const [asOfDate, setAsOfDate] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [detail, setDetail] = useState<InventoryRiskDetailResponse | null>(null)

  const loadRisks = () => {
    setLoading(true)
    api
      .getInventoryRisks({
        horizon_days: horizon,
        risk_status: statusFilter || undefined,
        search: search || undefined,
        page_size: 50,
      })
      .then((res) => {
        setItems(res.items)
        setAsOfDate(res.as_of_date)
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    loadRisks()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [horizon, statusFilter, search])

  const openDetail = (skuId: number, whId: number) => {
    api.getInventoryRiskDetail(skuId, whId, horizon).then(setDetail)
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Inventory Risks</h1>
          <p className="text-sm text-slate-500">
            Day-by-day stockout projections, inbound arrivals, and transparent reorder recommendations
            {asOfDate ? ` (as of ${asOfDate})` : ''}.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search SKU or warehouse..."
              className="pl-9 pr-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
            />
          </div>

          <select
            aria-label="Filter risk status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
          >
            <option value="">All Risk States</option>
            {(['shortage', 'watch', 'insufficient_data', 'excess', 'healthy'] as RiskStatus[]).map(
              (s) => (
                <option key={s} value={s}>
                  {s.replace('_', ' ')}
                </option>
              )
            )}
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
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="bg-slate-50 text-xs font-semibold text-slate-600 uppercase">
              <tr>
                <th className="px-4 py-3">SKU</th>
                <th className="px-4 py-3">Warehouse</th>
                <th className="px-4 py-3">Risk Status</th>
                <th className="px-4 py-3 text-right">Net On-Hand</th>
                <th className="px-4 py-3 text-right">Inbound ({horizon}d)</th>
                <th className="px-4 py-3 text-right">Expected Demand</th>
                <th className="px-4 py-3 text-right">Days of Supply</th>
                <th className="px-4 py-3 text-right">Suggested Reorder</th>
                <th className="px-4 py-3 text-right">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading && items.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-8 text-center text-slate-500">
                    Loading inventory risk projections...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-8 text-center text-slate-500">
                    No inventory pairs match the current filter.
                  </td>
                </tr>
              ) : (
                items.map((r) => (
                  <tr
                    key={`${r.sku_id}-${r.warehouse_id}`}
                    onClick={() => openDetail(r.sku_id, r.warehouse_id)}
                    className="hover:bg-slate-50 cursor-pointer"
                  >
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{r.sku_code}</div>
                      <div className="text-xs text-slate-500">{r.sku_name}</div>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{r.warehouse_code}</td>
                    <td className="px-4 py-3">
                      <RiskBadge status={r.risk_status} />
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {r.on_hand_qty !== null ? `${r.on_hand_qty.toLocaleString()}` : 'Missing'}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {r.inbound_qty > 0 ? r.inbound_qty.toLocaleString() : '0'}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {r.expected_demand_horizon.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {r.days_of_supply !== null ? `${r.days_of_supply}d` : '—'}
                    </td>
                    <td className="px-4 py-3 text-right font-semibold tabular-nums">
                      {r.suggested_reorder_qty !== null
                        ? `${r.suggested_reorder_qty.toLocaleString()} ${r.unit_of_measure}`
                        : r.risk_status === 'insufficient_data'
                        ? 'Withheld'
                        : '0'}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          openDetail(r.sku_id, r.warehouse_id)
                        }}
                        className="text-xs font-semibold text-indigo-600 hover:text-indigo-700 cursor-pointer"
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {detail && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex justify-end">
          <div className="w-full max-w-2xl bg-white h-full overflow-y-auto shadow-2xl p-6 space-y-6">
            <div className="flex items-start justify-between gap-4 border-b border-slate-200 pb-4">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-lg font-bold text-slate-900">
                    {detail.summary.sku_code} @ {detail.summary.warehouse_code}
                  </h2>
                  <RiskBadge status={detail.summary.risk_status} />
                </div>
                <p className="text-xs text-slate-500 mt-0.5">{detail.summary.sku_name}</p>
              </div>
              <button
                type="button"
                onClick={() => setDetail(null)}
                className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500 cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div
              className={`p-4 rounded-xl border text-sm space-y-1 ${
                detail.recommendation_status === 'withheld_insufficient_data'
                  ? 'bg-amber-50 border-amber-200 text-amber-900'
                  : 'bg-slate-50 border-slate-200 text-slate-800'
              }`}
            >
              <div className="flex items-center gap-2 font-semibold">
                {detail.recommendation_status === 'withheld_insufficient_data' && (
                  <AlertTriangle className="w-4 h-4 text-amber-600" />
                )}
                <span>Replenishment Calculation</span>
              </div>
              <p className="text-xs leading-relaxed">{detail.calculation_explanation}</p>
              {detail.summary.missing_inputs.length > 0 && (
                <div className="text-xs font-medium pt-1">
                  Missing inputs: {detail.summary.missing_inputs.join(', ')}
                </div>
              )}
            </div>

            {detail.inbound_shipments.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                  <Truck className="w-4 h-4 text-indigo-600" />
                  <span>Inbound Shipments</span>
                </div>
                <div className="border border-slate-200 rounded-lg overflow-hidden">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-slate-50 text-slate-600 uppercase">
                      <tr>
                        <th className="px-3 py-2">Reference</th>
                        <th className="px-3 py-2">Status</th>
                        <th className="px-3 py-2">Expected Arrival</th>
                        <th className="px-3 py-2 text-right">Quantity</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {detail.inbound_shipments.map((ib) => (
                        <tr key={ib.shipment_ref}>
                          <td className="px-3 py-2 font-medium">{ib.shipment_ref}</td>
                          <td className="px-3 py-2 capitalize">{ib.status}</td>
                          <td className="px-3 py-2">{ib.expected_arrival_date || 'Unknown ETA'}</td>
                          <td className="px-3 py-2 text-right tabular-nums">
                            {ib.quantity.toLocaleString()}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {detail.daily_projection.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  Day-by-Day Stock Projection ({horizon}d)
                </h3>
                <div className="border border-slate-200 rounded-lg overflow-hidden">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-slate-50 text-slate-600 uppercase">
                      <tr>
                        <th className="px-3 py-2">Date</th>
                        <th className="px-3 py-2 text-right">Start</th>
                        <th className="px-3 py-2 text-right">Inbound</th>
                        <th className="px-3 py-2 text-right">Demand</th>
                        <th className="px-3 py-2 text-right">Ending</th>
                        <th className="px-3 py-2">State</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {detail.daily_projection.map((d) => (
                        <tr key={d.date} className={d.is_stockout ? 'bg-rose-50/70' : ''}>
                          <td className="px-3 py-2 tabular-nums font-medium">{d.date}</td>
                          <td className="px-3 py-2 text-right tabular-nums">{d.starting_stock}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-emerald-700">
                            {d.inbound_arriving > 0 ? `+${d.inbound_arriving}` : '0'}
                          </td>
                          <td className="px-3 py-2 text-right tabular-nums">{d.expected_demand}</td>
                          <td className="px-3 py-2 text-right tabular-nums font-semibold">
                            {d.ending_stock}
                          </td>
                          <td className="px-3 py-2">
                            {d.is_stockout ? (
                              <span className="text-rose-700 font-semibold">Stockout</span>
                            ) : d.ending_stock !== null &&
                              d.safety_stock_target !== null &&
                              d.ending_stock < d.safety_stock_target ? (
                              <span className="text-amber-700 font-medium">Below Safety</span>
                            ) : (
                              <span className="text-emerald-700">OK</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
