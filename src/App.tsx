import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import type { ReactElement } from 'react'
import { useAuth } from './services/auth'
import type { Permission } from './data/roles'
import Shell from './components/Shell'
import ShieldMark from './components/ShieldMark'
import Login from './pages/Login'
import Overview from './pages/admin/Overview'
import Datasets from './pages/admin/Datasets'
import PiiDiscovery from './pages/admin/PiiDiscovery'
import Policies from './pages/admin/Policies'
import Users from './pages/admin/Users'
import { AccessRequests, AuditHistory } from './pages/admin/EventLog'
import Approvals from './pages/admin/Approvals'
import Assignments from './pages/admin/Assignments'
import DataViewer from './pages/admin/DataViewer'
import AgentCenter from './pages/agent/AgentCenter'
import SupportOverview from './pages/support/Overview'
import AssignedCustomers from './pages/support/AssignedCustomers'
import CustomerRecords from './pages/support/CustomerRecords'
import MaskingAccess from './pages/support/MaskingAccess'
import SupportAssistant from './pages/support/Assistant'
import SupportActivity from './pages/support/Activity'
import AnalystOverview from './pages/analyst/Overview'
import AnalystRecords from './pages/analyst/Records'
import AnalystMasking from './pages/analyst/Masking'
import AnalystAssistant from './pages/analyst/Assistant'
import AnalystActivity from './pages/analyst/Activity'
import FraudOverview from './pages/fraud/Overview'
import FraudRecords from './pages/fraud/Records'
import FraudTickets from './pages/fraud/Tickets'
import KnowledgeBase from './pages/fraud/Knowledge'
import FraudMasking from './pages/fraud/Masking'
import FraudAssistant from './pages/fraud/Assistant'
import FraudActivity from './pages/fraud/Activity'
import FraudOversight from './pages/admin/FraudOversight'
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
        <Route path="/datasets" element={<Guard need="datasets:manage"><Datasets /></Guard>} />
        <Route path="/pii" element={<Guard need="datasets:manage"><PiiDiscovery /></Guard>} />
        <Route path="/policies" element={<Guard need="policies:manage"><Policies /></Guard>} />
        <Route path="/users" element={<Guard need="users:manage"><Users /></Guard>} />
        <Route path="/access" element={<Guard need="audit:read"><AccessRequests /></Guard>} />
        <Route path="/audit" element={<Guard need="audit:read"><AuditHistory /></Guard>} />
        <Route path="/approvals" element={<Guard need="access_requests:approve"><Approvals /></Guard>} />
        <Route path="/assignments" element={<Guard need="support_tasks:manage"><Assignments /></Guard>} />
        <Route path="/data" element={<Guard need="overview:view"><DataViewer /></Guard>} />
        <Route path="/agents" element={<Guard need="agents:view"><AgentCenter /></Guard>} />
        {/* Task 05: Customer Support workspace (six sections; the server enforces support:work on every API call) */}
        <Route path="/support/overview" element={<Guard need="support:work"><SupportOverview /></Guard>} />
        <Route path="/support/customers" element={<Guard need="support:work"><AssignedCustomers /></Guard>} />
        <Route path="/support/records" element={<Guard need="support:work"><CustomerRecords /></Guard>} />
        <Route path="/support/masking" element={<Guard need="support:work"><MaskingAccess /></Guard>} />
        <Route path="/support/assistant" element={<Guard need="support:work"><SupportAssistant /></Guard>} />
        <Route path="/support/activity" element={<Guard need="support:work"><SupportActivity /></Guard>} />
        {/* Task 06: Data Analyst workspace (five sections; the server enforces analyst:* on every API call) */}
        <Route path="/analyst/overview" element={<Guard need="analyst:work"><AnalystOverview /></Guard>} />
        <Route path="/analyst/records" element={<Guard need="analyst:work"><AnalystRecords /></Guard>} />
        <Route path="/analyst/masking" element={<Guard need="analyst:work"><AnalystMasking /></Guard>} />
        <Route path="/analyst/assistant" element={<Guard need="analyst:work"><AnalystAssistant /></Guard>} />
        <Route path="/analyst/activity" element={<Guard need="analyst:work"><AnalystActivity /></Guard>} />
        {/* Task 08: Fraud Investigator workspace (seven sections; the server enforces fraud:* / knowledge:* on every API call) */}
        <Route path="/fraud/overview" element={<Guard need="fraud:work"><FraudOverview /></Guard>} />
        <Route path="/fraud/records" element={<Guard need="fraud:work"><FraudRecords /></Guard>} />
        <Route path="/fraud/tickets" element={<Guard need="fraud:work"><FraudTickets /></Guard>} />
        <Route path="/fraud/knowledge" element={<Guard need="knowledge:view"><KnowledgeBase /></Guard>} />
        <Route path="/fraud/masking" element={<Guard need="fraud:work"><FraudMasking /></Guard>} />
        <Route path="/fraud/assistant" element={<Guard need="fraud:work"><FraudAssistant /></Guard>} />
        <Route path="/fraud/activity" element={<Guard need="fraud:work"><FraudActivity /></Guard>} />
        <Route path="/fraud-cases" element={<Guard need="fraud_cases:manage"><FraudOversight /></Guard>} />
        <Route path="/knowledge" element={<Guard need="knowledge:manage"><KnowledgeBase admin /></Guard>} />
        <Route path="/workspace" element={<Guard need="workspace:view"><RoleHome /></Guard>} />
      </Route>
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  )
}
