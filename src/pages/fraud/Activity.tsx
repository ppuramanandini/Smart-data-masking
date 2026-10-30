import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Page, PageHeader } from '../../components/ui'
import { KeysetPager, LoadState, OutcomeBadge, fmtDate, humanize } from '../../components/admin'
import { useApi } from '../../services/useApi'
import { fraudApi } from '../../services/fraud'
import { Notifications } from '../support/Activity'

const ACTIONS: [string, string][] = [
  ['', 'all actions'], ['investigation_run', 'Investigation execution'], ['batch_run', 'Batch execution'], ['case_updated', 'Ticket change'],
  ['knowledge_document', 'Knowledge document'], ['knowledge_search', 'Knowledge retrieval'], ['access_requested', 'Access request'],
  ['data_access', 'Evidence view'], ['ai_request', 'AI assistant'], ['login_succeeded', 'Sign-in'],
]
const SOURCES: [string, string][] = [
  ['', 'all'], ['fraud_cases', 'tickets'], ['investigation_batches', 'batches'], ['knowledge_documents', 'knowledge documents'],
  ['knowledge_chunks', 'knowledge retrieval'], ['transactions', 'transactions'], ['customers', 'customers'], ['fraud_alerts', 'fraud alerts'],
]
const LABEL = Object.fromEntries(ACTIONS.filter(([k]) => k))

export default function FraudActivity() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'activity' ? 'activity' : 'notifications'
  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · Activity" title="Notifications & Activity"
        sub="Your persisted notifications, and your own actions as recorded by the server's audit log (references and reason codes only: never personal data, prompts or evidence values)." />
      <div className="tabs" role="tablist" aria-label="Notifications and activity">
        <button role="tab" aria-selected={tab === 'notifications'} className={`tab${tab === 'notifications' ? ' on' : ''}`} onClick={() => setParams({}, { replace: true })}>Notifications</button>
        <button role="tab" aria-selected={tab === 'activity'} className={`tab${tab === 'activity' ? ' on' : ''}`} onClick={() => setParams({ tab: 'activity' }, { replace: true })}>My Activity</button>
      </div>
      {tab === 'notifications' ? <Notifications /> : <MyActivity />}
    </Page>
  )
}

function MyActivity() {
  const [form, setForm] = useState({ action: '', source: '', outcome: '', since: '', until: '' })
  const [applied, setApplied] = useState(form)
  const [cursors, setCursors] = useState<number[]>([])
  const before = cursors[cursors.length - 1]
  const query = {
    action: applied.action || undefined, source: applied.source || undefined, outcome: applied.outcome || undefined,
    since: applied.since ? `${applied.since}T00:00:00` : undefined, until: applied.until ? `${applied.until}T23:59:59` : undefined, limit: 50, before_id: before,
  }
  const list = useApi((s) => fraudApi.activity(query, s), JSON.stringify(query))
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm((f) => ({ ...f, [k]: e.target.value }))
  return (
    <section className="card">
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setApplied(form); setCursors([]) }} aria-label="Activity filters">
        <label className="field-inline"><span>Action</span><select value={form.action} onChange={set('action')} aria-label="Action">{ACTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="field-inline"><span>Source</span><select value={form.source} onChange={set('source')} aria-label="Source">{SOURCES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="field-inline"><span>Outcome</span><select value={form.outcome} onChange={set('outcome')} aria-label="Outcome">
          <option value="">all</option><option value="success">success</option><option value="denied">denied</option><option value="failure">failed</option></select></label>
        <label className="field-inline"><span>From</span><input className="input" type="date" value={form.since} onChange={set('since')} aria-label="From date" /></label>
        <label className="field-inline"><span>To</span><input className="input" type="date" value={form.until} onChange={set('until')} aria-label="To date" /></label>
        <button className="btn btn-ghost btn-sm" type="submit">Apply</button>
      </form>
      <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="activity">
        <div className="table-wrap"><table className="table compact" aria-label="My activity">
          <thead><tr><th>Time</th><th>Action</th><th>Ticket / record</th><th>Source</th><th>Outcome</th><th>Details</th></tr></thead>
          <tbody>{list.data?.items.map((i) => (
            <tr key={i.id}>
              <td className="nowrap small">{fmtDate(i.occurred_at)}</td>
              <td>{LABEL[i.event_type] ?? humanize(i.event_type)}<div className="muted small mono">{i.event_type}</div></td>
              <td className="small mono">{i.record_id ? `#${i.record_id}` : '—'}</td>
              <td className="small mono">{i.resource ?? '—'}</td>
              <td><OutcomeBadge outcome={i.outcome} /></td>
              <td className="small mono">{[i.operation, i.reason].filter(Boolean).join(' · ') || '—'}</td>
            </tr>
          ))}</tbody>
        </table></div>
        {list.data && <KeysetPager cursors={cursors} nextCursor={list.data.next_before_id} count={list.data.items.length}
          onNewest={() => setCursors([])} onNewer={() => setCursors((c) => c.slice(0, -1))} onOlder={() => list.data?.next_before_id && setCursors((c) => [...c, list.data!.next_before_id!])} />}
      </LoadState>
    </section>
  )
}
