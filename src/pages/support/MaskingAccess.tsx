import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { KeyRound, Lock } from 'lucide-react'
import { Page, PageHeader, Badge } from '../../components/ui'
import { ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { AccessStatusBadge, Countdown } from '../../components/support'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { supportApi, type AccessRequest, type AccessStatus } from '../../services/support'
import { AccessRequestForm, type AccessFormClient } from './AccessForm'
import type { Page as PageOf } from '../../services/admin'

/** Requester-side endpoints (support and analyst clients both provide them). */
export interface RequestsClient extends AccessFormClient {
  accessRequests: (query: Record<string, string | number | undefined>, signal?: AbortSignal) => Promise<PageOf<AccessRequest>>
  withdraw: (id: number) => Promise<AccessRequest>
}

type Tab = 'masking' | 'requests'

export default function MaskingAccess() {
  const [params, setParams] = useSearchParams()
  const tab: Tab = params.get('tab') === 'requests' ? 'requests' : 'masking'
  const setTab = (t: Tab) => setParams(t === 'masking' ? {} : { tab: t }, { replace: true })
  return (
    <Page>
      <PageHeader eyebrow="Customer Support · Privacy" title="Masking & Access"
        sub="What your role sees, why, and your temporary access requests. Policies are set by administrators; you cannot change them here." />
      <div className="tabs" role="tablist" aria-label="Masking and access">
        <button role="tab" aria-selected={tab === 'masking'} className={`tab${tab === 'masking' ? ' on' : ''}`} onClick={() => setTab('masking')}>Effective Masking</button>
        <button role="tab" aria-selected={tab === 'requests'} className={`tab${tab === 'requests' ? ' on' : ''}`} onClick={() => setTab('requests')}>Access Requests</button>
      </div>
      {tab === 'masking' ? <EffectiveMasking /> : <Requests openNew={params.get('new') === '1'} highlight={Number(params.get('request')) || null} />}
    </Page>
  )
}

function EffectiveMasking() {
  const sources = useApi((s) => supportApi.sources(s), 'sources')
  const tables = sources.data?.[0]?.tables ?? []
  const [table, setTable] = useState('')
  const current = table || tables.find((t) => t.name === 'customers')?.name || tables[0]?.name || ''
  const masking = useApi((s) => (current ? supportApi.masking(current, s) : Promise.resolve(null)), `masking-${current}`)
  return (
    <section className="card">
      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} label="data sources">
        <div className="toolbar">
          <label className="field-inline"><span>Database</span><select disabled aria-label="Database"><option>{sources.data?.[0]?.label ?? '—'}</option></select></label>
          <label className="field-inline"><span>Table</span>
            <select value={current} onChange={(e) => setTable(e.target.value)} aria-label="Table">
              {tables.map((t) => <option key={t.name} value={t.name}>{t.label}</option>)}
            </select>
          </label>
          <RefreshButton onClick={masking.reload} loading={masking.loading} />
        </div>
        <LoadState loading={masking.loading && !masking.data} error={masking.error} onRetry={masking.reload} label="effective masking">
          {masking.data && (
            <>
              {masking.data.fields.every((f) => !f.allowed) && (
                <div className="unavailable"><Lock size={14} /><div><strong>No policy for your role on this table</strong><div className="muted small">Every field is denied by default until an administrator adds rules.</div></div></div>
              )}
              <div className="table-wrap">
                <table className="table compact">
                  <thead><tr><th>Field</th><th>Classification</th><th>Effect</th><th>Masking</th><th>Explanation</th></tr></thead>
                  <tbody>
                    {masking.data.fields.map((f) => (
                      <tr key={f.field}>
                        <td className="mono small">{f.field}</td>
                        <td className="small">{f.sensitivity ? <Badge tone="copper">{f.sensitivity}</Badge> : <span className="muted">not personal data</span>}</td>
                        <td>{f.allowed ? <Badge tone="green">allowed</Badge> : <Badge tone="burgundy">denied</Badge>}</td>
                        <td className="small">{f.allowed ? (f.strategy === 'none' ? 'none (full value)' : f.strategy) : '—'}{f.rule_id ? <div className="muted small">rule #{f.rule_id}</div> : null}</td>
                        <td className="small">{f.explanation}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted small">Passwords, PINs and session secrets are not part of any dataset and are never shown. Approved temporary access is listed under Access Requests.</p>
            </>
          )}
        </LoadState>
      </LoadState>
    </section>
  )
}

const STATUSES: ('' | AccessStatus)[] = ['', 'pending', 'approved', 'rejected', 'expired', 'revoked']

export function Requests({ openNew, highlight, client = supportApi, showCase = true, renderForm }: {
  openNew: boolean; highlight: number | null; client?: RequestsClient; showCase?: boolean
  /** Task 08: a workspace-specific request form (e.g. the investigator's, tied to a fraud case). */
  renderForm?: (done: { onCreated: (r: AccessRequest) => void; onCancel: () => void }) => React.ReactNode
}) {
  const [status, setStatus] = useState<'' | AccessStatus>('')
  const [offset, setOffset] = useState(0)
  const [form, setForm] = useState(openNew)
  const [created, setCreated] = useState<AccessRequest | null>(null)
  const list = useApi((s) => client.accessRequests({ status: status || undefined, limit: 20, offset }, s), `req-${status}-${offset}`)
  return (
    <>
      <section className="card">
        <div className="row between">
          <h3>Request Temporary Access</h3>
          {!form && <button className="btn btn-primary btn-sm" onClick={() => { setForm(true); setCreated(null) }}><KeyRound size={13} /> Request Temporary Access</button>}
        </div>
        {created && <div className="notice ok" role="status">Request #{created.id} submitted. It is pending: two different approvers must approve before anything is shown.</div>}
        {form && (renderForm
          ? renderForm({ onCancel: () => setForm(false), onCreated: (r) => { setCreated(r); setForm(false); list.reload() } })
          : <AccessRequestForm client={client} showCase={showCase} onCancel={() => setForm(false)} onCreated={(r) => { setCreated(r); setForm(false); list.reload() }} />)}
      </section>
      <section className="card">
        <div className="toolbar">
          <label className="field-inline"><span>Status</span>
            <select value={status} onChange={(e) => { setStatus(e.target.value as AccessStatus | ''); setOffset(0) }} aria-label="Request status">
              {STATUSES.map((s) => <option key={s} value={s}>{s || 'all'}</option>)}
            </select>
          </label>
          <RefreshButton onClick={list.reload} loading={list.loading} />
        </div>
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="access requests">
          <div className="request-cards">
            {list.data?.items.map((r) => <RequestCard key={r.id} r={r} highlight={r.id === highlight} onChanged={list.reload} client={client} />)}
          </div>
          {list.data && <Pager offset={offset} limit={20} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>
    </>
  )
}

function decision(d: 'approve' | 'reject' | null, who: number | null, at: string | null) {
  if (!d) return <span className="muted">awaiting decision</span>
  return <>{d === 'approve' ? <Badge tone="green">approved</Badge> : <Badge tone="burgundy">rejected</Badge>} <span className="small muted">approver #{who} · {fmtDate(at)}</span></>
}

function RequestCard({ r, highlight, onChanged, client }: { r: AccessRequest; highlight: boolean; onChanged: () => void; client: RequestsClient }) {
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const open = r.status === 'pending' || r.active
  return (
    <article className={`request-card${highlight ? ' highlight' : ''}`} aria-label={`Access request ${r.id}`}>
      <div className="row between">
        <strong>Request #{r.id}</strong>
        <AccessStatusBadge status={r.status} />
      </div>
      <div className="small"><span className="mono">{humanize(r.resource)} #{r.record_id}</span> · fields: <span className="mono">{r.fields.join(', ')}</span> · {r.requested_minutes} min</div>
      <div className="small muted">Reason: {r.reason}</div>
      {r.ticket_id && <div className="small muted">Related case #{r.ticket_id}</div>}
      <dl className="kv small">
        <dt>Approver 1</dt><dd>{decision(r.approver1_decision, r.approver1_user_id, r.approver1_at)}</dd>
        <dt>Approver 2</dt><dd>{decision(r.approver2_decision, r.approver2_user_id, r.approver2_at)}</dd>
        <dt>Approvals</dt><dd>{r.approvals} of 2</dd>
        {r.granted_at && <><dt>Access started</dt><dd>{fmtDate(r.granted_at)}</dd></>}
        {r.expires_at && <><dt>Expires</dt><dd>{fmtDate(r.expires_at)} {r.active && <>· <Countdown seconds={r.seconds_remaining} /></>}</dd></>}
        {r.revoked_at && <><dt>Revoked</dt><dd>{fmtDate(r.revoked_at)}</dd></>}
        {r.decision_reason && <><dt>Decision note</dt><dd>{r.decision_reason}</dd></>}
      </dl>
      {r.active && <p className="ok small">Active: open the record in Customer Records to see the approved fields.</p>}
      {fail && <ErrorBox error={fail} />}
      {open && (
        <button className="btn btn-ghost btn-sm" disabled={busy} onClick={async () => {
          setBusy(true); setFail(null)
          try { await client.withdraw(r.id); onChanged() } catch (e) { setFail(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'Could not withdraw.')) } finally { setBusy(false) }
        }}>{r.active ? 'End access now' : 'Withdraw request'}</button>
      )}
    </article>
  )
}
