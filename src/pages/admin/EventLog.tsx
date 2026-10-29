import { useEffect, useState } from 'react'
import { adminApi, ROLE_CODES } from '../../services/admin'
import { useApi } from '../../services/useApi'
import { Metric, Page, PageHeader } from '../../components/ui'
import { AuditTable, fmtInt, humanize, KeysetPager, LoadState, RefreshButton, Unavailable } from '../../components/admin'

// Access Requests (data_access events) and Audit History (every event), from GET /admin/access-requests and
// GET /admin/audit-events. All filtering happens on the server; pages are keyset-paginated (before_id).
// Audit rows hold ids, roles, reason codes and request ids only: no values, tokens or record contents.

const LIMIT = 50
export const EVENT_TYPES = [
  'login_succeeded', 'login_failed', 'login_rate_limited', 'logout', 'session_expired', 'session_invalid', 'session_revoked',
  'access_denied', 'csrf_rejected', 'origin_rejected', 'user_created', 'user_updated', 'password_set', 'data_access',
  'dataset_uploaded', 'dataset_imported', 'dataset_discarded', 'policy_changed',
]
const RESOURCES = ['customers', 'transactions', 'support_tickets', 'loans', 'kyc_documents', 'crm_notes']

/** `yyyy-mm-dd` (a UTC day) → ISO bounds: since = start of the day, until = start of the NEXT day (exclusive). */
export function dayBounds(since: string, until: string): { since?: string; until?: string } {
  const out: { since?: string; until?: string } = {}
  if (since) out.since = `${since}T00:00:00Z`
  if (until) {
    const d = new Date(`${until}T00:00:00Z`)
    d.setUTCDate(d.getUTCDate() + 1)
    out.until = d.toISOString().replace('.000Z', 'Z')
  }
  return out
}

