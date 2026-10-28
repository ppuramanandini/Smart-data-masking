import { Navigate, Route, Routes } from 'react-router-dom'
import type { ReactElement } from 'react'
import { useAuth } from './services/auth'
import type { RoleId } from './data/roles'
import Shell from './components/Shell'
import Login from './pages/Login'
import Overview from './pages/admin/Overview'
import AgentCenter from './pages/agent/AgentCenter'
import RoleHome from './pages/RoleHome'

function Guard({ only, children }: { only?: RoleId; children: ReactElement }) {
  const { role } = useAuth()
  if (!role) return <Navigate to="/login" replace />
  if (only && role.id !== only) return <Navigate to={role.home} replace />
  return children
}

export default function App() {
  const { role } = useAuth()
  return (
    <Routes>
      <Route path="/login" element={role ? <Navigate to={role.home} replace /> : <Login />} />
      <Route element={<Guard><Shell /></Guard>}>
        <Route path="/overview" element={<Guard only="admin"><Overview /></Guard>} />
        <Route path="/agents" element={<Guard only="admin"><AgentCenter /></Guard>} />
        <Route path="/workspace" element={<RoleHome />} />
      </Route>
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  )
}
