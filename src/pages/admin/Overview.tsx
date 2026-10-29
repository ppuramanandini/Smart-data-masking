import { Link } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from 'recharts'
import { adminApi, ROLE_CODES, type ActivityDay, type Overview as OverviewData, type Page as ApiPage, type PolicyRule } from '../../services/admin'
import { useApi, type ApiState } from '../../services/useApi'
import { Metric, Page, PageHeader } from '../../components/ui'
import { AuditTable, fmtDate, fmtInt, humanize, LoadState, RefreshButton, Unavailable } from '../../components/admin'

// Every value on this page comes from the backend (GET /admin/overview, /admin/activity, /admin/policies),
// which computes it from persisted MySQL records and live checks. Nothing is estimated in the browser.

const axis = { fontSize: 11, fill: '#6B726C' }
const tip = { background: '#fff', border: '1px solid #E3DDD0', borderRadius: 8, padding: '10px 12px', fontSize: 12, boxShadow: '0 12px 28px -12px rgba(24,61,50,.25)' }
const SHORT: Record<string, string> = { admin: 'Admin', support: 'Support', analyst: 'Analyst', fraud: 'Fraud', loan: 'Loan' }

// How an active read rule presents a field, grouped for the chart.
const VIEW = [
  { key: 'unmasked', label: 'Unmasked', color: '#B47752' },
  { key: 'masked', label: 'Masked / sanitised', color: '#5F9A84' },
  { key: 'redacted', label: 'Redacted', color: '#183D32' },
  { key: 'denied', label: 'Denied by rule', color: '#923F46' },
] as const
const viewOf = (r: PolicyRule) => (r.effect === 'deny' ? 'denied' : r.strategy === 'none' ? 'unmasked' : r.strategy === 'redact' ? 'redacted' : 'masked')

type Day = ActivityDay & { label: string }

function ActivityTip({ active, payload }: TooltipProps<number, string>) {
  if (!active || !payload?.length) return null
  const d = payload[0].payload as Day
  return (
    <div style={tip}>
      <strong style={{ display: 'block', marginBottom: 4 }}>{d.label}</strong>
      <div>{d.access_requests} access request(s): {d.allowed} allowed</div>
      <div style={{ color: '#923F46' }}>{d.denied} denied · {d.failed} failed</div>
      <div className="muted">{d.uploads} upload(s) · {d.imports} import(s) · {d.policy_changes} policy change(s)</div>
    </div>
  )
}

export default function Overview() {
  const ov = useApi((s) => adminApi.overview(s), 'overview')
  const act = useApi((s) => adminApi.activity(14, s), 'activity')
  const rules = useApi((s) => adminApi.policies({ is_active: true, limit: 500 }, s), 'active-rules')
  const reload = () => {
    ov.reload()
    act.reload()
    rules.reload()
  }

  return (
    <Page>
      <PageHeader
        eyebrow="Privacy control · Administrator"
        title="Overview"
        sub="Datasets, scans, access decisions, policies and system health, computed by the backend from persisted records."
        right={
          <div className="row gap-sm">
            {ov.data && <span className="muted small">Updated {fmtDate(ov.data.generated_at)}</span>}
            <RefreshButton onClick={reload} loading={ov.loading} />
          </div>
        }
      />
      <LoadState loading={ov.loading && !ov.data} error={ov.error} onRetry={ov.reload} label="the overview">
        {ov.data && <OverviewBody data={ov.data} activity={act} rules={rules} />}
      </LoadState>
    </Page>
  )
}