export function EventLog({ mode }: { mode: 'access' | 'audit' }) {
  const [eventType, setEventType] = useState('')
  const [outcome, setOutcome] = useState('')
  const [role, setRole] = useState('')
  const [resource, setResource] = useState('')
  const [userId, setUserId] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [cursors, setCursors] = useState<number[]>([])
  const before = cursors[cursors.length - 1]
  const uid = /^\d{1,18}$/.test(userId.trim()) ? Number(userId.trim()) : undefined
  const filters = {
    outcome, actor_role: role, resource, ...dayBounds(since, until),
    ...(mode === 'audit' ? { event_type: eventType, user_id: uid } : { actor_user_id: uid }),
  }
  const query = { ...filters, limit: LIMIT, before_id: before }
  const load = mode === 'access' ? adminApi.accessRequests : adminApi.auditEvents
  const events = useApi((s) => load(query, s), `${mode}-${JSON.stringify(query)}`)
  const totals = useApi((s) => (mode === 'access' ? adminApi.overview(s) : Promise.resolve(null)), `${mode}-totals`)
  useEffect(() => setCursors([]), [JSON.stringify(filters)]) // eslint-disable-line react-hooks/exhaustive-deps
  const badUser = userId.trim() !== '' && uid === undefined
  const reset = () => {
    setEventType(''); setOutcome(''); setRole(''); setResource(''); setUserId(''); setSince(''); setUntil('')
  }

  const access = totals.data?.access_requests
  return (
    <Page>
      <PageHeader
        eyebrow={mode === 'access' ? 'Monitoring · Administrator' : 'Accountability · Administrator'}
        title={mode === 'access' ? 'Access Requests' : 'Audit History'}
        sub={mode === 'access'
          ? 'Every business-data read the privacy engine evaluated: who asked for which dataset, and whether it was allowed, denied or failed.'
          : 'Security and administrative events recorded by the backend. Ids, roles and reason codes only; never values, passwords or tokens.'}
        right={<RefreshButton onClick={() => { events.reload(); totals.reload() }} loading={events.loading} />}
      />

      {mode === 'access' && (
        <>
          <LoadState loading={totals.loading && !totals.data} error={totals.error} onRetry={totals.reload} label="totals">
            {access && (
              <div className="metrics">
                <Metric label="Requests, 24 h" value={access.last_24_hours.total} />
                <Metric label="Allowed, 24 h" value={access.last_24_hours.success} />
                <Metric label="Denied, 24 h" value={access.last_24_hours.denied} tone="burgundy" />
                <Metric label="Failed, 24 h" value={access.last_24_hours.failure} tone="copper" />
                <Metric label="Requests, 7 days" value={access.last_7_days.total} hint={`${fmtInt(access.all_time.total)} all time`} />
              </div>
            )}
          </LoadState>
          <section className="card">
            <div className="card-head"><h3>Alerts</h3></div>
            <Unavailable
              title="Security alerts are not available"
              detail="The backend has no alerting or incident detection yet. Denied and failed requests below are the real signals; filter by outcome to review them."
            />
            <Unavailable title="Approval requests are not available" detail="There is no emergency-unmask or approval workflow. An access request here is a read decision, not a request awaiting approval." />
          </section>
        </>
      )}

      <section className="card">
        <div className="toolbar">
          {mode === 'audit' && (
            <label className="field">
              <span>Event</span>
              <select className="input" value={eventType} onChange={(e) => setEventType(e.target.value)} aria-label="Filter by event type">
                <option value="">All events</option>
                {EVENT_TYPES.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}
              </select>
            </label>
          )}
          <label className="field">
            <span>Result</span>
            <select className="input" value={outcome} onChange={(e) => setOutcome(e.target.value)} aria-label="Filter by result">
              <option value="">All results</option>
              <option value="success">{mode === 'access' ? 'Allowed' : 'Success'}</option>
              <option value="denied">Denied</option>
              <option value="failure">Failed</option>
            </select>
          </label>
          <label className="field">
            <span>Actor role</span>
            <select className="input" value={role} onChange={(e) => setRole(e.target.value)} aria-label="Filter by role">
              <option value="">All roles</option>
              {ROLE_CODES.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Dataset</span>
            <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Filter by dataset">
              <option value="">All</option>
              {RESOURCES.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
          <label className="field">
            <span>{mode === 'audit' ? 'User id (actor or target)' : 'Actor user id'}</span>
            <input className="input" inputMode="numeric" value={userId} onChange={(e) => setUserId(e.target.value)} aria-label="User id" />
          </label>
          <label className="field"><span>From (UTC)</span><input className="input" type="date" value={since} onChange={(e) => setSince(e.target.value)} aria-label="From date" /></label>
          <label className="field"><span>To (UTC, inclusive)</span><input className="input" type="date" value={until} onChange={(e) => setUntil(e.target.value)} aria-label="To date" /></label>
          <button className="btn btn-ghost btn-sm" onClick={reset}>Clear filters</button>
        </div>
        {badUser && <div className="error" role="alert" style={{ marginBottom: 10 }}>User id must be a number; the filter is ignored until it is.</div>}
        <LoadState loading={events.loading && !events.data} error={events.error} onRetry={events.reload} label="events">
          {events.data && (
            <>
              <AuditTable events={events.data} />
              <KeysetPager
                cursors={cursors}
                count={events.data.length}
                nextCursor={events.data.length === LIMIT ? events.data[LIMIT - 1].id : null}
                onNewest={() => setCursors([])}
                onNewer={() => setCursors((c) => c.slice(0, -1))}
                onOlder={() => events.data && setCursors((c) => [...c, events.data![events.data!.length - 1].id])}
              />
            </>
          )}
        </LoadState>
        <p className="note">
          {mode === 'audit'
            ? 'Rows marked “security” are denials, failures and authentication or administration changes. The log is append-only in application code; it is not tamper-proof at the database level.'
            : 'Request ids correlate an event with server logs (X-Request-ID). Record ids are internal ids, never personal data.'}
        </p>
      </section>
    </Page>
  )
}

export function AccessRequests() {
  return <EventLog mode="access" />
}

export function AuditHistory() {
  return <EventLog mode="audit" />
}
