import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CheckCheck } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { ErrorBox, KeysetPager, LoadState, OutcomeBadge, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { NotificationList } from '../../components/support'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { notificationsApi, supportApi, type ActivityItem } from '../../services/support'

const ACTION: Record<string, string> = {
  data_access: 'Record search / view', blind_check: 'Blind check', note_added: 'Note', task_updated: 'Task status',
  followup_scheduled: 'Follow-up scheduled', access_requested: 'Temporary-access request', access_revoked: 'Access ended',
  ai_request: 'AI assistant', login_succeeded: 'Sign-in', logout: 'Sign-out', access_denied: 'Denied operation',
}

export default function SupportActivity() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'activity' ? 'activity' : 'notifications'
  return (
    <Page>
      <PageHeader eyebrow="Customer Support · Activity" title="Notifications & Activity"
        sub="Persisted notifications for you, and your own actions as recorded by the server's audit log." />
      <div className="tabs" role="tablist" aria-label="Notifications and activity">
        <button role="tab" aria-selected={tab === 'notifications'} className={`tab${tab === 'notifications' ? ' on' : ''}`} onClick={() => setParams({}, { replace: true })}>Notifications</button>
        <button role="tab" aria-selected={tab === 'activity'} className={`tab${tab === 'activity' ? ' on' : ''}`} onClick={() => setParams({ tab: 'activity' }, { replace: true })}>My Activity</button>
      </div>
      {tab === 'notifications' ? <Notifications /> : <MyActivity />}
    </Page>
  )
}

export function Notifications() {
  const [unread, setUnread] = useState(false)
  const list = useApi((s) => notificationsApi.list({ unread_only: unread, limit: 50 }, s), `notes-${unread}`)
  const [fail, setFail] = useState<ApiError | null>(null)
  return (
    <section className="card">
      <div className="toolbar">
        <label className="check small"><input type="checkbox" checked={unread} onChange={(e) => setUnread(e.target.checked)} /> Unread only</label>
        <span className="muted small grow">{list.data ? `${list.data.unread_count} unread` : ''}</span>
        <button className="btn btn-ghost btn-sm" disabled={!list.data?.unread_count} onClick={async () => {
          setFail(null)
          try { await notificationsApi.readAll(); list.reload() } catch (e) { setFail(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'Could not update.')) }
        }}><CheckCheck size={13} /> Mark all read</button>
        <RefreshButton onClick={list.reload} loading={list.loading} />
      </div>
      {fail && <ErrorBox error={fail} />}
      <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} label="notifications">
        {list.data && <NotificationList items={list.data.items} onChanged={list.reload} />}
      </LoadState>
    </section>
  )
}

function details(i: ActivityItem): string {
  const parts = [i.resource ? `${humanize(i.resource)}${i.record_id ? ` #${i.record_id}` : ''}` : null, i.reason].filter(Boolean)
  return parts.join(' · ') || '—'
}

function MyActivity() {
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const [outcome, setOutcome] = useState('')
  const [cursors, setCursors] = useState<number[]>([])
  const before = cursors[cursors.length - 1]
  const list = useApi((s) => supportApi.activity({ q: term || undefined, outcome: outcome || undefined, limit: 50, before_id: before }, s), `act-${term}-${outcome}-${before}`)
  return (
    <section className="card">
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setTerm(q.trim()); setCursors([]) }}>
        <input className="input grow" value={q} onChange={(e) => setQ(e.target.value)} maxLength={64} placeholder="Search by action (e.g. blind, note) or table" aria-label="Search activity" />
        <label className="field-inline"><span>Outcome</span>
          <select value={outcome} onChange={(e) => { setOutcome(e.target.value); setCursors([]) }} aria-label="Outcome">
            <option value="">all</option><option value="success">success</option><option value="denied">denied</option><option value="failure">failed</option>
          </select>
        </label>
        <button className="btn btn-ghost btn-sm" type="submit">Search</button>
      </form>
      <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="activity">
        <div className="table-wrap">
          <table className="table compact">
            <thead><tr><th>Time</th><th>Action</th><th>Resource</th><th>Outcome</th><th>Details</th></tr></thead>
            <tbody>
              {list.data?.items.map((i) => (
                <tr key={i.id}>
                  <td className="nowrap small">{fmtDate(i.occurred_at)}</td>
                  <td>{ACTION[i.event_type] ?? humanize(i.event_type)}<div className="muted small mono">{i.event_type}</div></td>
                  <td className="small mono">{i.resource ?? '—'}</td>
                  <td><OutcomeBadge outcome={i.outcome} /></td>
                  <td className="small mono">{details(i)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {list.data && (
          <KeysetPager cursors={cursors} nextCursor={list.data.next_before_id} count={list.data.items.length}
            onNewest={() => setCursors([])} onNewer={() => setCursors((c) => c.slice(0, -1))}
            onOlder={() => list.data?.next_before_id && setCursors((c) => [...c, list.data!.next_before_id!])} />
        )}
      </LoadState>
    </section>
  )
}
