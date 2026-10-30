import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Search } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Page, PageHeader } from '../../components/ui'
import { LoadState, Pager, RefreshButton, fmtDate, fmtInt, humanize } from '../../components/admin'
import { useApi } from '../../services/useApi'
import { analystApi } from '../../services/analyst'

const PERIODS = [7, 30, 90]
const axis = { fontSize: 11, fill: '#6B726C' }

export default function AnalystOverview() {
  const nav = useNavigate()
  const [days, setDays] = useState(30)
  const ov = useApi((s) => analystApi.overview(days, s), `aov-${days}`)
  const [option, setOption] = useState('')
  const options = ov.data?.distribution_options ?? []
  useEffect(() => { if (!option && options.length) setOption(`${options[0].table}.${options[0].field}`) }, [option, options])
  const [tbl, fld] = option.split('.')
  const dist = useApi((s) => (tbl && fld ? analystApi.distribution(tbl, fld, s) : Promise.resolve(null)), `adist-${option}`)
  const [offset, setOffset] = useState(0)
  const recent = useApi((s) => analystApi.history({ limit: 5, offset }, s), `arecent-${offset}`)
  const k = ov.data?.kpis

  return (
    <Page>
      <PageHeader eyebrow="Data Analyst · Workspace" title="Overview"
        sub="What you can analyse and what you have analysed. Every figure comes from the server: your permitted tables and your own persisted query and export history."
        right={<div className="row gap-sm"><RefreshButton onClick={ov.reload} loading={ov.loading} /><button className="btn btn-primary btn-sm" onClick={() => nav('/analyst/records')}><Search size={13} /> Quick Analysis</button></div>} />

      <LoadState loading={ov.loading && !ov.data} error={ov.error} onRetry={ov.reload} label="analytics overview">
        {k && (
          <div className="metrics support-metrics" aria-label="Analyst KPIs">
            <div className="metric"><div className="metric-label">Accessible Datasets</div><div className="metric-value">{fmtInt(k.accessible_datasets)}</div><div className="metric-hint">imported datasets you may analyse</div></div>
            <div className="metric"><div className="metric-label">Accessible Tables</div><div className="metric-value">{fmtInt(k.accessible_tables)}</div><div className="metric-hint">{ov.data!.tables.map((t) => t.label).join(', ') || 'no policy grants a field yet'}</div></div>
            <div className="metric"><div className="metric-label">Queries Executed</div><div className="metric-value">{fmtInt(k.queries_executed)}</div><div className="metric-hint">successful, all time</div></div>
            <div className="metric"><div className="metric-label">Exports Completed</div><div className="metric-value">{fmtInt(k.exports_completed)}</div><div className="metric-hint">CSV and Excel</div></div>
          </div>
        )}
        <div className="row gap-sm" role="radiogroup" aria-label="Period">
          {PERIODS.map((d) => <button key={d} role="radio" aria-checked={days === d} className={`chip${days === d ? ' on' : ''}`} onClick={() => setDays(d)}>{d} days</button>)}
        </div>

        <div className="grid-2">
          <section className="card" aria-label="Data Volume Over Time">
            <div className="card-head"><h3>Data Volume Over Time</h3><span className="muted small">rows returned by your queries per day (UTC)</span></div>
            {ov.data && ov.data.activity.every((d) => d.rows === 0) ? <div className="state">No query results in this period.</div> : (
              <div style={{ height: 220 }}><ResponsiveContainer width="100%" height="100%">
                <LineChart data={ov.data?.activity ?? []}><CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} /><XAxis dataKey="date" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Line dataKey="rows" name="Rows" stroke="#183D32" strokeWidth={2} dot={false} /></LineChart>
              </ResponsiveContainer></div>
            )}
          </section>
          <section className="card" aria-label="Query Activity">
            <div className="card-head"><h3>Query Activity</h3><span className="muted small">succeeded, denied and failed queries per day</span></div>
            {ov.data && ov.data.activity.every((d) => d.succeeded + d.denied + d.failed === 0) ? <div className="state">No queries in this period.</div> : (
              <div style={{ height: 220 }}><ResponsiveContainer width="100%" height="100%">
                <BarChart data={ov.data?.activity ?? []}><CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} /><XAxis dataKey="date" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Legend />
                  <Bar dataKey="succeeded" stackId="q" fill="#183D32" name="Succeeded" /><Bar dataKey="denied" stackId="q" fill="#B47752" name="Denied" /><Bar dataKey="failed" stackId="q" fill="#923F46" name="Failed" /></BarChart>
              </ResponsiveContainer></div>
            )}
          </section>
        </div>

        <section className="card" aria-label="Data Analysis Distribution">
          <div className="card-head">
            <h3>Data Analysis Distribution</h3>
            {options.length > 0 && (
              <select value={option} onChange={(e) => setOption(e.target.value)} aria-label="Distribution field">
                {options.map((o) => <option key={`${o.table}.${o.field}`} value={`${o.table}.${o.field}`}>{humanize(o.table)} · {o.field}</option>)}
              </select>
            )}
          </div>
          {!options.length ? <div className="state">No category field is visible to you unmasked, so no distribution can be computed.</div> : (
            <LoadState loading={dist.loading && !dist.data} error={dist.error} onRetry={dist.reload} empty={!!dist.data && !dist.data.points.length} label="distribution data">
              {dist.data && (
                <>
                  <div style={{ height: 240 }}><ResponsiveContainer width="100%" height="100%">
                    <BarChart data={dist.data.points}><CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} /><XAxis dataKey="label" tick={axis} /><YAxis tick={axis} allowDecimals={false} /><Tooltip /><Bar dataKey="value" name="Rows" fill="#183D32" radius={[3, 3, 0, 0]} /></BarChart>
                  </ResponsiveContainer></div>
                  <p className="muted small">COUNT(*) by {dist.data.field}, through the same query pipeline as your own queries; groups with fewer than {dist.data.k} rows are hidden{dist.data.hidden_groups ? ` (${dist.data.hidden_groups} hidden)` : ''}.</p>
                </>
              )}
            </LoadState>
          )}
        </section>

        <section className="card" aria-label="Recent Queries">
          <div className="card-head"><h3>Recent Queries</h3><Link className="link small" to="/analyst/records">Open Customer Records →</Link></div>
          <LoadState loading={recent.loading && !recent.data} error={recent.error} onRetry={recent.reload} empty={!!recent.data && !recent.data.items.length} label="queries">
            <div className="table-wrap">
              <table className="table compact">
                <thead><tr><th>Query</th><th>Database</th><th>Table</th><th>Time</th><th>Status</th><th><span className="sr-only">Open</span></th></tr></thead>
                <tbody>
                  {recent.data?.items.map((r) => (
                    <tr key={r.id}>
                      <td className="small"><span className="mono">#{r.id}</span> · {humanize(r.mode)}<div className="muted mono small">{r.sql_text.split('\n')[0].slice(0, 70)}</div></td>
                      <td className="small">{ov.data?.source.label ?? r.source}</td>
                      <td className="small mono">{r.tables.join(', ') || '—'}</td>
                      <td className="small nowrap">{fmtDate(r.created_at)}</td>
                      <td><Badge tone={r.status === 'succeeded' ? 'green' : r.status === 'denied' ? 'copper' : 'burgundy'}>{r.status}</Badge></td>
                      <td><button className="btn btn-ghost btn-sm" onClick={() => nav(`/analyst/records?run=${r.id}`)} aria-label={`Reopen query ${r.id}`}>Reopen</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {recent.data && <Pager offset={offset} limit={5} hasMore={recent.data.has_more} count={recent.data.items.length} onChange={setOffset} />}
          </LoadState>
        </section>
      </LoadState>
    </Page>
  )
}
