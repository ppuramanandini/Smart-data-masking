import { useEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Bell, Bot, LayoutDashboard, LogOut, Search, Layers, type LucideIcon } from 'lucide-react'
import { AnimatePresence, LayoutGroup, MotionConfig, motion } from 'framer-motion'
import { useAuth } from '../services/auth'
import { CUSTOMERS } from '../data/mock'
import { maskCustomer } from '../services/masking'
import AssistantPanel from './AssistantPanel'
import ShieldMark from './ShieldMark'

const NAV_ICONS: Record<string, LucideIcon> = {
  '/overview': LayoutDashboard,
  '/agents': Bot,
  '/workspace': Layers,
}

export default function Shell() {
  const { role, user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const [q, setQ] = useState('')
  const [bell, setBell] = useState(false)
  const bellRef = useRef<HTMLDivElement>(null)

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
        ? [
            { t: 'Inference pattern restricted for analyst A-204', to: '/agents', when: '09:42' },
            { t: 'Emergency request EMR-0031 has 1 of 2 approvals', to: '/overview', when: '08:30' },
            { t: 'PII scanner flagged a card pattern in CRM notes', to: '/agents', when: 'Yesterday' },
          ]
        : [
            { t: 'Your masking policy was reviewed by Admin', to: '/workspace', when: '09:10' },
            { t: 'Raw-access requests need two approvers', to: '/workspace', when: 'Yesterday' },
          ],
    [role],
  )

  if (!role || !user) return null

  const term = q.trim().toLowerCase()
  const pageHits = term ? role.nav.filter((n) => n.label.toLowerCase().includes(term)) : []
  const custHits = term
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
            <div className="engine"><span className="live-dot" /> Policy engine online</div>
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
              <input placeholder="Search pages or customer IDs" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Global search" />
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
                <span className="dot" />
              </button>
              <AnimatePresence>
                {bell && (
                  <motion.div className="dropdown right" initial={{ opacity: 0, y: -6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.16 }}>
                    <div className="dropdown-title">Notifications</div>
                    {notifications.map((n, i) => (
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
