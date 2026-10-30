import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Ban, CheckCircle2, Circle, CircleDashed, FileSearch, Loader2, Pause, Play, PlayCircle, RotateCcw, Sparkles, X, XCircle } from 'lucide-react'
import { Badge, Page, PageHeader } from '../../components/ui'
import { Confirm, Drawer, ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { Masked } from '../../components/support'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import {
  EXECUTION_EVENTS, fraudApi, newKey, subscribe, type Batch, type BatchPlan, type CaseDetail, type ExecEvent, type Execution, type FraudCase,
} from '../../services/fraud'
import { CATEGORIES, CaseStatusBadge, ELIGIBILITY_LABELS, EligibilityBadge, OutcomeBadge, PriorityTag, STATUSES, duration } from './common'

// Task 08: the central Fraud Investigator page. Everything about an investigation happens here: filters, the ticket
// table, opening a ticket, individual Agent Execute, sequential batches, live progress and the resolution. The browser
// only REQUESTS work and DISPLAYS persisted state: the backend worker executes, the server decides eligibility (again on
// every request) and the panels are driven by the persisted event stream (Server-Sent Events, polling as a fallback).

const LIMIT = 25
const STEPS: [string, string, string[]][] = [
  ['evidence', 'Load Case Evidence', ['evidence.loaded']],
  ['knowledge', 'Retrieve Applicable Policy', ['knowledge.retrieval.completed']],
  ['checks', 'Run Transaction Checks', ['evaluation.started']],
  ['evaluation', 'Evaluate Result', ['evaluation.completed']],
  ['finalize', 'Update Ticket', ['ticket.updated', 'execution.completed']],
]
const TERMINAL = new Set(['completed', 'failed', 'cancelled'])
/** Milliseconds between two server timestamps (naive UTC); a running batch is measured up to now. */
const elapsed = (from: string, to: string | null) => Math.max(0, Date.parse((to ?? new Date().toISOString().slice(0, 19)) + 'Z') - Date.parse(from + 'Z'))
const errOf = (e: unknown) => (e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The request could not be completed.'))

type Filters = { q: string; priority: string; eligibility: string; status: string; assigned: string; category: string; since: string; until: string }
const EMPTY: Filters = { q: '', priority: '', eligibility: '', status: '', assigned: '', category: '', since: '', until: '' }

export default function FraudTickets() {
  const [params, setParams] = useSearchParams()
  const [form, setForm] = useState<Filters>(EMPTY)
  const [applied, setApplied] = useState<Filters>(EMPTY)
  const [offset, setOffset] = useState(0)
  const [tick, setTick] = useState(0)
  const [selected, setSelected] = useState<number[]>([])
  const [plan, setPlan] = useState<BatchPlan | null>(null)
  const [planKey, setPlanKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const execId = Number(params.get('execution')) || null
  const batchId = Number(params.get('batch')) || null
  const caseId = Number(params.get('case')) || null

  const query = {
    q: applied.q || undefined, priority: applied.priority || undefined, eligibility: applied.eligibility || undefined, status: applied.status || undefined,
    assigned: applied.assigned || undefined, category: applied.category || undefined,
    since: applied.since ? `${applied.since}T00:00:00` : undefined, until: applied.until ? `${applied.until}T23:59:59` : undefined, limit: LIMIT, offset,
  }
  const list = useApi((s) => fraudApi.cases(query, s), JSON.stringify(query) + tick)
  const refresh = useCallback(() => setTick((t) => t + 1), [])
  // Reconnect to a batch still in progress after a page refresh (state is on the server).
  const mine = useApi((s) => fraudApi.batches(s), 'my-batches')
  useEffect(() => {
    const active = mine.data?.find((b) => b.status === 'running' || b.status === 'paused')
    if (active && !batchId) setParams((p) => { const n = new URLSearchParams(p); n.set('batch', String(active.id)); return n }, { replace: true })
  }, [mine.data, batchId, setParams])

  const setParam = (k: string, v: number | null) => setParams((p) => { const n = new URLSearchParams(p); if (v) n.set(k, String(v)); else n.delete(k); return n })
  const set = (k: keyof Filters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm((f) => ({ ...f, [k]: e.target.value }))
  const rows = list.data?.items ?? []
  const allOnPage = rows.length > 0 && rows.every((r) => selected.includes(r.id))
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))

  const execute = async (c: FraudCase) => {
    setFail(null)
    try {
      const ex = await fraudApi.execute(c.id, newKey('exec'))
      setParam('execution', ex.id)
      refresh()
    } catch (e) { setFail(errOf(e)); refresh() }
  }
  const validate = async () => {
    setBusy(true); setFail(null)
    try { setPlan(await fraudApi.validateBatch(selected)); setPlanKey(newKey('batch')) } catch (e) { setFail(errOf(e)) } finally { setBusy(false) }
  }
  const startBatch = async () => {
    if (!plan) return
    setBusy(true); setFail(null)
    try {
      const b = await fraudApi.startBatch(selected, planKey) // the same key if this click is repeated: no second batch
      setPlan(null); setSelected([]); setParam('batch', b.id); refresh()
    } catch (e) { setFail(errOf(e)); setPlan(null) } finally { setBusy(false) }
  }

  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · Investigations" title="Investigation Tickets"
        sub="Open a ticket, run the approved investigation workflow on an eligible ticket, or run several one after the other. Eligibility is decided by the server; execution happens on the server."
        right={<div className="row gap-sm"><RefreshButton onClick={refresh} loading={list.loading} />
          <button className="btn btn-primary btn-sm" disabled={!selected.length || busy} onClick={validate}>{busy ? <Loader2 size={13} className="spin" /> : <PlayCircle size={13} />} Run Selected Agents{selected.length ? ` (${selected.length})` : ''}</button></div>} />

      {fail && <div style={{ marginBottom: 12 }}><ErrorBox error={fail} title="The server refused this action" /></div>}
      {execId && <ExecutionPanel key={execId} id={execId} onClose={() => setParam('execution', null)} onChanged={refresh} onRetry={(ex) => setParam('execution', ex)} />}
      {batchId && <BatchPanel key={batchId} id={batchId} onClose={() => setParam('batch', null)} onChanged={refresh} onOpenExecution={(id) => setParam('execution', id)} />}

      <section className="card" aria-label="Ticket filters">
        <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setApplied(form); setOffset(0) }} aria-label="Filters">
          <input className="input grow" value={form.q} onChange={set('q')} maxLength={64} placeholder="Search ticket ID or description" aria-label="Search tickets" />
          <label className="field-inline"><span>Priority</span><select value={form.priority} onChange={set('priority')} aria-label="Priority">
            <option value="">all</option>{['critical', 'high', 'medium', 'low'].map((p) => <option key={p} value={p}>{p}</option>)}</select></label>
          <label className="field-inline"><span>Eligibility</span><select value={form.eligibility} onChange={set('eligibility')} aria-label="Eligibility">
            <option value="">all</option>{Object.entries(ELIGIBILITY_LABELS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label className="field-inline"><span>Status</span><select value={form.status} onChange={set('status')} aria-label="Status">
            <option value="">all</option>{STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}</select></label>
          <label className="field-inline"><span>Assigned</span><select value={form.assigned} onChange={set('assigned')} aria-label="Assigned investigator">
            <option value="">me + unassigned</option><option value="me">me</option><option value="unassigned">unassigned</option></select></label>
          <label className="field-inline"><span>Category</span><select value={form.category} onChange={set('category')} aria-label="Fraud category">
            {CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <label className="field-inline"><span>From</span><input className="input" type="date" value={form.since} onChange={set('since')} aria-label="Created from" /></label>
          <label className="field-inline"><span>To</span><input className="input" type="date" value={form.until} onChange={set('until')} aria-label="Created to" /></label>
          <button className="btn btn-ghost btn-sm" type="submit">Apply</button>
          <button className="btn btn-ghost btn-sm" type="button" onClick={() => { setForm(EMPTY); setApplied(EMPTY); setOffset(0) }}>Reset</button>
        </form>
        {list.data && (
          <div className="row gap-sm" aria-label="Eligibility counts">
            {Object.entries(ELIGIBILITY_LABELS).map(([k, [l]]) => <span key={k} className="chip">{l}: {list.data!.eligibility_counts[k as keyof typeof list.data.eligibility_counts] ?? 0}</span>)}
            {list.data.masked_evidence_fields.length > 0 && <span className="muted small">Masked evidence for your role: {list.data.masked_evidence_fields.join(', ')}</span>}
          </div>
        )}
      </section>

      <section className="card" aria-label="Investigation tickets">
        {selected.length > 0 && <div className="notice"><strong>{selected.length}</strong> ticket(s) selected. The server re-validates each one before anything runs.<button className="btn btn-ghost btn-sm" onClick={() => setSelected([])}>Clear selection</button></div>}
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !rows.length} label="investigation tickets">
          <div className="table-wrap">
            <table className="table compact" aria-label="Tickets">
              <thead><tr>
                <th><input type="checkbox" aria-label="Select all on this page" checked={allOnPage} onChange={() => setSelected((s) => (allOnPage ? s.filter((x) => !rows.some((r) => r.id === x)) : [...new Set([...s, ...rows.map((r) => r.id)])]))} /></th>
                <th>Ticket</th><th>Description</th><th>Customer</th><th>Priority</th><th>Status</th><th>Eligibility</th><th>Last updated</th><th>Assigned</th><th>Actions</th>
              </tr></thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.id}>
                    <td><input type="checkbox" aria-label={`Select ${c.case_ref}`} checked={selected.includes(c.id)} onChange={() => toggle(c.id)} /></td>
                    <td className="mono small">{c.case_ref}</td>
                    <td className="small">{c.title}<div className="muted">{c.alert_ref ?? 'alert restricted'}{c.txn_ref ? ` · ${c.txn_ref}` : ''}</div></td>
                    <td className="small mono">{c.customer_ref ?? <span className="muted">restricted</span>}</td>
                    <td><PriorityTag p={c.priority} /></td>
                    <td><CaseStatusBadge s={c.status} />{c.latest_execution && !TERMINAL.has(c.latest_execution.status) && <div className="muted small">{c.latest_execution.current_step ?? c.latest_execution.status}</div>}</td>
                    <td><EligibilityBadge e={c.eligibility} /><div className="muted small">{c.eligibility.label === 'agent_executable' ? '' : c.eligibility.explanation}</div></td>
                    <td className="small nowrap">{fmtDate(c.updated_at)}</td>
                    <td className="small">{c.assignee_name ?? <span className="muted">unassigned</span>}</td>
                    <td className="nowrap">
                      <button className="btn btn-ghost btn-sm" onClick={() => setParam('case', c.id)} aria-label={`Open ${c.case_ref}`}><FileSearch size={13} /> Open</button>
                      {c.eligibility.label === 'agent_executable' && (
                        <button className="btn btn-primary btn-sm" onClick={() => execute(c)} aria-label={`Agent Execute ${c.case_ref}`}><Play size={13} /> Agent Execute</button>
                      )}
                      {c.latest_execution && <button className="btn btn-ghost btn-sm" onClick={() => setParam('execution', c.latest_execution!.id)} aria-label={`Execution details ${c.case_ref}`}>Run #{c.latest_execution.id}</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {list.data && <Pager offset={offset} limit={LIMIT} hasMore={list.data.has_more} count={rows.length} onChange={setOffset} />}
        </LoadState>
      </section>

      {plan && (
        <Confirm title="Run selected agents" confirmLabel={`Run ${plan.eligible} ticket(s)`} busy={busy} onCancel={() => setPlan(null)} onConfirm={startBatch}>
          <BatchPlanView plan={plan} />
        </Confirm>
      )}
      {caseId && <CaseDrawer key={caseId} id={caseId} onClose={() => setParam('case', null)} onChanged={refresh}
        onExecuted={(ex) => { setParam('case', null); setParam('execution', ex) }} onOpenExecution={(id) => setParam('execution', id)} />}
    </Page>
  )
}

// ------------------------------------------------------------------ batch confirmation

function BatchPlanView({ plan }: { plan: BatchPlan }) {
  return (
    <div className="stack-sm" aria-label="Pre-execution validation">
      <dl className="kv">
        <dt>Total selected</dt><dd>{plan.selected}</dd>
        <dt>Eligible</dt><dd>{plan.eligible}</dd>
        <dt>Skipped</dt><dd>{plan.skipped} (human required {plan.human_required}, awaiting evidence {plan.awaiting_evidence}, blocked {plan.blocked})</dd>
      </dl>
      {plan.order.length > 0 && <div><strong className="small">Execution order</strong> <span className="muted small">(one at a time; higher priority first, never overriding eligibility)</span>
        <ol className="small">{plan.order.map((o) => <li key={o.case_id}><span className="mono">{o.case_ref}</span> · {o.priority}</li>)}</ol></div>}
      {plan.excluded.length > 0 && <div><strong className="small">Excluded</strong>
        <ul className="small">{plan.excluded.map((x) => <li key={x.case_id}><span className="mono">{x.case_ref ?? `#${x.case_id}`}</span>: {x.explanation}</li>)}</ul></div>}
      {!plan.eligible && <p className="restricted">No selected ticket can be run by the agent. Nothing will start.</p>}
    </div>
  )
}

// ------------------------------------------------------------------ live execution panel

function useLive<T>(load: () => Promise<T>, stream: { path: string; types: string[] } | null, onEvent: (type: string, data: unknown) => boolean) {
  // Server-Sent Events when the browser has EventSource; otherwise poll the persisted state. Either way the data is
  // what the server recorded: nothing is generated here.
  const [, force] = useState(0)
  const loader = useRef(load)
  loader.current = load
  useEffect(() => {
    if (!stream) return
    if (typeof EventSource === 'undefined') {
      const t = setInterval(() => { loader.current().then(() => force((n) => n + 1)).catch(() => {}) }, 1500)
      return () => clearInterval(t)
    }
    return subscribe(stream.path, { onEvent: (type, data) => { if (onEvent(type, data)) force((n) => n + 1) } }, stream.types)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stream?.path])
}

function ExecutionPanel({ id, onClose, onChanged, onRetry }: { id: number; onClose: () => void; onChanged: () => void; onRetry: (executionId: number) => void }) {
  const [ex, setEx] = useState<Execution | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(async () => {
    try { const e = await fraudApi.execution(id); setEx(e); setError(null); return e } catch (e) { setError(errOf(e)); throw e }
  }, [id])
  useEffect(() => { load().catch(() => {}) }, [load])
  const live = !!ex && !TERMINAL.has(ex.status)
  // The stream starts after the last persisted event we already have; it is opened once (EventSource resumes by itself).
  const lastSeq = useRef(0)
  lastSeq.current = ex?.events.length ? ex.events[ex.events.length - 1].seq : 0
  const streamPath = useMemo(() => (live ? `/fraud/executions/${id}/events?after=${lastSeq.current}` : null), [live, id])
  useLive(load, streamPath ? { path: streamPath, types: EXECUTION_EVENTS } : null, (type, data) => {
    const ev = data as ExecEvent
    setEx((cur) => (cur && ev && !cur.events.some((e) => e.seq === ev.seq) ? { ...cur, events: [...cur.events, ev], current_step: ev.step ?? cur.current_step } : cur))
    if (type === 'ticket.updated' || type.startsWith('execution.') || type === 'check.completed') load().then(() => { if (type !== 'check.completed') onChanged() }).catch(() => {})
    return true
  })
  useEffect(() => { if (ex && TERMINAL.has(ex.status)) onChanged() }, [ex?.status]) // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = async () => { setBusy(true); try { setEx(await fraudApi.cancel(id)); onChanged() } catch (e) { setError(errOf(e)) } finally { setBusy(false) } }
  const retry = async () => {
    if (!ex) return
    setBusy(true)
    try { const n = await fraudApi.execute(ex.case_id, newKey('retry')); onRetry(n.id) } catch (e) { setError(errOf(e)) } finally { setBusy(false) }
  }
  const seen = new Set(ex?.events.map((e) => e.event_type))
  const ev = ex?.result?.evaluation
  return (
    <section className="card exec-panel" aria-label="Execution panel">
      <div className="card-head">
        <h3>Execution #{id}{ex ? ` · ${ex.case_ref}` : ''}</h3>
        <div className="row gap-sm">
          {ex && (ex.status === 'queued' || ex.status === 'running') && <button className="btn btn-ghost btn-sm" disabled={busy || ex.cancel_requested} onClick={cancel}><Ban size={13} /> {ex.cancel_requested ? 'Cancel requested' : 'Cancel'}</button>}
          {ex?.retry_permitted && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={retry}><RotateCcw size={13} /> Retry</button>}
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close execution panel"><X size={13} /></button>
        </div>
      </div>
      {error && <ErrorBox error={error} />}
      {!ex ? <div className="state"><Loader2 size={14} className="spin" /> Loading execution…</div> : (
        <>
          <p className="small">{ex.case_title}</p>
          <dl className="kv small" aria-label="Execution details">
            <dt>Status</dt><dd>{live && <span className="live-dot" />} <Badge tone={ex.status === 'failed' ? 'burgundy' : ex.status === 'completed' ? 'green' : 'sage'}>{ex.status}</Badge> {ex.outcome && <OutcomeBadge o={ex.outcome} />}</dd>
            <dt>Workflow</dt><dd className="mono">{ex.workflow_version} · attempt {ex.attempt}{ex.batch_id ? ` · batch #${ex.batch_id}` : ''}</dd>
            <dt>Current step</dt><dd>{ex.current_step ? humanize(ex.current_step) : '—'}</dd>
            <dt>Queued / started / completed</dt><dd>{fmtDate(ex.queued_at)} · {fmtDate(ex.started_at)} · {fmtDate(ex.finished_at)}</dd>
            <dt>Elapsed</dt><dd>{duration(ex.duration_ms)}</dd>
            {ex.error_code && <><dt>Error</dt><dd className="burgundy-text">{humanize(ex.error_code)} — no decision was recorded{ex.retry_permitted ? '; you may retry' : ''}</dd></>}
          </dl>
          <div className="progress"><i style={{ width: `${(STEPS.filter(([, , done]) => done.some((d) => seen.has(d))).length / STEPS.length) * 100}%` }} /></div>
          <ol className="timeline" aria-label="Workflow steps">
            {STEPS.map(([key, label, done]) => {
              const isDone = done.some((d) => seen.has(d))
              const now = ex.current_step === key && live
              return (
                <li key={key} className={`tl${isDone ? ' done' : ''}${now ? ' active' : ''}`}>
                  <span className="tl-dot">{isDone ? <CheckCircle2 size={13} /> : now ? <CircleDashed size={13} /> : <Circle size={13} />}</span>
                  <div className="small"><strong>{label}</strong>{ex.events.filter((e) => e.step === key && e.event_type !== 'check.started').slice(-3).map((e) => <div key={e.seq} className="muted">{e.message}</div>)}</div>
                </li>
              )
            })}
          </ol>
          {ex.checks.length > 0 && (
            <div className="table-wrap"><table className="table compact" aria-label="Check results">
              <thead><tr><th>Check</th><th>Result</th><th>Severity</th><th>Explanation</th><th>Evidence</th><th>Rule</th></tr></thead>
              <tbody>{ex.checks.map((c) => (
                <tr key={c.check_key}><td className="small">{c.name}{c.mandatory && <span className="muted"> · mandatory</span>}</td>
                  <td><Badge tone={c.result === 'flag' ? 'burgundy' : c.result === 'pass' ? 'green' : 'neutral'}>{humanize(c.result)}</Badge></td>
                  <td className="small">{c.result === 'flag' ? c.severity : '—'}</td><td className="small">{c.explanation}</td>
                  <td className="small mono">{c.evidence_refs.slice(0, 4).join(', ') || '—'}{c.evidence_refs.length > 4 ? ` +${c.evidence_refs.length - 4}` : ''}</td>
                  <td className="small mono">{c.rule_version}</td></tr>
              ))}</tbody>
            </table></div>
          )}
          {ex.result?.evidence_missing && ex.result.evidence_missing.length > 0 && <div className="notice">Evidence not available: {ex.result.evidence_missing.join(', ')}</div>}
          {ex.status === 'completed' && ev && (
            <div className="resolution" aria-label="Resolution summary">
              <h4>Resolution summary</h4>
              <p className="small">{ex.result?.summary}</p>
              <dl className="kv small">
                <dt>Final status</dt><dd><CaseStatusBadge s={ex.case_status} /></dd>
                <dt>Risk score</dt><dd>{ev.risk_score} <span className="muted">({ev.risk_score_method})</span></dd>
                <dt>Evidence coverage</dt><dd>{ev.coverage.determined}/{ev.coverage.total} checks produced a result (not a calibrated confidence)</dd>
                <dt>Human approval</dt><dd>{ev.human_approval_required ? 'required' : 'not required'}</dd>
              </dl>
              {ev.reasons.length > 0 && <><strong className="small">Why</strong><ul className="small">{ev.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></>}
              {ev.questions.length > 0 && <><strong className="small">Outstanding questions</strong><ul className="small">{ev.questions.map((q, i) => <li key={i}>{q}</li>)}</ul></>}
              <strong className="small">Automated-resolution conditions</strong>
              <ul className="small conditions">{Object.entries(ev.auto_resolution_conditions).map(([k, v]) => <li key={k}>{v ? <CheckCircle2 size={12} /> : <XCircle size={12} />} {humanize(k)}</li>)}</ul>
              <strong className="small">Policy references</strong>
              {ex.result?.citations?.length ? <ul className="small">{ex.result.citations.map((c) => <li key={`${c.document_id}-${c.ordinal}`}>{c.title} v{c.version}, passage {c.ordinal}{c.page ? `, page ${c.page}` : ''}{c.section ? ` (${c.section})` : ''}</li>)}</ul>
                : <p className="small muted">No relevant approved knowledge source was retrieved.</p>}
              {ex.result?.evidence_refs && <p className="small mono muted">Evidence: {ex.result.evidence_refs.slice(0, 12).join(', ')}{ex.result.evidence_refs.length > 12 ? ' …' : ''}</p>}
            </div>
          )}
          <details className="small"><summary>Event log ({ex.events.length})</summary>
            <ol className="event-log">{ex.events.map((e) => <li key={e.seq}><span className="mono muted">{e.seq}. {e.event_type}</span> {e.message}</li>)}</ol>
          </details>
        </>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ batch panel

function BatchPanel({ id, onClose, onChanged, onOpenExecution }: { id: number; onClose: () => void; onChanged: () => void; onOpenExecution: (id: number) => void }) {
  const [b, setB] = useState<Batch | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(async () => { try { const x = await fraudApi.batch(id); setB(x); return x } catch (e) { setError(errOf(e)); throw e } }, [id])
  useEffect(() => { load().catch(() => {}) }, [load])
  const live = !!b && (b.status === 'running' || b.status === 'paused')
  useLive(load, live ? { path: `/fraud/batches/${id}/events`, types: ['batch'] } : null, (_t, data) => { setB(data as Batch); onChanged(); return true })
  useEffect(() => { if (b && !live) onChanged() }, [b?.status]) // eslint-disable-line react-hooks/exhaustive-deps
  const control = async (action: 'pause' | 'resume' | 'cancel') => {
    setBusy(true)
    try { setB(await fraudApi.controlBatch(id, action)) } catch (e) { setError(errOf(e)) } finally { setBusy(false) }
  }
  const s = b?.summary
  return (
    <section className="card exec-panel" aria-label="Batch panel">
      <div className="card-head">
        <h3>Batch #{id}</h3>
        <div className="row gap-sm">
          {b?.status === 'running' && !b.pause_requested && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => control('pause')}><Pause size={13} /> Pause after current</button>}
          {b?.status === 'paused' && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => control('resume')}><Play size={13} /> Resume</button>}
          {live && !b?.cancel_requested && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => control('cancel')}><Ban size={13} /> Cancel pending</button>}
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close batch panel"><X size={13} /></button>
        </div>
      </div>
      {error && <ErrorBox error={error} />}
      {!b ? <div className="state"><Loader2 size={14} className="spin" /> Loading batch…</div> : (
        <>
          <div className="metrics batch-metrics" aria-label="Batch progress">
            {([['Status', b.status + (b.pause_requested && b.status === 'running' ? ' (pausing)' : '') + (b.cancel_requested && live ? ' (cancelling)' : '')], ['Selected', b.total_selected], ['Eligible', b.eligible_count],
              ['Completed', b.completed], ['Remaining', b.remaining], ['Skipped', s!.skipped], ['Failed', s!.failed], ['Human review', s!.human_review + s!.escalated + s!.awaiting_evidence],
              ['Elapsed', duration(elapsed(b.created_at, b.finished_at))]] as [string, string | number][]).map(([l, v]) => (
              <div className="metric" key={l}><div className="metric-label">{l}</div><div className="metric-value small-value">{v}</div></div>
            ))}
          </div>
          <div className={`progress${b.status === 'running' ? ' live' : ''}`} aria-label={`Overall progress ${b.progress}%`}><i style={{ width: `${b.progress}%` }} /></div>
          {b.current && <p className="small">Now running: <span className="mono">{b.current.case_ref}</span> · {b.current.current_step ? humanize(b.current.current_step) : 'queued'}</p>}
          <div className="table-wrap"><table className="table compact" aria-label="Batch tickets">
            <thead><tr><th>#</th><th>Ticket</th><th>Status</th><th>Outcome</th><th>Duration</th><th>Coverage / risk</th><th><span className="sr-only">Details</span></th></tr></thead>
            <tbody>{b.items.map((i) => (
              <tr key={i.id}>
                <td className="small">{i.position}</td><td className="mono small">{i.case_ref} <PriorityTag p={i.priority} /></td>
                <td><Badge tone={i.status === 'done' ? 'green' : i.status === 'running' ? 'sage' : 'neutral'}>{i.status}</Badge>{i.skip_reason && <div className="muted small">{humanize(i.skip_reason.replace('revalidated:', 'at run time: '))}</div>}</td>
                <td><OutcomeBadge o={i.outcome} status={i.execution_status} /></td>
                <td className="small">{duration(i.duration_ms)}</td>
                <td className="small">{i.coverage ? `${i.coverage} · risk ${i.risk_score}` : '—'}</td>
                <td>{i.execution_id && <button className="btn btn-ghost btn-sm" onClick={() => onOpenExecution(i.execution_id!)}>Details</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
          {!live && s && (
            <div className="notice ok" role="status" aria-label="Batch summary">
              Batch {b.status}: selected {s.selected}, executed {s.executed}, agent resolved {s.agent_resolved}, human review {s.human_review}, escalated {s.escalated},
              awaiting evidence {s.awaiting_evidence}, failed {s.failed}, blocked {s.blocked}, skipped {s.skipped}{s.cancelled ? `, cancelled ${s.cancelled}` : ''}.
            </div>
          )}
        </>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ ticket drawer

function CaseDrawer({ id, onClose, onChanged, onExecuted, onOpenExecution }: {
  id: number; onClose: () => void; onChanged: () => void; onExecuted: (executionId: number) => void; onOpenExecution: (id: number) => void
}) {
  const nav = useNavigate()
  const c = useApi((s) => fraudApi.case(id, s), `case-${id}`)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [decision, setDecision] = useState<'confirmed_fraud' | 'false_positive'>('false_positive')
  const [note, setNote] = useState('')
  const act = async (fn: () => Promise<CaseDetail | Execution>, after?: (r: CaseDetail | Execution) => void) => {
    setBusy(true); setFail(null)
    try { const r = await fn(); onChanged(); if (after) after(r); else c.reload() } catch (e) { setFail(errOf(e)) } finally { setBusy(false) }
  }
  const d = c.data
  const evidence = useMemo(() => (d?.alert ? Object.entries(d.alert).filter(([k]) => !k.startsWith('_')) : []), [d])
  return (
    <Drawer title={d ? `${d.case_ref} · ${d.title}` : `Ticket #${id}`} onClose={onClose}>
      <LoadState loading={c.loading && !d} error={c.error} onRetry={c.reload} label="ticket">
        {d && (
          <div className="stack-sm">
            {fail && <ErrorBox error={fail} />}
            <div className="row gap-sm"><PriorityTag p={d.priority} /><CaseStatusBadge s={d.status} /><EligibilityBadge e={d.eligibility} /></div>
            <p className="small muted">{d.eligibility.explanation}</p>
            <div className="row gap-sm">
              {d.can_claim && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => act(() => fraudApi.claim(id))}>Claim ticket</button>}
              {d.can_execute && <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => act(() => fraudApi.execute(id, newKey('exec')), (r) => onExecuted((r as Execution).id))}><Play size={13} /> Agent Execute</button>}
              <button className="btn btn-ghost btn-sm" onClick={() => nav(`/fraud/records?case=${id}`)}>Open evidence</button>
              <button className="btn btn-ghost btn-sm" onClick={() => nav(`/fraud/assistant?case=${id}`)}><Sparkles size={13} /> Ask the assistant</button>
            </div>
            <section className="card"><h4>Alert and transaction</h4>
              {d.evidence_restricted && <p className="restricted small">Some evidence is not returned for your role (default deny).</p>}
              <dl className="kv small">
                <dt>Customer</dt><dd className="mono">{d.customer_ref ?? 'restricted'}</dd>
                {evidence.map(([k, v]) => <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd><Masked value={v} strategy={(d.alert as { _strategies?: Record<string, string> })?._strategies?.[k]} /></dd></div>)}
                {d.transaction && Object.entries(d.transaction).filter(([k]) => !k.startsWith('_')).map(([k, v]) => <div key={k} style={{ display: 'contents' }}><dt>transaction.{k}</dt><dd><Masked value={v} strategy={(d.transaction as { _strategies?: Record<string, string> })._strategies?.[k]} /></dd></div>)}
              </dl>
            </section>
            {d.can_decide && (
              <section className="card" aria-label="Investigator decision"><h4>Record your decision</h4>
                <div className="row gap-sm">
                  <label className="check"><input type="radio" checked={decision === 'false_positive'} onChange={() => setDecision('false_positive')} /> False positive</label>
                  <label className="check"><input type="radio" checked={decision === 'confirmed_fraud'} onChange={() => setDecision('confirmed_fraud')} /> Confirmed fraud</label>
                </div>
                <textarea className="input" rows={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Justification (10-500 characters; identifiers are replaced before storage)" aria-label="Decision note" />
                <button className="btn btn-primary btn-sm" disabled={busy || note.trim().length < 10} onClick={() => act(() => fraudApi.decide(id, decision, note.trim()))}>Record decision</button>
              </section>
            )}
            {d.resolutions.length > 0 && (
              <section className="card"><h4>Resolutions</h4>
                <ul className="small">{d.resolutions.map((r) => <li key={r.id}><Badge tone={r.kind === 'human' ? 'green' : 'sage'}>{r.kind}</Badge> {humanize(r.outcome)} · {fmtDate(r.created_at)}<div className="muted">{r.summary}</div></li>)}</ul>
              </section>
            )}
            <section className="card"><h4>Executions</h4>
              {!d.executions.length ? <p className="small muted">Never executed.</p> : (
                <ul className="small">{d.executions.map((x) => <li key={x.id}><button className="link" onClick={() => onOpenExecution(x.id)}>Run #{x.id}</button> · attempt {x.attempt} · {x.status}{x.outcome ? ` · ${humanize(x.outcome)}` : ''}{x.error_code ? ` · ${x.error_code}` : ''} · {fmtDate(x.queued_at)}</li>)}</ul>
              )}
            </section>
            <section className="card"><h4>Investigation history</h4>
              <ol className="timeline">{d.timeline.map((t) => <li key={t.id} className="small"><strong>{humanize(t.kind)}</strong>{t.to_status ? ` → ${humanize(t.to_status)}` : ''} · {fmtDate(t.occurred_at)}{t.actor_name ? ` · ${t.actor_name}` : ' · system'}{t.detail ? <div className="muted">{t.detail}</div> : null}</li>)}</ol>
            </section>
          </div>
        )}
      </LoadState>
    </Drawer>
  )
}
