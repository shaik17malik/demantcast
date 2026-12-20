import React, { useEffect, useState } from 'react'
import { CheckCircle2, Download, Upload } from 'lucide-react'
import { api } from '../api/client'
import { useAuth } from '../context/AuthContext'
import type { ImportHistoryItem, ImportPreviewResponse } from '../types/api'

export function DataImportsPage() {
  const { user } = useAuth()
  const [importType, setImportType] = useState<'daily_sales' | 'inventory_snapshots' | 'inbound_shipments'>(
    'daily_sales'
  )
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null)
  const [history, setHistory] = useState<ImportHistoryItem[]>([])
  const [loading, setLoading] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const loadHistory = () => {
    api.getImportHistory().then(setHistory).catch(() => {})
  }

  useEffect(() => {
    loadHistory()
  }, [])

  const handlePreview = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!file) return
    setLoading(true)
    setError(null)
    setMessage(null)
    try {
      const res = await api.previewCsvImport(file, importType)
      setPreview(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Preview failed')
    } finally {
      setLoading(false)
    }
  }

  const handleConfirm = async () => {
    if (!preview) return
    setConfirming(true)
    setError(null)
    try {
      const committed = await api.confirmCsvImport(
        preview.import_id,
        `ui-import-${preview.import_id}`
      )
      setMessage(
        `Imported ${committed.inserted_rows} new and ${committed.updated_rows} updated rows into dataset version ${
          committed.dataset_version_tag || ''
        }.`
      )
      setPreview(null)
      setFile(null)
      loadHistory()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Confirm failed')
    } finally {
      setConfirming(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Data Imports</h1>
          <p className="text-sm text-slate-500">
            Upload daily sales, inventory snapshots, or inbound shipments CSVs with row-level validation.
          </p>
        </div>

        <button
          type="button"
          onClick={() => api.downloadTemplate(importType)}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 cursor-pointer"
        >
          <Download className="w-3.5 h-3.5" />
          Download {importType} Template
        </button>
      </div>

      {message && (
        <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{message}</span>
        </div>
      )}
      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">
          {error}
        </div>
      )}

      {user?.role !== 'viewer' ? (
      <form
        onSubmit={handlePreview}
        className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs flex flex-wrap items-end gap-4"
      >
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">Dataset Type</label>
          <select
            value={importType}
            onChange={(e) => {
              setImportType(e.target.value as typeof importType)
              setPreview(null)
            }}
            className="px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
          >
            <option value="daily_sales">Daily Sales</option>
            <option value="inventory_snapshots">Inventory Snapshots</option>
            <option value="inbound_shipments">Inbound Shipments</option>
          </select>
        </div>

        <div className="flex-1 min-w-[220px]">
          <label className="block text-xs font-medium text-slate-700 mb-1">CSV File (UTF-8)</label>
          <input
            type="file"
            accept=".csv,text/csv"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            className="w-full text-sm text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-indigo-50 file:text-indigo-700 hover:file:bg-indigo-100"
          />
        </div>

        <button
          type="submit"
          disabled={!file || loading}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-sm font-semibold cursor-pointer"
        >
          <Upload className="w-4 h-4" />
          {loading ? 'Validating...' : 'Validate & Preview'}
        </button>
      </form>
      ) : (
        <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 text-slate-600 text-sm">
          Viewer access is read-only. You can review import history, but uploading and committing CSV files requires the Analyst or Admin role.
        </div>
      )}
      {preview && (
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Validation Preview: {preview.filename}
              </h2>
              <p className="text-xs text-slate-500">
                {preview.total_rows} total rows ·{' '}
                <span className="text-emerald-700 font-semibold">{preview.valid_rows} valid</span> ·{' '}
                <span className="text-rose-700 font-semibold">{preview.error_rows} error rows</span>
              </p>
            </div>
            <button
              type="button"
              disabled={!preview.can_confirm || confirming}
              onClick={handleConfirm}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-semibold cursor-pointer"
            >
              {confirming ? 'Committing...' : `Commit ${preview.valid_rows} Valid Rows`}
            </button>
          </div>

          {preview.errors.length > 0 && (
            <div className="border border-rose-200 rounded-lg overflow-hidden">
              <table className="w-full text-xs text-left">
                <thead className="bg-rose-50 text-rose-800 uppercase">
                  <tr>
                    <th className="px-3 py-2">Row</th>
                    <th className="px-3 py-2">Field</th>
                    <th className="px-3 py-2">Value</th>
                    <th className="px-3 py-2">Issue</th>
                    <th className="px-3 py-2">How to Fix</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-rose-100">
                  {preview.errors.map((err, i) => (
                    <tr key={i}>
                      <td className="px-3 py-2 font-semibold tabular-nums">{err.row_number}</td>
                      <td className="px-3 py-2 font-mono">{err.field}</td>
                      <td className="px-3 py-2 font-mono text-slate-600">{err.value ?? '—'}</td>
                      <td className="px-3 py-2 text-rose-700">{err.message}</td>
                      <td className="px-3 py-2 text-slate-600">{err.correction}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200">
          <h2 className="text-base font-semibold text-slate-900">Import Audit History</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="bg-slate-50 text-xs font-semibold text-slate-600 uppercase">
              <tr>
                <th className="px-4 py-3">File</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Valid / Total</th>
                <th className="px-4 py-3 text-right">Inserted / Updated</th>
                <th className="px-4 py-3">Dataset Version</th>
                <th className="px-4 py-3">Uploaded By</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {history.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-6 text-center text-slate-500 text-xs">
                    No CSV imports recorded yet.
                  </td>
                </tr>
              ) : (
                history.map((h) => (
                  <tr key={h.id}>
                    <td className="px-4 py-3 font-medium text-slate-900">{h.filename}</td>
                    <td className="px-4 py-3 text-slate-600">{h.import_type}</td>
                    <td className="px-4 py-3 capitalize">{h.status}</td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {h.valid_rows} / {h.total_rows}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      +{h.inserted_rows} / ~{h.updated_rows}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-600">
                      {h.dataset_version_tag || '—'}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">{h.uploaded_by_email || '—'}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