function OverviewBody({ data, activity, rules }: { data: OverviewData; activity: ApiState<{ days: ActivityDay[] }>; rules: ApiState<ApiPage<PolicyRule>> }) {
  const access = data.access_requests.last_7_days
  const ds = data.datasets.by_status
  const pending = ds.validated + ds.import_failed
  const failed = ds.rejected + ds.import_failed
  const days: Day[] = (activity.data?.days ?? []).map((d) => ({
    ...d,
    label: new Date(`${d.date}T00:00:00Z`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', timeZone: 'UTC' }),
  }))
  const readRules = (rules.data?.items ?? []).filter((r) => r.operation === 'read')
  const exposure = ROLE_CODES.map((role) => {
    const row: Record<string, string | number> = { role: SHORT[role] }
    for (const v of VIEW) row[v.key] = readRules.filter((r) => r.role === role && viewOf(r) === v.key).length
    return row
  })

  return (
    <>
      <div className="metrics">
        <Metric label="Datasets" value={data.datasets.total} hint={`${fmtInt(data.datasets.imported_rows)} rows imported`} />
        <Metric label="Imported" value={ds.imported} hint="completed uploads" />
        <Metric label="Awaiting import" value={pending} hint="validated or retryable" tone={pending ? 'copper' : undefined} />
        <Metric label="Rejected / failed" value={failed} tone={failed ? 'burgundy' : undefined} hint="validation or import" />
        <Metric label="Access requests" value={access.total} hint="last 7 days" spark={days.length > 1 ? days.map((d) => d.access_requests) : undefined} />
        <Metric label="Denied requests" value={access.denied} tone="burgundy" hint={`${access.success} allowed · ${access.failure} failed`} />
        <Metric label="Active policies" value={data.policies.active} hint={`${data.policies.inactive} inactive`} />
      </div>

      <div className="grid-2">
        <section className="card fill">
          <div className="card-head">
            <h3>Access decisions, last 14 days</h3>
            <span className="legend">
              <span><i style={{ background: '#183D32' }} /> Requests</span>
              <span><i style={{ background: '#923F46' }} /> Denied</span>
            </span>
          </div>
          <LoadState loading={activity.loading && !activity.data} error={activity.error} onRetry={activity.reload} label="activity">
            {days.every((d) => d.access_requests === 0 && d.uploads === 0) ? (
              <div className="state">No access requests or uploads in the last 14 days.</div>
            ) : (
              <div className="chart-fill">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={days} margin={{ top: 16, right: 0, left: -16, bottom: 0 }}>
                    <defs>
                      <linearGradient id="gQ" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#183D32" stopOpacity={0.3} />
                        <stop offset="100%" stopColor="#183D32" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} />
                    <XAxis dataKey="label" tick={axis} tickLine={false} axisLine={false} interval={2} />
                    <YAxis allowDecimals={false} tick={axis} tickLine={false} axisLine={false} />
                    <Tooltip content={<ActivityTip />} cursor={{ stroke: '#B47752', strokeDasharray: '3 3' }} />
                    <Area type="monotone" dataKey="access_requests" name="Requests" stroke="#183D32" fill="url(#gQ)" strokeWidth={2.2} />
                    <Bar dataKey="denied" name="Denied" fill="#923F46" radius={[3, 3, 0, 0]} barSize={9} />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            )}
          </LoadState>
          <p className="note">
            One access request is one business-data read evaluated by the privacy engine (audit event <span className="mono">data_access</span>).
            All time: {fmtInt(data.access_requests.all_time.total)} · last 24 h: {fmtInt(data.access_requests.last_24_hours.total)}.
          </p>
        </section>

        <section className="card">
          <div className="card-head">
            <h3>Policy coverage</h3>
            <span className="muted small">fields with an active rule</span>
          </div>
          <ul className="coverage">
            {data.business_tables.map((t, i) => {
              const pct = t.fields ? Math.round((t.fields_with_active_rules / t.fields) * 100) : 0
              return (
                <li key={t.resource}>
                  <div className="row between small">
                    <span className="mono">{t.resource}</span>
                    <span className={pct < 100 ? 'copper' : ''}>{t.fields_with_active_rules}/{t.fields} fields · {t.pii_fields} PII · {fmtInt(t.rows)} rows</span>
                  </div>
                  <div className="bar"><motion.i initial={{ width: 0 }} animate={{ width: `${pct}%` }} transition={{ duration: 1, delay: 0.2 + i * 0.08, ease: [0.22, 1, 0.36, 1] }} style={{ background: pct < 100 ? 'var(--copper)' : 'var(--forest)' }} /></div>
                </li>
              )
            })}
          </ul>
          <p className="note">Default deny: a field without an active allow rule is never returned to any role.</p>
        </section>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h3>What each role can read</h3>
            <Link className="link small" to="/policies">Open Policy Studio →</Link>
          </div>
          <LoadState loading={rules.loading && !rules.data} error={rules.error} onRetry={rules.reload} label="rules">
            {readRules.length ? (
              <>
                <div className="legend wide">
                  {VIEW.map((v) => <span key={v.key}><i style={{ background: v.color }} /> {v.label}</span>)}
                </div>
                <div style={{ height: 260 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart layout="vertical" data={exposure} margin={{ top: 6, right: 12, left: 0, bottom: 0 }} barCategoryGap={9}>
                      <CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" horizontal={false} />
                      <XAxis type="number" allowDecimals={false} tick={axis} tickLine={false} axisLine={false} />
                      <YAxis type="category" dataKey="role" width={70} tick={{ ...axis, fill: '#272B28' }} tickLine={false} axisLine={false} />
                      <Tooltip cursor={{ fill: 'rgba(24,61,50,.05)' }} />
                      {VIEW.map((v) => <Bar key={v.key} dataKey={v.key} name={v.label} stackId="a" fill={v.color} />)}
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <p className="note">Counts of active read rules per role. Fields with no rule are denied and not counted here.</p>
              </>
            ) : (
              <div className="state">No active read rules: every role is denied every field (default deny).</div>
            )}
          </LoadState>
        </section>

        <section className="card">
          <div className="card-head">
            <h3>System health</h3>
            <span className={`badge badge-${data.health.status === 'ok' ? 'green' : 'burgundy'}`}>{data.health.status}</span>
          </div>
          <ul className="health">
            {Object.entries(data.health.checks).map(([name, c]) => (
              <li key={name}>
                <span><i className={`st-dot ${c.status === 'ok' ? 'ok' : 'bad'}`} />{humanize(name)}</span>
                <span className="muted small">
                  {c.status}
                  {c.latency_ms != null && ` · ${c.latency_ms} ms`}
                  {c.revision !== undefined && ` · revision ${c.revision ?? 'unknown'}${c.expected_revision ? ` (code ${c.expected_revision})` : ''}`}
                </span>
              </li>
            ))}
          </ul>
          <div className="card-head" style={{ marginTop: 18 }}>
            <h3>Datasets &amp; scans</h3>
            <Link className="link small" to="/datasets">Datasets →</Link>
          </div>
          <dl className="kv">
            <dt>Last upload</dt><dd>{fmtDate(data.datasets.last_upload_at)}</dd>
            <dt>Uploads (7 days)</dt><dd>{data.uploads.last_7_days.success} accepted · {data.uploads.last_7_days.failure} refused or rejected</dd>
            <dt>Imports (7 days)</dt><dd>{data.imports.last_7_days.success} completed · {data.imports.last_7_days.failure} failed</dd>
            <dt>Datasets scanned</dt><dd>{data.pii.datasets_scanned}</dd>
            <dt>PII categories</dt>
            <dd>{data.pii.by_category.length ? data.pii.by_category.map((c) => `${humanize(c.category)} (${fmtInt(c.rows_affected)} rows)`).join(', ') : 'none found yet'}</dd>
          </dl>
          <p className="note">Detector: {data.pii.detector}.</p>
        </section>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h3>Recent audit events</h3>
            <Link className="link small" to="/audit">Audit History →</Link>
          </div>
          <AuditTable events={data.recent_events} compact />
        </section>
        <section className="card">
          <div className="card-head"><h3>Not available yet</h3></div>
          {data.unavailable.map((u) => <Unavailable key={u.metric} title={humanize(u.metric)} detail={u.detail} />)}
          <p className="note">These have no backend source yet, so they are shown as unavailable instead of being estimated.</p>
        </section>
      </div>
    </>
  )
}
