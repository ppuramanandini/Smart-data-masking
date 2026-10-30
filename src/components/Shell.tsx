import { useEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Activity, Bell, BookOpen, Bot, ClipboardList, Database, EyeOff, FileSearch, History, KeyRound, LayoutDashboard, LogOut, Search, Layers, ScanSearch, ShieldAlert, ShieldCheck, Sparkles, UserRoundSearch, Users, type LucideIcon } from 'lucide-react'
import { AnimatePresence, LayoutGroup, MotionConfig, motion } from 'framer-motion'
import { useAuth } from '../services/auth'
import { CUSTOMERS } from '../data/mock'
import { maskCustomer } from '../services/masking'
import { adminApi, type AuditEvent, type Health } from '../services/admin'
import { fmtDate } from './admin'
import AssistantPanel from './AssistantPanel'
import { SupportAssistantFab } from './SupportAssistant'
import { analystAssistant } from '../pages/analyst/assistantClient'
import { fraudAssistant } from '../pages/fraud/assistantClient'
import { NotificationList } from './support'
import { notificationsApi, type NotificationItem } from '../services/support'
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
  '/approvals': KeyRound,
  '/assignments': ClipboardList,
  '/data': Database,
  '/support/overview': LayoutDashboard,
  '/support/customers': Users,
  '/support/records': UserRoundSearch,
  '/support/masking': EyeOff,
  '/support/assistant': Sparkles,
  '/support/activity': Activity,
  '/analyst/overview': LayoutDashboard,
  '/analyst/records': UserRoundSearch,
  '/analyst/masking': EyeOff,
  '/analyst/assistant': Sparkles,
  '/analyst/activity': Activity,
  '/fraud/overview': LayoutDashboard, // Task 08
  '/fraud/records': UserRoundSearch,
  '/fraud/tickets': ShieldAlert,
  '/fraud/knowledge': BookOpen,
  '/fraud/masking': EyeOff,
  '/fraud/assistant': Sparkles,
  '/fraud/activity': Activity,
  '/fraud-cases': ShieldAlert,
  '/knowledge': BookOpen,
}

export default function Shell() {
  const { role, user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const [q, setQ] = useState('')
  const [bell, setBell] = useState(false)
  const bellRef = useRef<HTMLDivElement>(null)
  const isAdmin = role?.id === 'admin'
  // Task 05: the support workspace uses persisted notifications from the server (no bundled texts).
  // Task 06: support and analyst share the workspace frame (Admin green tokens, server-driven bell, profile menu).
  // Task 08: the fraud investigator uses the same workspace frame.
  const isSupport = role?.id === 'support' || role?.id === 'analyst' || role?.id === 'fraud'
  const [inbox, setInbox] = useState<{ items: NotificationItem[]; unread: number } | null>(null)
  const [inboxError, setInboxError] = useState(false)
  const [inboxTick, setInboxTick] = useState(0)
  const [profile, setProfile] = useState(false)
  const profileRef = useRef<HTMLDivElement>(null)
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
    if (!isSupport) return
    const ac = new AbortController()
    notificationsApi.list({ limit: 6 }, ac.signal).then(
      (d) => { setInbox({ items: d.items, unread: d.unread_count }); setInboxError(false) },
      (e) => !ac.signal.aborted && e?.name !== 'AbortError' && setInboxError(true),
    )
    return () => ac.abort()
  }, [isSupport, loc.pathname, bell, inboxTick])

  useEffect(() => {
    if (!profile) return
    const close = (e: MouseEvent) => { if (!profileRef.current?.contains(e.target as Node)) setProfile(false) }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setProfile(false)
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc) }
  }, [profile])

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
  const custHits = term && !isAdmin && !isSupport // admin and support search pages only: no bundled sample records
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
      <div className={'shell' + (isSupport ? ' theme-workspace' : '')}>
        <aside className="sidebar">
          <div className="brand">
            <ShieldMark size={22} />
            <span className="wordmark">NISHJAY</span>
            {isSupport && <span className="product">Smart Data Protection</span>}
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
            ) : isSupport ? null : (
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
              <input placeholder={isAdmin || isSupport ? 'Search pages' : 'Search pages or customer IDs'} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Global search" />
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
              {isSupport && <span className="role-chip">{role.label}</span>}
              <button className="icon-btn" aria-label={isSupport && inbox ? 'Notifications (' + inbox.unread + ' unread)' : 'Notifications'} aria-expanded={bell} onClick={() => setBell((b) => !b)}>
                <Bell size={17} />
                {isSupport ? (inbox && inbox.unread > 0 && <span className="count" aria-hidden="true">{inbox.unread > 99 ? '99+' : inbox.unread}</span>) : !isAdmin && <span className="dot" />}
              </button>
              <AnimatePresence>
                {bell && (
                  <motion.div className="dropdown right" initial={{ opacity: 0, y: -6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.16 }}>
                    <div className="dropdown-title">{isAdmin ? 'Recent denied and failed events' : 'Notifications'}</div>
                    {isSupport ? (
                      inboxError ? <div className="empty-row">Could not load notifications.</div>
                        : !inbox ? <div className="empty-row">Loading…</div>
                          : <>
                            <NotificationList items={inbox.items} compact onChanged={() => setInboxTick((t) => t + 1)} />
                            <button onClick={() => go(role.id === 'analyst' ? '/analyst/activity' : role.id === 'fraud' ? '/fraud/activity' : '/support/activity')}><span>View all notifications</span><small>{inbox.unread} unread</small></button>
                          </>
                    ) : isAdmin ? (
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
              {isSupport && (
                <div className="profile" ref={profileRef} style={{ position: 'relative' }}>
                  <button className="avatar-btn" aria-label="Profile menu" aria-expanded={profile} onClick={() => setProfile((p) => !p)}>{initials}</button>
                  {profile && (
                    <div className="dropdown right" role="menu">
                      <div className="dropdown-title">{user.fullName}</div>
                      <div className="empty-row mono">{user.email}</div>
                      <div className="empty-row">{role.label}</div>
                      <button role="menuitem" onClick={async () => { setProfile(false); await logout(); nav('/login') }}><span>Sign out</span><LogOut size={14} /></button>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
          <main className="content" key={loc.pathname}>
            <Outlet />
          </main>
        </div>
        {role.id === 'analyst' ? <SupportAssistantFab client={analystAssistant()} /> : role.id === 'fraud' ? <SupportAssistantFab client={fraudAssistant()} /> : isSupport ? <SupportAssistantFab /> : <AssistantPanel />}
      </div>
    </MotionConfig>
  )
}
