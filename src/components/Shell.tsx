import { useEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Bell, Bot, Database, FileSearch, History, LayoutDashboard, LogOut, Search, Layers, ScanSearch, ShieldCheck, Users, type LucideIcon } from 'lucide-react'
import { AnimatePresence, LayoutGroup, MotionConfig, motion } from 'framer-motion'
import { useAuth } from '../services/auth'
import { CUSTOMERS } from '../data/mock'
import { maskCustomer } from '../services/masking'
import { adminApi, type AuditEvent, type Health } from '../services/admin'
import { fmtDate } from './admin'
import AssistantPanel from './AssistantPanel'
import ShieldMark from './ShieldMark'

const NAV_ICONS: Record<string, LucideIcon> = {
  '/overview': LayoutDashboard,
  '/agents': Bot,
  '/workspace': Layers,
  '/datasets': Database,
  '/pii': ScanSearch,
  '/policies': ShieldCheck,
  '/users': Users,
  '/access': FileSearch,
  '/audit': History,
}

export default function Shell() {
  const { role, user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const [q, setQ] = useState('')
  const [bell, setBell] = useState(false)
  const bellRef = useRef<HTMLDivElement>(null)
  const isAdmin = role?.id === 'admin'
  // Admin only: real data from the backend instead of the prototype's fixed notification texts.
  const [alerts, setAlerts] = useState<AuditEvent[] | null>(null)
  const [alertsError, setAlertsError] = useState(false)
  const [health, setHealth] = useState<Health | null | 'error'>(null)

  useEffect(() => {
    if (!isAdmin) return
    const ac = new AbortController()
    adminApi.health(ac.signal).then(setHealth, (e) => !ac.signal.aborted && e?.name !== 'AbortError' && setHealth('error'))
    return () => ac.abort()
  }, [isAdmin, loc.pathname])

  useEffect(() => {
    if (!bell || !isAdmin) return
    const ac = new AbortController()
    setAlertsError(false)
    Promise.all([
      adminApi.auditEvents({ outcome: 'denied', limit: 5 }, ac.signal),
      adminApi.auditEvents({ outcome: 'failure', limit: 5 }, ac.signal),
    ]).then(
      ([d, f]) => setAlerts([...d, ...f].sort((a, b) => b.id - a.id).slice(0, 6)),
      (e) => !ac.signal.aborted && e?.name !== 'AbortError' && setAlertsError(true),
    )
    return () => ac.abort()
  }, [bell, isAdmin])

  useEffect(() => {
    if (!bell) return
    const close = (e: MouseEvent) => {
      if (!bellRef.current?.contains(e.target as Node)) setBell(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setBell(false)
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', esc)
    }
  }, [bell])

  const notifications = useMemo(
    () =>
      role?.id === 'admin'
        ? [] // admins see real events (alerts above)
        : [
            { t: 'Your masking policy was reviewed by Admin', to: '/workspace', when: '09:10' },
            { t: 'Raw-access requests need two approvers', to: '/workspace', when: 'Yesterday' },
          ],
    [role],
  )

  if (!role || !user) return null

  const term = q.trim().toLowerCase()
  const pageHits = term ? role.nav.filter((n) => n.label.toLowerCase().includes(term)) : []
  const custHits = term && !isAdmin // the admin search covers pages only: no bundled sample records
    ? CUSTOMERS.filter((c) => c.id.toLowerCase().includes(term)).slice(0, 4).map((c) => maskCustomer(c, role.id))
    : []

  const go = (to: string) => {
    setQ('')
    setBell(false)
    nav(to)
  }

  const initials = (user.fullName || role.label)
    .split(' ')
    .map((w) => w[0])
    .join('')
    .slice(0, 2)
  const here = role.nav.find((n) => loc.pathname.startsWith(n.to))?.label ?? 'Workspace'

  return (
    <MotionConfig reducedMotion="user">
      <div className="shell">
        <aside className="sidebar">
          <div className="brand">
            <ShieldMark size={22} />
            <span className="wordmark">NISHJAY</span>
          </div>
          <div className="sidebar-role">{role.label}</div>
          <LayoutGroup id="nav">
            <nav>
              {role.nav.map((n) => {
                const NI = NAV_ICONS[n.to] ?? Layers
                return (
                  <NavLink key={n.to} to={n.to} className={({ isActive }) => 'nav-link' + (isActive ? ' active' : '')}>
                    {({ isActive }) => (
                      <>
                        {isActive && <motion.span layoutId="nav-pill" className="nav-pill" transition={{ type: 'spring', stiffness: 420, damping: 36 }} />}
                        <NI size={16} />
                        <span>{n.label}</span>
                      </>
                    )}
                  </NavLink>
                )
              })}
            </nav>
          </LayoutGroup>
          <div className="sidebar-foot">
            {isAdmin ? (
              <div className="engine" title="GET /admin/health">
                {health === null ? <>Checking system health…</>
                  : health === 'error' ? <><span className="st-dot bad" /> Health unavailable</>
                    : <><span className={health.status === 'ok' ? 'live-dot' : 'st-dot bad'} /> {health.status === 'ok' ? 'All systems healthy' : 'System degraded'}</>}
              </div>
            ) : (
              <div className="engine"><span className="live-dot" /> Policy engine online</div>
            )}
            <div className="user-chip">
              <span className="avatar">{initials}</span>
              <div>
                <strong>{user.fullName}</strong>
                <small className="mono">{user.email}</small>
              </div>
            </div>
            <button
              className="nav-link"
              onClick={async () => {
                await logout() // ends the server session (CSRF-protected), then clears local state
                nav('/login')
              }}
            >
              <LogOut size={16} /> <span>Sign out</span>
            </button>
            <div className="demo-note">Demo environment · synthetic data only</div>
          </div>
        </aside>

        <div className="main">
          <div className="topbar">
            <div className="crumb">
              <span>NISHJAY</span>
              <i>/</i>
              <strong>{here}</strong>
            </div>
            <div className="search">
              <Search size={15} />
              <input placeholder={isAdmin ? 'Search pages' : 'Search pages or customer IDs'} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Global search" />
              {term && (
                <div className="dropdown">
                  {pageHits.map((p) => (
                    <button key={p.to} onClick={() => go(p.to)}>
                      <span>{p.label}</span>
                      <small>Page</small>
                    </button>
                  ))}
                  {custHits.map((c) => (
                    <button key={c.id} onClick={() => go('/workspace')}>
                      <span>{c.id} · {c.name}</span>
                      <small>Masked</small>
                    </button>
                  ))}
                  {!pageHits.length && !custHits.length && <div className="empty-row">No matches</div>}
                </div>
              )}
            </div>
            <div className="row gap-sm" style={{ position: 'relative' }} ref={bellRef}>
              <button className="icon-btn" aria-label="Notifications" aria-expanded={bell} onClick={() => setBell((b) => !b)}>
                <Bell size={17} />
                {!isAdmin && <span className="dot" />}
              </button>
              <AnimatePresence>
                {bell && (
                  <motion.div className="dropdown right" initial={{ opacity: 0, y: -6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.16 }}>
                    <div className="dropdown-title">{isAdmin ? 'Recent denied and failed events' : 'Notifications'}</div>
                    {isAdmin ? (
                      alertsError ? <div className="empty-row">Could not load events.</div>
                        : alerts === null ? <div className="empty-row">Loading…</div>
                          : alerts.length === 0 ? <div className="empty-row">No denied or failed events.</div>
                            : alerts.map((a) => (
                              <button key={a.id} onClick={() => go(a.event_type === 'data_access' ? '/access' : '/audit')}>
                                <span>{a.event_type.replace(/_/g, ' ')} · {a.outcome}{a.resource ? ` · ${a.resource}` : ''}{a.actor_role ? ` · ${a.actor_role}` : ''}</span>
                                <small>{fmtDate(a.occurred_at)}</small>
                              </button>
                            ))
                    ) : notifications.map((n, i) => (
                      <button key={i} onClick={() => go(n.to)}>
                        <span>{n.t}</span>
                        <small>{n.when}</small>
                      </button>
                    ))}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </div>
          <main className="content" key={loc.pathname}>
            <Outlet />
          </main>
        </div>
        <AssistantPanel />
      </div>
    </MotionConfig>
  )
}
