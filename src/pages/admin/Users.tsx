import { useEffect, useState } from 'react'
import { UserPlus } from 'lucide-react'
import { ApiError } from '../../services/api'
import { adminApi, ROLE_CODES, type AdminUser, type RoleCode } from '../../services/admin'
import { useAuth } from '../../services/auth'
import { useApi } from '../../services/useApi'
import { Badge, Page, PageHeader } from '../../components/ui'
import { AuditTable, Confirm, Drawer, ErrorBox, fmtDate, KeysetPager, LoadState, Pager, RefreshButton } from '../../components/admin'
import { useDebounced } from './Datasets'

// Staff accounts (backend: app/services/user_admin.py). The server decides everything: who may call these
// endpoints, which roles exist, password policy, and the self / last-administrator protections. A password
// typed here lives only in this form's state until the request is sent and is cleared right after.

const LIMIT = 25
export const ROLE_LABEL: Record<RoleCode, string> = {
  admin: 'Administrator', support: 'Customer Support', analyst: 'Data Analyst', fraud: 'Fraud Investigator', loan: 'Loan / Credit Officer',
}

export default function Users() {
  const [q, setQ] = useState('')
  const [role, setRole] = useState('')
  const [active, setActive] = useState('')
  const [offset, setOffset] = useState(0)
  const [openId, setOpenId] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const term = useDebounced(q.trim())
  const query = { q: term, role, is_active: active, limit: LIMIT, offset }
  const list = useApi((s) => adminApi.users(query, s), JSON.stringify(query))
  useEffect(() => setOffset(0), [term, role, active])

  return (
    <Page>
      <PageHeader
        eyebrow="Access control · Administrator"
        title="Users & Roles"
        sub="Staff accounts and their roles. Five roles only; permissions come from the role on the server, never from the browser."
        right={
          <div className="row gap-sm">
            <RefreshButton onClick={list.reload} loading={list.loading} />
            <button className="btn btn-primary" onClick={() => setCreating(true)}><UserPlus size={15} /> New user</button>
          </div>
        }
      />
      {notice && <div className="ok-box" role="status" style={{ marginBottom: 14 }}>{notice}</div>}
      <section className="card">
        <div className="toolbar">
          <label className="field grow">
            <span>Search</span>
            <input className="input" placeholder="Email or name" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search users" />
          </label>
          <label className="field">
            <span>Role</span>
            <select className="input" value={role} onChange={(e) => setRole(e.target.value)} aria-label="Filter by role">
              <option value="">All roles</option>
              {ROLE_CODES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Status</span>
            <select className="input" value={active} onChange={(e) => setActive(e.target.value)} aria-label="Filter by status">
              <option value="">Active and inactive</option>
              <option value="true">Active</option>
              <option value="false">Deactivated</option>
            </select>
          </label>
        </div>
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} label="users">
          {list.data && (list.data.items.length ? (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>User</th><th>Role</th><th>Status</th><th>Password</th><th>Sessions</th><th>Last sign-in</th><th /></tr></thead>
                  <tbody>
                    {list.data.items.map((u) => (
                      <tr key={u.id}>
                        <td><strong>{u.full_name}</strong><div className="muted small mono">#{u.id} · {u.email}</div></td>
                        <td className="small">{u.role_label}</td>
                        <td>{u.is_active ? <Badge tone="green">active</Badge> : <Badge tone="burgundy">deactivated</Badge>}</td>
                        <td className="small">{u.has_password ? 'set' : <span className="copper">not set</span>}</td>
                        <td>{u.active_sessions}</td>
                        <td className="small nowrap">{fmtDate(u.last_login_at)}</td>
                        <td><button className="btn btn-ghost btn-sm" onClick={() => setOpenId(u.id)}>Manage</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={offset} limit={LIMIT} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />
            </>
          ) : <div className="state">No users match these filters.</div>)}
        </LoadState>
      </section>

      {creating && (
        <CreateUser
          onClose={() => setCreating(false)}
          onCreated={(u) => {
            setCreating(false)
            setNotice(`Created ${u.email} as ${u.role_label}.${u.has_password ? ' They can sign in now.' : ' No password yet: set one with “python -m app.cli set-password”.'}`)
            list.reload()
          }}
        />
      )}
      {openId != null && <UserDrawer id={openId} onClose={() => setOpenId(null)} onChanged={list.reload} />}
    </Page>
  )
}

function CreateUser({ onClose, onCreated }: { onClose: () => void; onCreated: (u: AdminUser) => void }) {
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [role, setRole] = useState<RoleCode>('support')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const mismatch = password !== '' && repeat !== '' && password !== repeat

  const submit = async () => {
    if (mismatch) return
    setSaving(true)
    setError(null)
    try {
      const u = await adminApi.createUser({ email: email.trim(), full_name: name.trim(), role, ...(password ? { password } : {}) })
      onCreated(u)
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The user could not be created.'))
    } finally {
      setPassword('')
      setRepeat('')
      setSaving(false)
    }
  }

  return (
    <Drawer title="New user" onClose={onClose}>
      <section className="card">
        <div className="form-grid">
          <label className="field"><span>Email</span><input className="input" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <label className="field"><span>Full name</span><input className="input" maxLength={150} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <label className="field">
            <span>Role</span>
            <select className="input" value={role} onChange={(e) => setRole(e.target.value as RoleCode)} aria-label="Role">
              {ROLE_CODES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
            </select>
          </label>
        </div>
        <div className="form-grid">
          <label className="field"><span>Initial password (optional)</span><input className="input" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
          <label className="field"><span>Repeat password</span><input className="input" type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} /></label>
        </div>
        <p className="muted small" style={{ marginTop: 10 }}>
          The server checks the password policy and stores only an Argon2id hash. Leave it empty to create an account that cannot sign in until a password is set from the CLI.
        </p>
        {mismatch && <div className="error" role="alert" style={{ marginTop: 10 }}>The two passwords do not match.</div>}
        {error && <div style={{ marginTop: 12 }}><ErrorBox error={error} /></div>}
        <div className="row gap-sm" style={{ marginTop: 16 }}>
          <button className="btn btn-primary" onClick={submit} disabled={saving || !email.trim() || !name.trim() || mismatch || (password !== '' && repeat === '')}>
            {saving ? 'Creating…' : 'Create user'}
          </button>
          <button className="btn btn-ghost" onClick={onClose} disabled={saving}>Cancel</button>
        </div>
      </section>
    </Drawer>
  )
}

type Pending = { kind: 'role'; role: RoleCode } | { kind: 'status'; active: boolean } | { kind: 'revoke' } | null

function UserDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { user: me } = useAuth()
  const u = useApi((s) => adminApi.user(id, s), `user-${id}`)
  const [role, setRole] = useState<RoleCode | ''>('')
  const [pending, setPending] = useState<Pending>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [cursors, setCursors] = useState<number[]>([])
  const before = cursors[cursors.length - 1]
  const history = useApi((s) => adminApi.auditEvents({ user_id: id, limit: 20, before_id: before }, s), `hist-${id}-${before}`)
  const self = me?.id === id

  useEffect(() => {
    if (u.data) setRole(u.data.role)
  }, [u.data])

  const run = async () => {
    if (!pending) return
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      if (pending.kind === 'role') {
        const r = await adminApi.updateUser(id, { role: pending.role })
        setMessage(`Role changed to ${r.role_label}. All of the user's sessions were ended.`)
      } else if (pending.kind === 'status') {
        const r = await adminApi.updateUser(id, { is_active: pending.active })
        setMessage(r.is_active ? 'Account reactivated. The user can sign in again.' : 'Account deactivated and signed out everywhere.')
      } else {
        const r = await adminApi.revokeSessions(id)
        setMessage(`Ended ${r.revoked} active session(s).`)
      }
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The request failed.'))
    } finally {
      setBusy(false)
      setPending(null)
      u.reload()
      history.reload()
      onChanged()
    }
  }

  const d = u.data
  return (
    <Drawer title={d ? d.full_name : `User #${id}`} onClose={onClose}>
      <LoadState loading={u.loading && !d} error={u.error} onRetry={u.reload} label="the user">
        {d && (
          <>
            <section className="card">
              <dl className="kv">
                <dt>Account</dt><dd className="mono">#{d.id} · {d.email}</dd>
                <dt>Role</dt><dd>{d.role_label}</dd>
                <dt>Status</dt><dd>{d.is_active ? 'active' : 'deactivated'}</dd>
                <dt>Password</dt><dd>{d.has_password ? 'set (stored as an Argon2id hash)' : 'not set: cannot sign in'}</dd>
                <dt>Active sessions</dt><dd>{d.active_sessions}</dd>
                <dt>Last sign-in</dt><dd>{fmtDate(d.last_login_at)}</dd>
                <dt>Created</dt><dd>{fmtDate(d.created_at)}</dd>
              </dl>
              {self && <p className="muted small" style={{ marginTop: 10 }}>This is your own account. You cannot change your own role or status (the server refuses it too).</p>}
              {message && <div className="ok-box" role="status" style={{ marginTop: 12 }}>{message}</div>}
              {error && <div style={{ marginTop: 12 }}><ErrorBox error={error} /></div>}
              <div className="toolbar" style={{ marginTop: 14, marginBottom: 0 }}>
                <label className="field">
                  <span>Role</span>
                  <select className="input" value={role} onChange={(e) => setRole(e.target.value as RoleCode)} disabled={self || busy} aria-label="New role">
                    {ROLE_CODES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
                  </select>
                </label>
                <button className="btn btn-ghost" disabled={self || busy || !role || role === d.role} onClick={() => role && setPending({ kind: 'role', role })}>Change role</button>
                <button className="btn btn-ghost" disabled={self || busy} onClick={() => setPending({ kind: 'status', active: !d.is_active })}>
                  {d.is_active ? 'Deactivate' : 'Reactivate'}
                </button>
                <button className="btn btn-ghost" disabled={busy || d.active_sessions === 0} onClick={() => setPending({ kind: 'revoke' })}>End sessions</button>
              </div>
            </section>
            <section className="card">
              <div className="card-head"><h3>Audit history</h3><span className="muted small">events where this user is the actor or the target</span></div>
              <LoadState loading={history.loading && !history.data} error={history.error} onRetry={history.reload} label="history">
                {history.data && (
                  <>
                    <AuditTable events={history.data} compact />
                    <KeysetPager
                      cursors={cursors}
                      count={history.data.length}
                      nextCursor={history.data.length === 20 ? history.data[history.data.length - 1].id : null}
                      onNewest={() => setCursors([])}
                      onNewer={() => setCursors((c) => c.slice(0, -1))}
                      onOlder={() => history.data && setCursors((c) => [...c, history.data![history.data!.length - 1].id])}
                    />
                  </>
                )}
              </LoadState>
            </section>
          </>
        )}
      </LoadState>
      {pending && d && (
        <Confirm
          title={pending.kind === 'role' ? 'Change this user’s role?' : pending.kind === 'status' ? (pending.active ? 'Reactivate this account?' : 'Deactivate this account?') : 'End all sessions?'}
          confirmLabel={pending.kind === 'role' ? 'Change role' : pending.kind === 'status' ? (pending.active ? 'Reactivate' : 'Deactivate') : 'End sessions'}
          tone={pending.kind === 'status' && !pending.active ? 'danger' : pending.kind === 'revoke' ? 'danger' : 'primary'}
          busy={busy}
          onCancel={() => setPending(null)}
          onConfirm={run}
        >
          {pending.kind === 'role' && <p>{d.email}: {d.role_label} → {ROLE_LABEL[pending.role]}. They are signed out everywhere and get the new role’s permissions at their next sign-in.</p>}
          {pending.kind === 'status' && <p>{pending.active ? `${d.email} will be able to sign in again.` : `${d.email} is signed out everywhere and cannot sign in until reactivated.`}</p>}
          {pending.kind === 'revoke' && <p>{d.email} has {d.active_sessions} active session(s). They will have to sign in again.</p>}
        </Confirm>
      )}
    </Drawer>
  )
}
