import React, { useState } from 'react'
import {
  Activity,
  BarChart3,
  Eye,
  EyeOff,
  Lock,
  Mail,
  ShieldCheck,
  UserRound,
} from 'lucide-react'
import { useAuth } from '../context/AuthContext'

const DEMO_ACCOUNTS = [
  {
    role: 'Admin',
    email: 'admin@demandcast.local',
    password: 'AdminDemo!2026',
    description: 'Full system access, model management and settings.',
    icon: ShieldCheck,
  },
  {
    role: 'Analyst',
    email: 'analyst@demandcast.local',
    password: 'AnalystDemo!2026',
    description: 'Run forecasts, analyse inventory and import datasets.',
    icon: Activity,
  },
  {
    role: 'Viewer',
    email: 'viewer@demandcast.local',
    password: 'ViewerDemo!2026',
    description: 'Read-only access to dashboards, forecasts and reports.',
    icon: UserRound,
  },
] as const

export function LoginPage() {
  const { login } = useAuth()
  const [email, setEmail] = useState('analyst@demandcast.local')
  const [password, setPassword] = useState('AnalystDemo!2026')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await login(email, password)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to sign in.')
    } finally {
      setSubmitting(false)
    }
  }

  const selectDemoAccount = (account: (typeof DEMO_ACCOUNTS)[number]) => {
    setEmail(account.email)
    setPassword(account.password)
    setError(null)
  }

  return (
    <main className="min-h-screen bg-slate-950 px-4 py-10 flex items-center justify-center">
      <div className="w-full max-w-5xl space-y-7">
        <header className="text-center text-white space-y-2">
          <div className="mx-auto w-14 h-14 rounded-2xl bg-indigo-600 flex items-center justify-center shadow-lg shadow-indigo-950/40">
            <BarChart3 className="w-7 h-7" />
          </div>
          <h1 className="text-3xl font-bold tracking-tight">DemandCast</h1>
          <p className="text-sm text-slate-300">
            Multi-Horizon Demand Forecasting &amp; Inventory Intelligence
          </p>
          <p className="text-xs text-slate-400">
            Sign in to access demand forecasts, inventory insights and model monitoring.
          </p>
        </header>

        <section className="grid grid-cols-1 md:grid-cols-2 gap-0 bg-white rounded-2xl shadow-2xl shadow-black/20 border border-slate-200 overflow-hidden">
          <div className="p-7 sm:p-9 space-y-6">
            <div>
              <h2 className="text-xl font-bold text-slate-900">Sign In</h2>
              <p className="text-sm text-slate-500 mt-1">
                Enter your account details to continue.
              </p>
            </div>

            {error && (
              <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-sm">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                  Email Address
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full pl-9 pr-3 py-2.5 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                    placeholder="analyst@demandcast.local"
                    autoComplete="username"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                  Password
                </label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="w-full pl-9 pr-12 py-2.5 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                    autoComplete="current-password"
                    placeholder="Enter your password"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((visible) => !visible)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    aria-pressed={showPassword}
                    title={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-2 top-1/2 -translate-y-1/2 z-10 flex items-center justify-center w-9 h-9 rounded-md bg-white text-slate-600 hover:text-indigo-700 hover:bg-indigo-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 cursor-pointer"
                  >
                    {showPassword ? (
                      <EyeOff className="w-5 h-5" strokeWidth={2.25} />
                    ) : (
                      <Eye className="w-5 h-5" strokeWidth={2.25} />
                    )}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="w-full py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-sm font-semibold transition-colors cursor-pointer"
              >
                {submitting ? 'Authenticating...' : 'Sign In'}
              </button>
            </form>

            <p className="text-xs text-slate-400 text-center">
              Authorized DemandCast users only
            </p>
          </div>

          <aside className="bg-slate-50 border-t md:border-t-0 md:border-l border-slate-200 p-7 sm:p-9 space-y-5">
            <div>
              <h2 className="text-xl font-bold text-slate-900">Demo Credentials</h2>
              <p className="text-sm text-slate-500 mt-1">
                Select a role to fill its demo login details.
              </p>
            </div>

            <div className="space-y-3">
              {DEMO_ACCOUNTS.map((account) => {
                const Icon = account.icon
                const selected = email === account.email
                return (
                  <div
                    key={account.role}
                    className={`rounded-xl border p-4 transition-colors ${
                      selected
                        ? 'border-indigo-300 bg-indigo-50/70'
                        : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <div className="w-9 h-9 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
                        <Icon className="w-4 h-4" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <h3 className="text-sm font-semibold text-slate-900">{account.role}</h3>
                          {selected && (
                            <span className="text-[10px] font-semibold uppercase tracking-wide text-indigo-700">
                              Selected
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-slate-500 mt-1">{account.description}</p>
                        <p className="text-[11px] text-slate-500 mt-2 break-all">
                          {account.email}
                        </p>
                        <p className="text-[11px] text-slate-500 mt-0.5">
                          Password: <span className="font-mono text-slate-700">{account.password}</span>
                        </p>
                        <button
                          type="button"
                          onClick={() => selectDemoAccount(account)}
                          className="mt-3 text-xs font-semibold text-indigo-700 hover:text-indigo-900 cursor-pointer"
                        >
                          Use {account.role} Account →
                        </button>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          </aside>
        </section>

        <p className="text-center text-[11px] text-slate-500">
          DemandCast · Demand Forecasting &amp; Inventory Intelligence Platform
        </p>
      </div>
    </main>
  )
}
