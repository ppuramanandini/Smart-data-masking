import { Link, useNavigate } from 'react-router-dom'
import { CalendarClock, KeyRound, Mail, Search, ShieldQuestion } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { LoadState, RefreshButton, fmtDate, fmtInt, humanize } from '../../components/admin'
import { Masked, NotificationList, PriorityBadge, Restricted, TaskStatusBadge, taskRef } from '../../components/support'
import { useApi } from '../../services/useApi'
import { supportApi } from '../../services/support'

export default function SupportOverview() {
  const nav = useNavigate()
  const { data, error, loading, reload } = useApi((s) => supportApi.overview(s), 'overview')
  const m = data?.metrics

  return (
    <Page>
      <PageHeader
        eyebrow="Customer Support · Workspace"
        title="Overview"
        sub="Your assigned work and what needs attention. Every figure is counted on the server from your persisted tasks and requests."
        right={<RefreshButton onClick={reload} loading={loading} />}
      />

      <LoadState loading={loading && !data} error={error} onRetry={reload} label="your workload">
        {m && (
          <div className="metrics support-metrics" aria-label="Workload">
            <div className="metric"><div className="metric-label">Assigned today</div><div className="metric-value">{fmtInt(m.assigned_today)}</div><div className="metric-hint">due today</div></div>
            <div className="metric"><div className="metric-label">Follow-ups pending</div><div className="metric-value">{fmtInt(m.follow_ups_pending)}</div><div className="metric-hint">{fmtInt(m.overdue)} overdue in total</div></div>
            <div className="metric"><div className="metric-label">New cases</div><div className="metric-value">{fmtInt(m.new_cases)}</div><div className="metric-hint">not started yet</div></div>
            <div className="metric"><div className="metric-label">Access requests</div><div className="metric-value">{fmtInt(m.access_requests)}</div><div className="metric-hint">awaiting two approvals</div></div>
          </div>
        )}

        <div className="grid-2">
          <section className="card">
            <div className="card-head">
              <h3>Today's work queue</h3>
              <Link className="link small" to="/support/customers">All assignments →</Link>
            </div>
            {data && data.queue.length === 0 ? (
              <div className="state">No open tasks are assigned to you.</div>
            ) : (
              <div className="table-wrap">
                <table className="table compact">
                  <thead><tr><th>Customer</th><th>Task</th><th>Due</th><th>Priority</th><th>Status</th><th><span className="sr-only">Open</span></th></tr></thead>
                  <tbody>
                    {data?.queue.map((t) => (
                      <tr key={t.id}>
                        <td>
                          {t.customer ? (
                            <Link className="link" to={`/support/records?table=customers&record=${t.customer_id}`}><Masked value={t.customer.ref} strategy={t.customer.strategies.customer_ref} /></Link>
                          ) : <Restricted reason={t.customer_restricted_reason} />}
                        </td>
                        <td>{humanize(t.task_type)}<div className="muted small">{t.title}</div></td>
                        <td className="nowrap small">{fmtDate(t.due_at)}</td>
                        <td><PriorityBadge priority={t.priority} /></td>
                        <td><TaskStatusBadge status={t.status} /></td>
                        <td><button className="btn btn-ghost btn-sm" onClick={() => nav(`/support/customers?task=${t.id}`)} aria-label={`Open ${taskRef(t.id)}`}>Open</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-head">
              <h3>Recent notifications</h3>
              <Link className="link small" to="/support/activity">All →</Link>
            </div>
            {data && <NotificationList items={data.notifications} onChanged={reload} compact />}
          </section>
        </div>

        <section className="card">
          <div className="card-head"><h3>Quick actions</h3></div>
          <div className="quick-actions">
            <button className="btn btn-ghost" onClick={() => nav('/support/records?table=customers')}><Search size={15} /> Find Customer</button>
            <button className="btn btn-ghost" onClick={() => nav('/support/records?table=customers&action=blind')}><ShieldQuestion size={15} /> Run Blind Check</button>
            <button className="btn btn-ghost" onClick={() => nav('/support/assistant?mode=draft_email')}><Mail size={15} /> Draft Email</button>
            <button className="btn btn-ghost" onClick={() => nav('/support/masking?tab=requests&new=1')}><KeyRound size={15} /> Request Temporary Access</button>
            <button className="btn btn-ghost" onClick={() => nav('/support/customers?filter=follow_up')}><CalendarClock size={15} /> Follow-ups</button>
          </div>
          <p className="note">Blind checks and temporary access work on customers you are assigned to. Data shown on these pages is synthetic demo data.</p>
        </section>
      </LoadState>
    </Page>
  )
}
