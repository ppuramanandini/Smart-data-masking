import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Page, PageHeader } from '../../components/ui'
import { KeysetPager, LoadState, OutcomeBadge, fmtDate, humanize } from '../../components/admin'
import { useApi } from '../../services/useApi'
import { analystApi } from '../../services/analyst'
import { Notifications } from '../support/Activity'

const ACTIONS: [string, string][] = [
  ['', 'all actions'], ['query_run', 'Query execution'], ['visualization', 'Visualization'], ['data_export', 'Export'],
  ['blind_check', 'Blind check'], ['access_requested', 'Access request'], ['query_saved', 'Saved-query operation'],
  ['data_access', 'Record view'], ['ai_request', 'AI assistant'], ['login_succeeded', 'Sign-in'],
]
const LABEL = Object.fromEntries(ACTIONS.filter(([k]) => k))

export default function AnalystActivity() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'activity' ? 'activity' : 'notifications'
  return (
    <Page>
      <PageHeader eyebrow="Data Analyst · Activity" title="Notifications & Activity"
        sub="Persisted notifications for you, and your own actions as recorded by the server's audit log (reason codes only, never values or SQL)." />
      <div className="tabs" role="tablist" aria-label="Notifications and activity">
        <button role="tab" aria-selected={tab === 'notifications'} className={`tab${tab === 'notifications' ? ' on' : ''}`} onClick={() => setParams({}, { replace: true })}>Notifications</button>
        <button role="tab" aria-selected={tab === 'activity'} className={`tab${tab === 'activity' ? ' on' : ''}`} onClick={() => setParams({ tab: 'activity' }, { replace: true })}>My Activity</button>
      </div>
      {tab === 'notifications' ? <Notifications /> : <MyActivity />}
    </Page>
  )
}

function MyActivity() {
  const [form, setForm] = useState({ q: '', action: '', source: '', outcome: '', since: '', until: '' })
  const [applied, setApplied] = useState(form)
  const [cursors, setCursors] = useState<number[]>([])
  const before = cursors[cursors.length - 1]
  const query = {
    q: applied.q || undefined, action: applied.action || undefined, source: applied.source || undefined, outcome: applied.outcome || undefined,
    since: applied.since ? `${applied.since}T00:00:00` : undefined, until: applied.until ? `${applied.until}T23:59:59` : undefined,
    limit: 50, before_id: before,
  }
  const list = useApi((s) => analystApi.activity(query, s), JSON.stringify(query))
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm((f) => ({ ...f, [k]: e.target.value }))
  return (
    <section className="card">
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setApplied(form); setCursors([]) }} aria-label="Activity filters">
        <input className="input grow" value={form.q} onChange={set('q')} maxLength={64} placeholder="Search action, table or record id" aria-label="Search activity" />
        <label className="field-inline"><span>Action</span><select value={form.action} onChange={set('action')} aria-label="Action">{ACTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="field-inline"><span>Source</span><select value={form.source} onChange={set('source')} aria-label="Source">
          <option value="">all</option><option value="customers">customers</option><option value="transactions">transactions</option><option value="loans">loans</option></select></label>
        <label className="field-inline"><span>Outcome</span><select value={form.outcome} onChange={set('outcome')} aria-label="Outcome">
          <option value="">all</option><option value="success">success</option><option value="denied">denied</option><option value="failure">failed</option></select></label>
        <label className="field-inline"><span>From</span><input className="input" type="date" value={form.since} onChange={set('since')} aria-label="From date" /></label>
        <label className="field-inline"><span>To</span><input className="input" type="date" value={form.until} onChange={set('until')} aria-label="To date" /></label>
        <button className="btn btn-ghost btn-sm" type="submit">Apply</button>
      </form>
      <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="activity">
        <div className="table-wrap">
          <table className="table compact" aria-label="My activity">
            <thead><tr><th>Time</th><th>Action</th><th>Source</th><th>Outcome</th><th>Details</th></tr></thead>
            <tbody>
              {list.data?.items.map((i) => (
                <tr key={i.id}>
                  <td className="nowrap small">{fmtDate(i.occurred_at)}</td>
                  <td>{LABEL[i.event_type] ?? humanize(i.event_type)}<div className="muted small mono">{i.event_type}</div></td>
                  <td className="small mono">{i.resource ?? '—'}</td>
                  <td><OutcomeBadge outcome={i.outcome} /></td>
                  <td className="small mono">{[i.operation, i.record_id ? `#${i.record_id}` : null, i.reason].filter(Boolean).join(' · ') || '—'}</td>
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
