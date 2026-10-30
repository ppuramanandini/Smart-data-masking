import { useState } from 'react'
import { Loader2, Plus } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { PriorityBadge, TaskStatusBadge, taskRef } from '../../components/support'
import { ApiError } from '../../services/api'
import { adminApi } from '../../services/admin'
import { useApi } from '../../services/useApi'
import { approvalsApi, type Priority, type TaskType } from '../../services/support'

const TYPES: TaskType[] = ['call', 'email', 'follow_up', 'case']
const PRIORITIES: Priority[] = ['low', 'medium', 'high', 'urgent']

// Task 05: administrators assign work to Customer Support Agents. The server checks that the assignee is an active
// support agent, the customer exists and the case belongs to that customer; the agent is notified.
export default function Assignments() {
  const [offset, setOffset] = useState(0)
  const tasks = useApi((s) => approvalsApi.tasks({ limit: 25, offset }, s), `admin-tasks-${offset}`)
  const agents = useApi((s) => adminApi.users({ role: 'support', is_active: true, limit: 100 }, s), 'support-agents')
  const [form, setForm] = useState({ assignee: '', customer: '', type: 'call' as TaskType, priority: 'medium' as Priority, title: '', due: '', ticket: '' })
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm((f) => ({ ...f, [k]: e.target.value }))

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    const when = new Date(form.due)
    if (!form.assignee || !Number(form.customer) || !form.title.trim() || Number.isNaN(when.getTime())) {
      setFail(new ApiError(422, 'invalid_request', 'Choose an agent, a customer id, a title and a due time.'))
      return
    }
    setBusy(true); setFail(null); setNotice(null)
    try {
      const out = await approvalsApi.assign({
        assignee_user_id: Number(form.assignee), customer_id: Number(form.customer), task_type: form.type, priority: form.priority,
        title: form.title.trim(), due_at: when.toISOString(), ticket_id: form.ticket ? Number(form.ticket) : null,
      })
      setNotice(`Assigned ${taskRef(out.id)}. The agent has been notified.`)
      setForm((f) => ({ ...f, customer: '', title: '', ticket: '' }))
      tasks.reload()
    } catch (err) {
      setFail(err instanceof ApiError ? err : new ApiError(0, 'client_error', 'The task could not be assigned.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Page>
      <PageHeader eyebrow="Privacy control · Administrator" title="Support Assignments"
        sub="Assign calls, emails, follow-ups and cases to Customer Support Agents. Titles are sanitised on the server before they are stored."
        right={<RefreshButton onClick={tasks.reload} loading={tasks.loading} />} />
      <section className="card">
        <h3>Assign a task</h3>
        <form className="form" onSubmit={submit} aria-label="Assign a support task">
          <div className="form-grid">
            <label><span>Agent</span>
              <select value={form.assignee} onChange={set('assignee')} aria-label="Agent">
                <option value="">{agents.loading ? 'Loading…' : agents.data?.items.length ? 'Choose…' : 'No active support agents'}</option>
                {agents.data?.items.map((u) => <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>)}
              </select>
            </label>
            <label><span>Customer id</span><input className="input" inputMode="numeric" value={form.customer} onChange={set('customer')} aria-label="Customer id" /></label>
            <label><span>Type</span><select value={form.type} onChange={set('type')} aria-label="Type">{TYPES.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}</select></label>
            <label><span>Priority</span><select value={form.priority} onChange={set('priority')} aria-label="Priority">{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select></label>
            <label><span>Due</span><input className="input" type="datetime-local" value={form.due} onChange={set('due')} aria-label="Due" /></label>
            <label><span>Related case id (optional)</span><input className="input" inputMode="numeric" value={form.ticket} onChange={set('ticket')} aria-label="Related case id" /></label>
          </div>
          <label className="block"><span>Title</span><input className="input" maxLength={200} value={form.title} onChange={set('title')} aria-label="Title" /></label>
          {agents.error && <ErrorBox error={agents.error} />}
          {fail && <ErrorBox error={fail} />}
          {notice && <div className="ok-box" role="status">{notice}</div>}
          <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? <Loader2 size={14} className="spin" /> : <Plus size={14} />} Assign</button>
        </form>
      </section>
      <section className="card">
        <h3>Recent assignments</h3>
        <LoadState loading={tasks.loading && !tasks.data} error={tasks.error} onRetry={tasks.reload} empty={!!tasks.data && !tasks.data.items.length} label="assignments">
          <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>Task</th><th>Agent</th><th>Customer</th><th>Type</th><th>Priority</th><th>Due</th><th>Status</th></tr></thead>
              <tbody>
                {tasks.data?.items.map((t) => (
                  <tr key={t.id}>
                    <td><span className="mono">{taskRef(t.id)}</span><div className="small">{t.title}</div></td>
                    <td className="mono small">#{t.assigned_to_user_id}</td>
                    <td className="mono small">#{t.customer_id}</td>
                    <td className="small">{humanize(t.task_type)}</td>
                    <td><PriorityBadge priority={t.priority} /></td>
                    <td className="small nowrap">{fmtDate(t.due_at)}</td>
                    <td><TaskStatusBadge status={t.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {tasks.data && <Pager offset={offset} limit={25} hasMore={tasks.data.has_more} count={tasks.data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>
    </Page>
  )
}
