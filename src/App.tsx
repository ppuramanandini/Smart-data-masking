import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import type { ReactElement } from 'react'
import { useAuth } from './services/auth'
import type { Permission } from './data/roles'
import Shell from './components/Shell'
import ShieldMark from './components/ShieldMark'
import Login from './pages/Login'
import Overview from './pages/admin/Overview'
import AgentCenter from './pages/agent/AgentCenter'
import RoleHome from './pages/RoleHome'

// Route guards decide what to SHOW. They are not a security boundary: the backend enforces
// authentication and permissions on every API request.

function Boot() {
  return (
    <div className="boot" role="status" aria-live="polite">
      <ShieldMark size={30} draw />
      <span>Checking your session…</span>
    </div>
  )
}

function Guard({ need, children }: { need?: Permission; children: ReactElement }) {
  const { status, role, can } = useAuth()
  const loc = useLocation()
  if (status === 'loading') return <Boot />
  if (status !== 'authenticated' || !role) return <Navigate to="/login" replace state={{ from: loc.pathname }} />
  if (need && !can(need)) return <Navigate to={role.home} replace />
  return children
}

function LoginRoute() {
  const { status, role } = useAuth()
  if (status === 'loading') return <Boot />
  if (status === 'authenticated' && role) return <Navigate to={role.home} replace />
  return <Login />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<Guard><Shell /></Guard>}>
        <Route path="/overview" element={<Guard need="overview:view"><Overview /></Guard>} />
        <Route path="/agents" element={<Guard need="agents:view"><AgentCenter /></Guard>} />
        <Route path="/workspace" element={<Guard need="workspace:view"><RoleHome /></Guard>} />
      </Route>
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  )
}
