import { lazy, Suspense, type ReactNode } from 'react'
import { Link, Navigate, Route, Routes } from 'react-router-dom'
import { AppShell, RequireRole } from './components/AppShell'
import { Skeleton } from './components/ui'
import { useSession } from './lib/session'
import { HomePage } from './pages/Home'
import { AssistantPage } from './pages/Assistant'
import { ServiceRequestsPage } from './pages/ServiceRequests'

// Operations pages (and the charting library) load on demand, so the customer channel stays small.
const PolicyExplorerPage = lazy(() => import('./pages/PolicyExplorer').then((m) => ({ default: m.PolicyExplorerPage })))
const EvaluationsPage = lazy(() => import('./pages/Evaluations').then((m) => ({ default: m.EvaluationsPage })))
const ObservabilityPage = lazy(() => import('./pages/Observability').then((m) => ({ default: m.ObservabilityPage })))
const SecurityLabPage = lazy(() => import('./pages/SecurityLab').then((m) => ({ default: m.SecurityLabPage })))
const SettingsPage = lazy(() => import('./pages/Settings').then((m) => ({ default: m.SettingsPage })))

function Admin({ children }: { children: ReactNode }) {
  return (
    <RequireRole role="admin">
      <Suspense
        fallback={
          <div className="mx-auto max-w-7xl px-8 py-8">
            <Skeleton rows={8} />
          </div>
        }
      >
        {children}
      </Suspense>
    </RequireRole>
  )
}

function Assistant() {
  const { customer } = useSession()
  // Keyed by customer: switching identity remounts the page, so no state from the previous customer survives.
  return <AssistantPage key={customer?.customerId} />
}

export function App() {
  return (
    <Routes>
      <Route index element={<HomePage />} />
      <Route element={<AppShell />}>
        <Route path="assistant" element={<RequireRole role="customer"><Assistant /></RequireRole>} />
        <Route path="requests" element={<RequireRole role="customer"><ServiceRequestsPage scope="customer" /></RequireRole>} />
        <Route path="admin">
          <Route index element={<Navigate to="/admin/observability" replace />} />
          <Route path="observability" element={<Admin><ObservabilityPage /></Admin>} />
          <Route path="evaluations" element={<Admin><EvaluationsPage /></Admin>} />
          <Route path="policies" element={<Admin><PolicyExplorerPage /></Admin>} />
          <Route path="security-lab" element={<Admin><SecurityLabPage /></Admin>} />
          <Route path="requests" element={<Admin><ServiceRequestsPage scope="admin" /></Admin>} />
          <Route path="settings" element={<Admin><SettingsPage /></Admin>} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}

function NotFound() {
  return (
    <div className="mx-auto max-w-md px-6 py-16 text-center">
      <h1 className="text-lg font-semibold text-slate-800">Page not found</h1>
      <Link to="/" className="mt-2 inline-block text-sm text-brand-700 hover:underline">
        Go to the start page
      </Link>
    </div>
  )
}
