import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { CalendarPlus, CheckCircle2, Loader2, Mail, MessageSquarePlus, Play } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Confirm, Drawer, ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { Masked, PriorityBadge, Restricted, TaskStatusBadge, taskRef } from '../../components/support'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { supportApi, type Task, type TaskFilter, type TaskSort } from '../../services/support'

const FILTERS: [TaskFilter, string][] = [
  ['all', 'All'], ['call', 'Call'], ['email', 'Email'], ['follow_up', 'Follow-up'], ['new', 'New Cases'], ['completed', 'Completed'],
]
const LIMIT = 25
const utcToday = () => new Date().toISOString().slice(0, 10)

export default function AssignedCustomers() {
  const [params, setParams] = useSearchParams()
  const nav = useNavigate()
  const filter = (FILTERS.find(([f]) => f === params.get('filter'))?.[0] ?? 'all') as TaskFilter
  const [day, setDay] = useState<string>(params.get('task') || params.get('filter') ? '' : utcToday())
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const [sort, setSort] = useState<TaskSort>('due')
  const [offset, setOffset] = useState(0)
  const openTask = Number(params.get('task')) || null
  const [noteFocus, setNoteFocus] = useState(false)

  const query = { filter, sort, day: day || null, q: term || null, limit: LIMIT, offset }
  const { data, error, loading, reload } = useApi((s) => supportApi.tasks(query, s), JSON.stringify(query))

  const setFilter = (f: TaskFilter) => {
    setOffset(0)
    const next = new URLSearchParams(params)
    next.set('filter', f)
    next.delete('task')
    setParams(next, { replace: true })
  }
  const open = (id: number | null, note = false) => {
    setNoteFocus(note)
    const next = new URLSearchParams(params)
    if (id) next.set('task', String(id))
    else next.delete('task')
    setParams(next, { replace: !id })
  }

  return (
    <Page>
      <PageHeader
        eyebrow="Customer Support · Assignments"
        title="Assigned Customers"
        sub="Only work assigned to you. Customer details are masked on the server according to the administrator's policy."
        right={<RefreshButton onClick={reload} loading={loading} />}
      />

      <section className="card">
        <div className="toolbar">
          <label className="field-inline">
            <span>Date (UTC)</span>
            <input type="date" value={day} onChange={(e) => { setDay(e.target.value); setOffset(0) }} aria-label="Due date" />
          </label>
          <button className="btn btn-ghost btn-sm" onClick={() => { setDay(''); setOffset(0) }} disabled={!day}>Any date</button>
          <form className="row gap-sm grow" onSubmit={(e) => { e.preventDefault(); setTerm(q.trim()); setOffset(0) }}>
            <input className="input grow" placeholder="Search task title, task id (T-12) or customer reference" value={q} maxLength={64}
              onChange={(e) => setQ(e.target.value)} aria-label="Search assignments" />
            <button className="btn btn-ghost btn-sm" type="submit">Search</button>
          </form>
          <label className="field-inline">
            <span>Sort</span>
            <select value={sort} onChange={(e) => setSort(e.target.value as TaskSort)} aria-label="Sort by">
              <option value="due">Due time</option><option value="priority">Priority</option><option value="updated">Last update</option>
            </select>
          </label>
        </div>
        <div className="chips" role="tablist" aria-label="Filter assignments">
          {FILTERS.map(([f, label]) => (
            <button key={f} role="tab" aria-selected={filter === f} className={`chip${filter === f ? ' on' : ''}`} onClick={() => setFilter(f)}>{label}</button>
          ))}
        </div>

        <LoadState loading={loading && !data} error={error} onRetry={reload} empty={!!data && data.items.length === 0} label="assignments for this view">
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Customer ID</th><th>Customer</th><th>Task</th><th>Contact</th><th>Due</th><th>Status</th><th>Actions</th></tr></thead>
              <tbody>
                {data?.items.map((t) => <TaskRow key={t.id} t={t} onOpen={open} onDraft={() => nav(`/support/assistant?mode=draft_email&task=${t.id}`)} />)}
              </tbody>
            </table>
          </div>
          {data && <Pager offset={offset} limit={LIMIT} hasMore={data.has_more} count={data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>

      {openTask && <TaskDrawer id={openTask} noteFocus={noteFocus} onClose={() => open(null)} onChanged={reload} />}
    </Page>
  )
}

function TaskRow({ t, onOpen, onDraft }: { t: Task; onOpen: (id: number, note?: boolean) => void; onDraft: () => void }) {
  const c = t.customer
  return (
    <tr>
      <td className="nowrap">
        {c ? <Link className="link" to={`/support/records?table=customers&record=${t.customer_id}`}><Masked value={c.ref} strategy={c.strategies.customer_ref} /></Link>
          : <Restricted reason={t.customer_restricted_reason} />}
      </td>
      <td>{c ? <Masked value={c.name} strategy={c.strategies.full_name} /> : <span className="muted">—</span>}</td>
      <td>
        <strong className="small">{humanize(t.task_type)}</strong> <span className="muted small mono">{taskRef(t.id)}</span>
        <div className="small">{t.title}</div>
        <PriorityBadge priority={t.priority} />
      </td>
      <td className="small">
        {c ? <><div><Masked value={c.phone} strategy={c.strategies.phone} /></div><div><Masked value={c.email} strategy={c.strategies.email} /></div></> : <span className="muted">—</span>}
      </td>
      <td className="nowrap small">{fmtDate(t.due_at)}</td>
      <td><TaskStatusBadge status={t.status} />{t.completed_at && <div className="muted small">{fmtDate(t.completed_at)}</div>}</td>
      <td>
        <div className="row gap-sm wrap">
          <button className="btn btn-ghost btn-sm" onClick={() => onOpen(t.id)} aria-label={`Open ${taskRef(t.id)}`}>Open</button>
          <button className="btn btn-ghost btn-sm" onClick={() => onOpen(t.id, true)} aria-label={`Add note to ${taskRef(t.id)}`}>Add Note</button>
          <button className="btn btn-ghost btn-sm" onClick={onDraft} aria-label={`Draft email for ${taskRef(t.id)}`}>Draft Email</button>
        </div>
      </td>
    </tr>
  )
}

function TaskDrawer({ id, noteFocus, onClose, onChanged }: { id: number; noteFocus: boolean; onClose: () => void; onChanged: () => void }) {
  const nav = useNavigate()
  const { data: t, error, loading, reload } = useApi((s) => supportApi.task(id, s), `task-${id}`)
  const [note, setNote] = useState('')
  const [due, setDue] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [actionError, setActionError] = useState<ApiError | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [confirm, setConfirm] = useState(false)
  const noteRef = useRef<HTMLTextAreaElement>(null)
  useEffect(() => { if (noteFocus && t) noteRef.current?.focus() }, [noteFocus, t])

  const run = async (key: string, fn: () => Promise<unknown>, message: string) => {
    if (busy) return // no duplicate submissions
    setBusy(key)
    setActionError(null)
    setDone(null)
    try {
      await fn()
      setDone(message)
      reload()
      onChanged()
      return true
    } catch (e) {
      setActionError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The action could not be completed.'))
      return false
    } finally {
      setBusy(null)
    }
  }

  const closed = t?.status === 'completed'
  return (
    <Drawer title={`Assignment ${taskRef(id)}`} onClose={onClose}>
      <LoadState loading={loading && !t} error={error} onRetry={reload} label="assignment">
        {t && (
          <>
            <div className="card">
              <div className="row between">
                <div>
                  <div className="eyebrow">{humanize(t.task_type)} · {t.priority}</div>
                  <h3>{t.title}</h3>
                </div>
                <TaskStatusBadge status={t.status} />
              </div>
              <dl className="kv">
                <dt>Customer</dt>
                <dd>{t.customer ? <><Masked value={t.customer.ref} strategy={t.customer.strategies.customer_ref} /> · <Masked value={t.customer.name} strategy={t.customer.strategies.full_name} /></> : <Restricted reason={t.customer_restricted_reason} />}</dd>
                <dt>Contact</dt>
                <dd>{t.customer ? <><Masked value={t.customer.phone} strategy={t.customer.strategies.phone} /> · <Masked value={t.customer.email} strategy={t.customer.strategies.email} /></> : <span className="muted">—</span>}</dd>
                <dt>Due</dt><dd>{fmtDate(t.due_at)}</dd>
                {t.completed_at && <><dt>Completed</dt><dd>{fmtDate(t.completed_at)}</dd></>}
                <dt>Related case</dt>
                <dd>
                  {t.ticket_id == null ? <span className="muted">none</span>
                    : t.ticket ? <><span className="mono">{String(t.ticket.ticket_ref ?? `#${t.ticket_id}`)}</span> · {String(t.ticket.subject ?? '')} {t.ticket.status ? <span className="muted">({String(t.ticket.status)})</span> : null}
                      {t.ticket.description ? <div className="small muted">{String(t.ticket.description)}</div> : null}</>
                      : <Restricted reason={t.ticket_restricted_reason} />}
                </dd>
              </dl>
              <div className="row gap-sm wrap">
                <Link className="btn btn-ghost btn-sm" to={`/support/records?table=customers&record=${t.customer_id}`}>Open customer record</Link>
                <button className="btn btn-ghost btn-sm" onClick={() => nav(`/support/assistant?mode=draft_email&task=${t.id}`)}><Mail size={13} /> Draft Email</button>
                {!closed && t.status !== 'in_progress' && (
                  <button className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => run('start', () => supportApi.setStatus(t.id, 'in_progress'), 'Marked in progress.')}><Play size={13} /> Start</button>
                )}
                {!closed && (
                  <button className="btn btn-primary btn-sm" disabled={!!busy} onClick={() => setConfirm(true)}><CheckCircle2 size={13} /> Mark Completed</button>
                )}
              </div>
              {done && <div className="notice ok" role="status">{done}</div>}
              {actionError && <ErrorBox error={actionError} />}
            </div>

            <div className="card">
              <h3>Add Note</h3>
              <p className="muted small">Saved to the customer's timeline. Adding a note does not complete the task.</p>
              <form onSubmit={async (e) => { e.preventDefault(); if (note.trim() && (await run('note', () => supportApi.addNote(t.id, note.trim()), 'Note saved.'))) setNote('') }}>
                <textarea ref={noteRef} className="input" rows={3} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} aria-label="Note text" placeholder="What happened on this contact?" />
                <div className="row between">
                  <small className="muted">{note.length}/2000</small>
                  <button className="btn btn-primary btn-sm" type="submit" disabled={!note.trim() || !!busy}>
                    {busy === 'note' ? <Loader2 size={13} className="spin" /> : <MessageSquarePlus size={13} />} Save note
                  </button>
                </div>
              </form>
            </div>

            {!closed && (
              <div className="card">
                <h3>Schedule Follow-up</h3>
                <form className="row gap-sm wrap" onSubmit={async (e) => {
                  e.preventDefault()
                  const when = new Date(due)
                  if (!due || Number.isNaN(when.getTime())) return
                  if (await run('follow', () => supportApi.followUp(t.id, { due_at: when.toISOString() }), 'Follow-up scheduled.')) setDue('')
                }}>
                  <input className="input" type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} aria-label="Follow-up due (your local time)" required />
                  <button className="btn btn-ghost btn-sm" type="submit" disabled={!due || !!busy}><CalendarPlus size={13} /> Schedule</button>
                </form>
                <small className="muted">Must be in the next 180 days. Creates a new follow-up task assigned to you.</small>
              </div>
            )}

            <div className="card">
              <h3>Notes and interactions</h3>
              {t.notes.length === 0 ? <div className="state">No notes for this customer yet.</div> : (
                <ul className="timeline">
                  {t.notes.map((n) => (
                    <li key={n.id}>
                      <div className="small muted">{fmtDate(n.created_at)} · {n.by_me ? 'you' : n.author_user_id ? `agent #${n.author_user_id}` : 'unknown author'}{n.task_id === t.id ? ' · this task' : n.task_id ? ` · ${taskRef(n.task_id)}` : ''}</div>
                      <div>{n.text != null ? n.text : <Restricted reason={n.text_restricted_reason} />}</div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </LoadState>
      {confirm && t && (
        <Confirm title={`Complete ${taskRef(t.id)}?`} confirmLabel="Mark Completed" busy={busy === 'complete'}
          onCancel={() => setConfirm(false)}
          onConfirm={async () => { await run('complete', () => supportApi.complete(t.id), 'Task completed. It now appears under Completed.'); setConfirm(false) }}>
          It leaves your active queue and moves to Completed. Its notes and history are kept.
        </Confirm>
      )}
    </Drawer>
  )
}
