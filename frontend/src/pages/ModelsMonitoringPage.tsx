import React, { useEffect, useState } from 'react'
import { Activity, CheckCircle, Play, ShieldAlert } from 'lucide-react'
import { api } from '../api/client'
import { ModelStatusBadge } from '../components/StatusBadge'
import { useAuth } from '../context/AuthContext'
import type { ModelPerformanceResponse } from '../types/api'

export function ModelsMonitoringPage() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const [data, setData] = useState<ModelPerformanceResponse | null>(null)
  const [wmapeThresh, setWmapeThresh] = useState('0.22')
  const [driftZ, setDriftZ] = useState('2.5')
  const [cooldown, setCooldown] = useState('24')
  const [autoRetrain, setAutoRetrain] = useState(true)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const loadData = () => {
    api
      .getModelPerformance()
      .then((res) => {
        setData(res)
        if (res.policy) {
          setWmapeThresh(String(res.policy.wmape_threshold))
          setDriftZ(String(res.policy.drift_z_threshold))
          setCooldown(String(res.policy.cooldown_hours))
          setAutoRetrain(res.policy.auto_retrain_enabled)
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load models'))
  }

  useEffect(() => {
    loadData()
  }, [])

  const handleTrain = async () => {
    setError(null)
    try {
      const job = await api.trainModels(['seasonal_naive', 'sarima', 'xgboost', 'lstm', 'tft'])
      setNotice(`Training job #${job.id} queued (${job.status}). Refreshing shortly...`)
      setTimeout(loadData, 3000)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Training failed')
    }
  }

  const handleActivate = async (modelId: number) => {
    setError(null)
    try {
      const mv = await api.activateModel(modelId)
      setNotice(`Activated model ${mv.version_tag}.`)
      loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Activation failed')
    }
  }

  const handleEvaluateDrift = async () => {
    setError(null)
    try {
      const res = await api.evaluateMonitoring()
      setNotice(`Monitoring evaluated: ${res.alerts_created} alerts created.`)
      loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Evaluation failed')
    }
  }

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      await api.updatePolicy({
        wmape_threshold: Number(wmapeThresh),
        drift_z_threshold: Number(driftZ),
        cooldown_hours: Number(cooldown),
        auto_retrain_enabled: autoRetrain,
      })
      setNotice('Retraining policy saved.')
      loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update policy')
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Models & Monitoring</h1>
          <p className="text-sm text-slate-500">
            Rolling-origin backtest benchmarks ({data?.target_band_description || '15–20% WMAPE reduction vs SARIMA'}), drift alerts, and retraining policy.
          </p>
        </div>

        {isAdmin && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleEvaluateDrift}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 cursor-pointer"
            >
              <Activity className="w-3.5 h-3.5" />
              Run Drift Check
            </button>
            <button
              type="button"
              onClick={handleTrain}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold cursor-pointer"
            >
              <Play className="w-3.5 h-3.5" />
              Train All Models
            </button>
          </div>
        )}
      </div>

      {notice && (
        <div className="p-3.5 rounded-xl bg-indigo-50 border border-indigo-200 text-indigo-800 text-sm">
          {notice}
        </div>
      )}
      {error && (
        <div className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">
          {error}
        </div>
      )}

      {data && (
        <>
          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-200">
              <h2 className="text-base font-semibold text-slate-900">Model Registry & Backtest Metrics</h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 text-xs font-semibold text-slate-600 uppercase">
                  <tr>
                    <th className="px-4 py-3">Model / Version</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3 text-right">7d WMAPE</th>
                    <th className="px-4 py-3 text-right">14d WMAPE</th>
                    <th className="px-4 py-3 text-right">28d WMAPE</th>
                    <th className="px-4 py-3 text-right">14d vs SARIMA</th>
                    <th className="px-4 py-3 text-right">14d MAE / RMSE</th>
                    {isAdmin && <th className="px-4 py-3 text-right">Action</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.models.map((m) => {
                    const m7 = m.metrics.find((x) => x.horizon_days === 7)
                    const m14 = m.metrics.find((x) => x.horizon_days === 14)
                    const m28 = m.metrics.find((x) => x.horizon_days === 28)
                    return (
                      <tr key={m.id}>
                        <td className="px-4 py-3">
                          <div className="font-semibold text-slate-900 uppercase">{m.model_name}</div>
                          <div className="text-xs font-mono text-slate-500">{m.version_tag}</div>
                        </td>
                        <td className="px-4 py-3">
                          <ModelStatusBadge status={m.status} />
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          {m7?.wmape != null ? `${(m7.wmape * 100).toFixed(1)}%` : '—'}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums font-semibold">
                          {m14?.wmape != null ? `${(m14.wmape * 100).toFixed(1)}%` : '—'}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          {m28?.wmape != null ? `${(m28.wmape * 100).toFixed(1)}%` : '—'}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          {m14?.relative_wmape_change_pct != null ? (
                            <span
                              className={`px-2 py-0.5 rounded text-xs font-semibold ${
                                m14.meets_target_band
                                  ? 'bg-emerald-50 text-emerald-700'
                                  : 'bg-slate-100 text-slate-700'
                              }`}
                            >
                              {m14.relative_wmape_change_pct > 0 ? '+' : ''}
                              {m14.relative_wmape_change_pct.toFixed(1)}%
                            </span>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums text-xs text-slate-600">
                          {m14?.mae != null && m14?.rmse != null
                            ? `${m14.mae.toFixed(2)} / ${m14.rmse.toFixed(2)}`
                            : '—'}
                        </td>
                        {isAdmin && (
                          <td className="px-4 py-3 text-right">
                            {m.status !== 'active' && (m.status === 'validated' || m.status === 'retired') && (
                              <button
                                type="button"
                                onClick={() => handleActivate(m.id)}
                                className="px-3 py-1 rounded-lg border border-indigo-200 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 text-xs font-semibold cursor-pointer"
                              >
                                Activate
                              </button>
                            )}
                          </td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <div className="flex items-center gap-2">
                <ShieldAlert className="w-4 h-4 text-amber-600" />
                <h2 className="text-base font-semibold text-slate-900">Monitoring & Drift Alerts</h2>
              </div>

              {data.alerts.length === 0 ? (
                <p className="text-xs text-slate-500">No drift or degradation alerts detected.</p>
              ) : (
                <div className="space-y-2.5">
                  {data.alerts.map((a) => (
                    <div
                      key={a.id}
                      className="p-3 rounded-lg border border-slate-200 bg-slate-50 flex items-start justify-between gap-3"
                    >
                      <div className="space-y-0.5">
                        <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
                          <span className="uppercase">{a.severity}</span>
                          <span>·</span>
                          <span>{a.alert_type}</span>
                          <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-[10px]">
                            {a.status}
                          </span>
                        </div>
                        <p className="text-xs text-slate-600">{a.message}</p>
                      </div>
                      {isAdmin && a.status === 'open' && (
                        <button
                          type="button"
                          onClick={() => api.resolveAlert(a.id).then(loadData)}
                          className="shrink-0 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 hover:text-emerald-800 cursor-pointer"
                        >
                          <CheckCircle className="w-3.5 h-3.5" />
                          Resolve
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <h2 className="text-base font-semibold text-slate-900">Automated Retraining Policy</h2>
              <form onSubmit={handleSavePolicy} className="space-y-3">
                <div className="grid grid-cols-3 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">
                      WMAPE Threshold
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      disabled={!isAdmin}
                      value={wmapeThresh}
                      onChange={(e) => setWmapeThresh(e.target.value)}
                      className="w-full px-3 py-1.5 text-sm border border-slate-300 rounded-lg disabled:bg-slate-50"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">
                      Drift Z-Score
                    </label>
                    <input
                      type="number"
                      step="0.1"
                      disabled={!isAdmin}
                      value={driftZ}
                      onChange={(e) => setDriftZ(e.target.value)}
                      className="w-full px-3 py-1.5 text-sm border border-slate-300 rounded-lg disabled:bg-slate-50"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">
                      Cooldown (hrs)
                    </label>
                    <input
                      type="number"
                      disabled={!isAdmin}
                      value={cooldown}
                      onChange={(e) => setCooldown(e.target.value)}
                      className="w-full px-3 py-1.5 text-sm border border-slate-300 rounded-lg disabled:bg-slate-50"
                    />
                  </div>
                </div>

                <label className="flex items-center gap-2 text-xs font-medium text-slate-700">
                  <input
                    type="checkbox"
                    disabled={!isAdmin}
                    checked={autoRetrain}
                    onChange={(e) => setAutoRetrain(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Enable automatic retraining when policy thresholds are breached
                </label>

                {isAdmin && (
                  <button
                    type="submit"
                    className="px-4 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold cursor-pointer"
                  >
                    Save Policy
                  </button>
                )}
              </form>

              <div className="pt-3 border-t border-slate-200 space-y-2">
                <h3 className="text-xs font-semibold uppercase text-slate-500">Recent Worker Jobs</h3>
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {data.jobs.slice(0, 6).map((j) => (
                    <div
                      key={j.id}
                      className="flex items-center justify-between text-xs px-2.5 py-1.5 rounded bg-slate-50"
                    >
                      <span className="font-mono">
                        #{j.id} {j.job_type}
                      </span>
                      <span className="capitalize font-semibold text-slate-700">{j.status}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  )
}
