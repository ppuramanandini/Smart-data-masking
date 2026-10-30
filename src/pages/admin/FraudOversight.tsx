import { useState } from 'react'
import { ShieldPlus } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Confirm, ErrorBox, LoadState, Pager, RefreshButton, fmtDate } from '../../components/admin'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { fraudAdminApi, type Priority } from '../../services/fraud'
import { CaseStatusBadge, EligibilityBadge, PriorityTag } from '../fraud/common'

// Task 08: administrator oversight of fraud investigations. Create cases from open fraud alerts (preview first), assign
// them to active fraud investigators or back to the queue, change priority. The administrator never executes an
// investigation or decides a case; those actions do not exist on this page or in the administrator's permissions.

const LIMIT = 25

export default function FraudOversight() {
  const [offset, setOffset] = useState(0)
  const [tick, setTick] = useState(0)
  const [preview, setPreview] = useState<{ would_create: number; investigators: number } | null>(null)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [notice, setNotice] = useState('')
  const list = useApi((s) => fraudAdminApi.cases({ limit: LIMIT, offset }, s), `afc-${offset}-${tick}`)
  const people = useApi((s) => fraudAdminApi.investigators(s), 'afc-investigators')
  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true); setFail(null)
    try { await fn(); if (done) setNotice(done); setTick((t) => t + 1) } catch (e) { setFail(e instanceof ApiError ? e : null) } finally { setBusy(false) }
  }
  return (
    <Page>
      <PageHeader eyebrow="Administrator · Fraud" title="Fraud Oversight"
        sub="Investigation cases created from fraud alerts, their assignment and priority. Executions and decisions belong to the assigned investigator."
        right={<div className="row gap-sm"><RefreshButton onClick={() => setTick((t) => t + 1)} loading={list.loading} />
          <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => run(async () => setPreview(await fraudAdminApi.create(false, 'round_robin')))}><ShieldPlus size={13} /> Create cases from alerts</button></div>} />
      {notice && <div className="ok-box" role="status" style={{ marginBottom: 12 }}>{notice}</div>}
      {fail && <ErrorBox error={fail} />}
      <section className="card">
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="fraud cases">
          <div className="table-wrap"><table className="table compact" aria-label="Fraud cases">
            <thead><tr><th>Ticket</th><th>Description</th><th>Priority</th><th>Status</th><th>Eligibility</th><th>Assigned investigator</th><th>Updated</th></tr></thead>
            <tbody>{list.data?.items.map((c) => (
              <tr key={c.id}>
                <td className="mono small">{c.case_ref}</td>
                <td className="small">{c.title}</td>
                <td><select value={c.priority} disabled={busy} aria-label={`Priority of ${c.case_ref}`} onChange={(e) => run(() => fraudAdminApi.update(c.id, { priority: e.target.value as Priority }), `Priority of ${c.case_ref} saved.`)}>
                  {['critical', 'high', 'medium', 'low'].map((p) => <option key={p} value={p}>{p}</option>)}</select> <PriorityTag p={c.priority} /></td>
                <td><CaseStatusBadge s={c.status} /></td>
                <td><EligibilityBadge e={c.eligibility} /></td>
                <td><select value={c.assigned_to_user_id ?? ''} disabled={busy || c.status === 'queued' || c.status === 'running'} aria-label={`Assignee of ${c.case_ref}`}
                  onChange={(e) => run(() => fraudAdminApi.update(c.id, e.target.value ? { assigned_to_user_id: Number(e.target.value) } : { unassign: true }), `Assignment of ${c.case_ref} saved.`)}>
                  <option value="">— unassigned —</option>{people.data?.map((p) => <option key={p.id} value={p.id}>{p.full_name}</option>)}</select></td>
                <td className="small nowrap">{fmtDate(c.updated_at)}</td>
              </tr>
            ))}</tbody>
          </table></div>
          {list.data && <Pager offset={offset} limit={LIMIT} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>
      {preview && (
        <Confirm title="Create investigation cases" confirmLabel={`Create ${preview.would_create} case(s)`} busy={busy} onCancel={() => setPreview(null)}
          onConfirm={() => run(async () => { const r = await fraudAdminApi.create(true, 'round_robin'); setPreview(null); setNotice(`${r.created} case(s) created and assigned round-robin.`) })}>
          <p>{preview.would_create} open fraud alert(s) have no case yet. One case is created per alert and assigned round-robin to {preview.investigators} active fraud investigator(s). Existing cases are not changed.</p>
        </Confirm>
      )}
    </Page>
  )
}
