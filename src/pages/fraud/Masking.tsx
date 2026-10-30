import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { KeyRound, Loader2, Lock } from 'lucide-react'
import { Badge, Page, PageHeader } from '../../components/ui'
import { ErrorBox, LoadState, RefreshButton, fmtDate } from '../../components/admin'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { fraudApi } from '../../services/fraud'
import type { AccessRequest } from '../../services/support'
import { Requests } from '../support/MaskingAccess'

// Task 08: the investigator's effective masking (the saved policy, as the server applies it) and temporary evidence
// access through the SAME dual-approval engine as Support and Analyst: two different administrators, never the
// requester, at most 30 minutes on the server clock, revocable, scoped to one record, optionally tied to an own ticket.

const yes = (v: boolean) => (v ? <Badge tone="green">yes</Badge> : <Badge tone="neutral">no</Badge>)

export default function FraudMasking() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'requests' ? 'requests' : 'masking'
  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · Privacy" title="Masking & Access"
        sub="What your role may see, filter, aggregate and export, and your temporary evidence access requests." />
      <div className="tabs" role="tablist" aria-label="Masking and access">
        <button role="tab" aria-selected={tab === 'masking'} className={`tab${tab === 'masking' ? ' on' : ''}`} onClick={() => setParams({}, { replace: true })}>Effective Masking</button>
        <button role="tab" aria-selected={tab === 'requests'} className={`tab${tab === 'requests' ? ' on' : ''}`} onClick={() => setParams({ tab: 'requests' }, { replace: true })}>Access Requests</button>
      </div>
      {tab === 'masking' ? <Effective /> : (
        <Requests client={fraudApi} showCase={false} openNew={params.get('new') === '1'} highlight={Number(params.get('request')) || null}
          renderForm={(done) => <EvidenceAccessForm {...done} table={params.get('table') ?? undefined} recordId={Number(params.get('record')) || null} caseId={Number(params.get('case')) || null} />} />
      )}
    </Page>
  )
}

function Effective() {
  const sources = useApi((s) => fraudApi.sources(s), 'fraud-sources')
  const tables = sources.data?.[0]?.tables ?? []
  const [table, setTable] = useState('')
  const current = table || tables[0]?.name || ''
  const m = useApi((s) => (current ? fraudApi.masking(current, s) : Promise.resolve(null)), `fmask-${current}`)
  return (
    <section className="card">
      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} empty={!!sources.data && !tables.length} label="permitted tables">
        <div className="toolbar">
          <label className="field-inline"><span>Database</span><select disabled aria-label="Database"><option>{sources.data?.[0]?.label}</option></select></label>
          <label className="field-inline"><span>Table</span><select value={current} onChange={(e) => setTable(e.target.value)} aria-label="Table">{tables.map((t) => <option key={t.name} value={t.name}>{t.label}</option>)}</select></label>
          <RefreshButton onClick={m.reload} loading={m.loading} />
        </div>
        <LoadState loading={m.loading && !m.data} error={m.error} onRetry={m.reload} label="effective masking">
          {m.data && (
            <>
              {m.data.fields.every((f) => !f.allowed) && <div className="unavailable"><Lock size={14} /><div><strong>No policy for your role on this table</strong><div className="muted small">Every field is denied by default.</div></div></div>}
              <div className="table-wrap"><table className="table compact" aria-label="Effective masking">
                <thead><tr><th>Field</th><th>Example (synthetic)</th><th>Masking</th><th>Query</th><th>Filter</th><th>Aggregate</th><th>Export</th><th>Why</th><th>Policy updated</th></tr></thead>
                <tbody>{m.data.fields.map((f) => (
                  <tr key={f.field}>
                    <td className="mono small">{f.field}{f.sensitivity && <> <Badge tone="copper">{f.sensitivity}</Badge></>}</td>
                    <td className="mono small">{f.example ?? '—'}</td>
                    <td className="small">{f.allowed ? (f.strategy === 'none' ? 'none (full value)' : f.strategy) : 'denied'}{f.rule_id ? <div className="muted">rule #{f.rule_id}</div> : null}</td>
                    <td>{yes(f.query_permitted)}</td><td>{yes(f.filter_permitted)}</td><td>{yes(f.aggregate_permitted)}</td><td>{yes(f.export_permitted)}</td>
                    <td className="small">{f.explanation}<div className="muted">{f.classification}</div></td>
                    <td className="small nowrap">{fmtDate(f.policy_updated_at)}</td>
                  </tr>
                ))}</tbody>
              </table></div>
              <p className="muted small">{m.data.example_note} The investigation checks use only fields you see unmasked; a masked required field puts a ticket in Awaiting Evidence.</p>
            </>
          )}
        </LoadState>
      </LoadState>
    </section>
  )
}

