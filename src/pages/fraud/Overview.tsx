import { useNavigate } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Page, PageHeader } from '../../components/ui'
import { LoadState, RefreshButton, fmtDate, fmtInt, humanize } from '../../components/admin'
import { useApi } from '../../services/useApi'
import { fraudApi, type ChartPoint } from '../../services/fraud'
import { CaseStatusBadge, EligibilityBadge, PriorityTag } from './common'

const axis = { fontSize: 11, fill: '#6B726C' }
const SEV_FILL: Record<string, string> = { critical: '#923F46', high: '#B47752', medium: '#2F6653', low: '#8FA79A' }

function Suppressed({ points, k }: { points: ChartPoint[]; k: number }) {
  const hidden = points.filter((p) => p.suppressed).length
  return hidden ? <p className="muted small">{hidden} group(s) with fewer than {k} cases are hidden (small-group protection).</p> : null
}

export default function FraudOverview() {
  const nav = useNavigate()
  const ov = useApi((s) => fraudApi.overview(s), 'fraud-overview')
  const d = ov.data
  const k = d?.kpis
  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · Workspace" title="Overview"
        sub="Your investigation queue: cases assigned to you and the unassigned team queue. Every figure is computed by the server from stored cases, alerts and executions."
        right={<div className="row gap-sm"><RefreshButton onClick={ov.reload} loading={ov.loading} /><button className="btn btn-primary btn-sm" onClick={() => nav('/fraud/tickets')}><ShieldAlert size={13} /> Investigation Tickets</button></div>} />
      <LoadState loading={ov.loading && !d} error={ov.error} onRetry={ov.reload} label="investigation overview">
        {k && d && (
          <>
            <div className="metrics support-metrics" aria-label="Fraud KPIs">
              <Kpi label="Total Open Cases" value={k.open_cases} hint="not yet resolved or closed" />
              <Kpi label="Critical Alerts" value={k.critical_alerts} hint="open cases of critical priority" />
              <Kpi label="Investigations In Progress" value={k.in_progress} hint="queued or running now" />
              <Kpi label="Awaiting Human Review" value={k.awaiting_review} hint={`${k.awaiting_evidence} awaiting evidence`} />
              <Kpi label="Agent Resolved" value={k.agent_resolved} hint={`${k.closed} closed by an investigator`} />
              <Kpi label="Escalated Cases" value={k.escalated} hint="strong risk indicators" />
            </div>

            <div className="grid-2">
              <section className="card" aria-label="Fraud alert trends">
                <div className="card-head"><h3>Fraud Alert Trends</h3><span className="muted small">alerts per month (detected)</span></div>
                {d.alert_trend.every((p) => !p.value) ? <div className="state">No alert volume to show (empty or below {d.min_group_size} per month).</div> : (
                  <div style={{ height: 220 }}><ResponsiveContainer width="100%" height="100%">
                    <LineChart data={d.alert_trend}><CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} /><XAxis dataKey="label" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Line dataKey="value" name="Alerts" stroke="#183D32" strokeWidth={2} /></LineChart>
                  </ResponsiveContainer></div>
                )}
                <Suppressed points={d.alert_trend} k={d.min_group_size} />
              </section>
              <section className="card" aria-label="Cases by severity">
                <div className="card-head"><h3>Cases by Severity</h3><span className="muted small">open cases</span></div>
                <div style={{ height: 220 }}><ResponsiveContainer width="100%" height="100%">
                  <BarChart data={d.by_severity}><CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} /><XAxis dataKey="label" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip />
                    <Bar dataKey="value" name="Cases" radius={[3, 3, 0, 0]}>{d.by_severity.map((p) => <Cell key={p.label} fill={SEV_FILL[p.label] ?? '#183D32'} />)}</Bar></BarChart>
                </ResponsiveContainer></div>
                <Suppressed points={d.by_severity} k={d.min_group_size} />
              </section>
            </div>

            <div className="grid-3">
              <section className="card" aria-label="Investigation outcomes">
                <div className="card-head"><h3>Investigation Outcomes</h3></div>
                {!d.outcomes.length ? <div className="state">No outcome recorded yet.</div> : (
                  <div style={{ height: 200 }}><ResponsiveContainer width="100%" height="100%">
                    <BarChart data={d.outcomes.map((o) => ({ ...o, label: humanize(o.label) }))} layout="vertical"><XAxis type="number" tick={axis} allowDecimals={false} /><YAxis type="category" dataKey="label" tick={axis} width={110} /><Tooltip /><Bar dataKey="value" name="Resolutions" fill="#2F6653" /></BarChart>
                  </ResponsiveContainer></div>
                )}
              </section>
              <section className="card" aria-label="Fraud category distribution">
                <div className="card-head"><h3>Fraud Categories</h3></div>
                <div style={{ height: 200 }}><ResponsiveContainer width="100%" height="100%">
                  <BarChart data={d.by_category.map((p) => ({ ...p, label: humanize(p.label) }))}><XAxis dataKey="label" tick={axis} interval={0} angle={-20} height={48} textAnchor="end" /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Bar dataKey="value" name="Cases" fill="#183D32" /></BarChart>
                </ResponsiveContainer></div>
                <Suppressed points={d.by_category} k={d.min_group_size} />
              </section>
              <section className="card" aria-label="Agent execution trends">
                <div className="card-head"><h3>Agent Executions</h3><span className="muted small">last 14 days</span></div>
                {!d.executions.length ? <div className="state">No execution has finished in the last 14 days.</div> : (
                  <div style={{ height: 200 }}><ResponsiveContainer width="100%" height="100%">
                    <BarChart data={d.executions}><XAxis dataKey="date" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Legend />
                      <Bar dataKey="succeeded" stackId="e" fill="#183D32" name="Resolved by agent" /><Bar dataKey="human_review" stackId="e" fill="#B47752" name="Human review" /><Bar dataKey="failed" stackId="e" fill="#923F46" name="Failed" /></BarChart>
                  </ResponsiveContainer></div>
                )}
              </section>
            </div>

            <section className="card" aria-label="Recent investigations">
              <div className="card-head"><h3>Recent Investigations</h3></div>
              {!d.recent.length ? <div className="state">No investigation case yet. An administrator creates cases from fraud alerts.</div> : (
                <div className="table-wrap">
                  <table className="table compact">
                    <thead><tr><th>Ticket</th><th>Description</th><th>Severity</th><th>Status</th><th>Assigned</th><th>Last updated</th><th>Execution</th><th><span className="sr-only">Open</span></th></tr></thead>
                    <tbody>
                      {d.recent.map((c) => (
                        <tr key={c.id}>
                          <td className="mono small">{c.case_ref}</td>
                          <td className="small">{c.title}<div><EligibilityBadge e={c.eligibility} /></div></td>
                          <td><PriorityTag p={c.priority} /></td>
                          <td><CaseStatusBadge s={c.status} /></td>
                          <td className="small">{c.assignee_name ?? <span className="muted">unassigned</span>}</td>
                          <td className="small nowrap">{fmtDate(c.updated_at)}</td>
                          <td className="small">{c.latest_execution ? `#${c.latest_execution.id} · ${humanize(c.latest_execution.outcome ?? c.latest_execution.status)}` : '—'}</td>
                          <td><button className="btn btn-ghost btn-sm" onClick={() => nav(`/fraud/tickets?case=${c.id}`)} aria-label={`Open ${c.case_ref}`}>Open</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </LoadState>
    </Page>
  )
}

function Kpi({ label, value, hint }: { label: string; value: number; hint: string }) {
  return <div className="metric"><div className="metric-label">{label}</div><div className="metric-value">{fmtInt(value)}</div><div className="metric-hint">{hint}</div></div>
}
