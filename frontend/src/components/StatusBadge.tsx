import type { RiskStatus } from '../types/api'

const RISK_STYLES: Record<RiskStatus, { bg: string; label: string }> = {
  shortage: { bg: 'bg-rose-50 text-rose-700 border-rose-200', label: 'Shortage Risk' },
  watch: { bg: 'bg-amber-50 text-amber-700 border-amber-200', label: 'Watch' },
  healthy: { bg: 'bg-emerald-50 text-emerald-700 border-emerald-200', label: 'Healthy' },
  excess: { bg: 'bg-sky-50 text-sky-700 border-sky-200', label: 'Excess Stock' },
  insufficient_data: { bg: 'bg-slate-100 text-slate-700 border-slate-300', label: 'Insufficient Data' },
}

export function RiskBadge({ status }: { status: RiskStatus }) {
  const s = RISK_STYLES[status] || RISK_STYLES.insufficient_data
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium border ${s.bg}`}>
      {s.label}
    </span>
  )
}

export function ModelStatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    active: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    validated: 'bg-indigo-50 text-indigo-700 border-indigo-200',
    training: 'bg-amber-50 text-amber-700 border-amber-200',
    retired: 'bg-slate-100 text-slate-600 border-slate-200',
    failed: 'bg-rose-50 text-rose-700 border-rose-200',
  }
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium border capitalize ${
        styles[status] || 'bg-slate-100 text-slate-700 border-slate-200'
      }`}
    >
      {status}
    </span>
  )
}