function EvidenceAccessForm({ onCreated, onCancel, table: t0, recordId, caseId }: {
  onCreated: (r: AccessRequest) => void; onCancel: () => void; table?: string; recordId: number | null; caseId: number | null
}) {
  const options = useApi((s) => fraudApi.requestable(s), 'fraud-requestable')
  const mine = useApi((s) => fraudApi.cases({ assigned: 'me', limit: 100 }, s), 'fraud-my-cases')
  const [table, setTable] = useState(t0 ?? 'customers')
  const [record, setRecord] = useState(recordId ? String(recordId) : '')
  const [ticket, setTicket] = useState(caseId ? String(caseId) : '')
  const [fields, setFields] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const [purpose, setPurpose] = useState('')
  const [minutes, setMinutes] = useState(30)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const available = options.data?.find((o) => o.resource === table)?.fields ?? []
  const toggle = (f: string) => setFields((cur) => (cur.includes(f) ? cur.filter((x) => x !== f) : [...cur, f].slice(0, 10)))
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setFail(null)
    try {
      onCreated(await fraudApi.requestAccess({ table, record_id: Number(record), fields, reason: reason.trim(), minutes, fraud_case_id: ticket ? Number(ticket) : null, purpose: purpose.trim() || null }))
    } catch (err) { setFail(err instanceof ApiError ? err : null) } finally { setBusy(false) }
  }
  return (
    <form onSubmit={submit} className="stack-sm" aria-label="Temporary evidence access request">
      {fail && <ErrorBox error={fail} />}
      <div className="form-grid">
        <label className="field"><span>Ticket</span><select value={ticket} onChange={(e) => setTicket(e.target.value)} aria-label="Ticket">
          <option value="">— none —</option>{mine.data?.items.map((c) => <option key={c.id} value={c.id}>{c.case_ref} · {c.customer_ref ?? `customer #${c.customer_id}`}</option>)}</select></label>
        <label className="field"><span>Table</span><select value={table} onChange={(e) => { setTable(e.target.value); setFields([]) }} aria-label="Evidence table">
          {options.data?.map((o) => <option key={o.resource} value={o.resource}>{o.resource}</option>)}</select></label>
        <label className="field"><span>Record id</span><input className="input" inputMode="numeric" value={record} onChange={(e) => setRecord(e.target.value.replace(/\D/g, ''))} aria-label="Record id" /></label>
        <label className="field"><span>Minutes (max 30)</span><input className="input" type="number" min={1} max={30} value={minutes} onChange={(e) => setMinutes(Math.min(30, Math.max(1, Number(e.target.value) || 1)))} aria-label="Minutes" /></label>
      </div>
      <div className="field-picks" aria-label="Requested fields">{available.map((f) => <label key={f} className="check small"><input type="checkbox" checked={fields.includes(f)} onChange={() => toggle(f)} /> {f}</label>)}</div>
      <textarea className="input" rows={2} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Business reason (at least 10 characters)" aria-label="Business reason" />
      <input className="input" maxLength={200} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="Evidence purpose (e.g. verify the customer by phone)" aria-label="Evidence purpose" />
      <p className="muted small">Nothing is shown until two different administrators approve. Access ends at expiry (server time) or on revocation, and covers only this record and these fields.</p>
      <div className="row gap-sm">
        <button className="btn btn-primary btn-sm" disabled={busy || !record || !fields.length || reason.trim().length < 10}>{busy ? <Loader2 size={13} className="spin" /> : <KeyRound size={13} />} Submit request</button>
        <button className="btn btn-ghost btn-sm" type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}
