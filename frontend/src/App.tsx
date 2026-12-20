import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { AuthProvider, useAuth } from './context/AuthContext'
import { DataImportsPage } from './pages/DataImportsPage'
import { ForecastExplorerPage } from './pages/ForecastExplorerPage'
import { InventoryRisksPage } from './pages/InventoryRisksPage'
import { LoginPage } from './pages/LoginPage'
import { ModelsMonitoringPage } from './pages/ModelsMonitoringPage'
import { OverviewPage } from './pages/OverviewPage'

function AppRoutes() {
  const { user, loading } = useAuth()

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-sm text-slate-500">
        Loading DemandCast...
      </div>
    )
  }

  if (!user) {
    return <LoginPage />
  }

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/forecasts" element={<ForecastExplorerPage />} />
        <Route path="/inventory" element={<InventoryRisksPage />} />
        <Route path="/imports" element={<DataImportsPage />} />
        <Route path="/models" element={<ModelsMonitoringPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  )
}
