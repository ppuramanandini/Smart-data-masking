import { Link } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Cell, PolarAngleAxis, RadialBar, RadialBarChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from 'recharts'
import { ACTIVE_POLICIES, ACTIVITY, INCIDENTS, PENDING_APPROVALS, SCHEMA } from '../../data/mock'
import { ALL_ROLES, type RoleId } from '../../data/roles'
import { FIELDS, LEVEL_LABEL, POLICY, type Level } from '../../services/masking'
import { Badge, Metric, Page, PageHeader, useCountUp } from '../../components/ui'

const sevTone = { Critical: 'burgundy', High: 'copper', Medium: 'sage', Low: 'neutral' } as const

const LEVELS: Level[] = ['raw', 'partial', 'hash', 'token', 'redacted']
const LEVEL_COLOR: Record<Level, string> = { raw: '#B47752', partial: '#A8B7A0', hash: '#5F9A84', token: '#8DBBA8', redacted: '#183D32' }
const SHORT: Record<RoleId, string> = { admin: 'Admin', support: 'Support', analyst: 'Analyst', fraud: 'Fraud', loan: 'Loan', compliance: 'Compliance', dba: 'DBA' }

const axis = { fontSize: 11, fill: '#6B726C' }
const tip = { background: '#fff', border: '1px solid #E3DDD0', borderRadius: 8, padding: '10px 12px', fontSize: 12, boxShadow: '0 12px 28px -12px rgba(24,61,50,.25)' }

function ActivityTip({ active, payload }: TooltipProps<number, string>) {
  if (!active || !payload?.length) return null
  const row = payload[0].payload as (typeof ACTIVITY)[number]
  return (
    <div style={tip}>
      <strong style={{ display: 'block', marginBottom: 4 }}>{row.day}</strong>
      <div>{row.queries} queries evaluated</div>
      <div style={{ color: '#923F46' }}>{row.blocked} blocked · {((row.blocked / row.queries) * 100).toFixed(1)}%</div>
    </div>
  )
}

function ExposureTip({ active, payload, label }: TooltipProps<number, string>) {
  if (!active || !payload?.length) return null
  return (
    <div style={tip}>
      <strong style={{ display: 'block', marginBottom: 4 }}>{label}</strong>
      {payload.filter((p) => Number(p.value) > 0).map((p) => (
        <div key={p.dataKey as string}><i className="dotk" style={{ background: p.color }} /> {p.name}: {p.value} of {FIELDS.length} fields</div>
      ))}
    </div>
  )
}

export default function Overview() {
  // All metrics are derived from the shared dataset — no unrelated random values.
  const protectedFields = SCHEMA.reduce((a, t) => a + t.protected, 0)
  const detectedPii = SCHEMA.reduce((a, t) => a + t.pii, 0)
  const evaluated = ACTIVITY.reduce((a, d) => a + d.queries, 0)
  const blocked = ACTIVITY.reduce((a, d) => a + d.blocked, 0)
  const openAlerts = INCIDENTS.filter((i) => i.status !== 'Contained').length
  const coverage = Math.round((protectedFields / detectedPii) * 100)
  const coverageNum = useCountUp(coverage)

  const peak = ACTIVITY.reduce((a, d) => (d.blocked > a.blocked ? d : a), ACTIVITY[0])
  const maxRate = Math.max(...ACTIVITY.map((d) => d.blocked / d.queries))

  const rings = SCHEMA.map((t) => ({ name: t.table, pct: Math.round((t.protected / t.pii) * 100), gap: t.pii - t.protected, protected: t.protected, pii: t.pii }))

  const exposure = ALL_ROLES.map((r) => {
    const row: Record<string, string | number> = { role: SHORT[r.id] }
    LEVELS.forEach((l) => {
      row[l] = FIELDS.filter((f) => POLICY[r.id][f.key] === l).length
    })
    return row
  })
  const rawRoles = ALL_ROLES.filter((r) => FIELDS.some((f) => POLICY[r.id][f.key] === 'raw'))
  const rawFields = FIELDS.filter((f) => ALL_ROLES.some((r) => POLICY[r.id][f.key] === 'raw'))
  const rawHigh = rawFields.some((f) => f.sensitivity === 'High')

  return (
    <Page>
      <PageHeader
        eyebrow="Privacy control · Administrator"
        title="Overview"
        sub="Policy coverage, query activity and open security work across the synthetic banking dataset."
      />

      <div className="metrics">
        <Metric label="Protected fields" value={protectedFields} hint={`of ${detectedPii} detected PII`} />
        <Metric label="Detected PII" value={detectedPii} hint="across 6 tables" />
        <Metric label="Active policies" value={ACTIVE_POLICIES} />
        <Metric label="Queries evaluated" value={evaluated} hint="last 14 days" spark={ACTIVITY.map((d) => d.queries)} />
        <Metric label="Blocked queries" value={blocked} tone="burgundy" hint={`${((blocked / evaluated) * 100).toFixed(1)}% of total`} spark={ACTIVITY.map((d) => d.blocked)} />
        <Metric label="Open alerts" value={openAlerts} tone="copper" />
        <Metric label="Pending approvals" value={PENDING_APPROVALS.length} />
      </div>

      <div className="grid-2">
        <section className="card fill">
          <div className="card-head">
            <h3>Security activity</h3>
            <span className="legend">
              <span><i style={{ background: '#183D32' }} /> Queries</span>
              <span><i style={{ background: '#923F46' }} /> Blocked</span>
            </span>
          </div>
          <div className="chart-fill">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={ACTIVITY} margin={{ top: 16, right: 0, left: -16, bottom: 0 }}>
                <defs>
                  <linearGradient id="gQ" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#183D32" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="#183D32" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" vertical={false} />
                <XAxis dataKey="day" tick={axis} tickLine={false} axisLine={false} interval={2} />
                <YAxis yAxisId="q" tick={axis} tickLine={false} axisLine={false} />
                <YAxis yAxisId="b" orientation="right" tick={{ ...axis, fill: '#923F46' }} tickLine={false} axisLine={false} domain={[0, 'dataMax + 6']} width={30} />
                <Tooltip content={<ActivityTip />} cursor={{ stroke: '#B47752', strokeDasharray: '3 3' }} />
                <Area yAxisId="q" type="monotone" dataKey="queries" name="Queries" stroke="#183D32" fill="url(#gQ)" strokeWidth={2.2} animationDuration={1500} />
                <Bar yAxisId="b" dataKey="blocked" name="Blocked" fill="#923F46" radius={[3, 3, 0, 0]} barSize={9} animationBegin={500} animationDuration={900} />
                <ReferenceDot yAxisId="b" x={peak.day} y={peak.blocked} r={5.5} fill="#fff" stroke="#923F46" strokeWidth={2} label={{ value: `Peak · ${peak.blocked} blocked`, position: 'top', fontSize: 11, fill: '#923F46' }} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="strip" aria-label="Block rate by day">
            <span className="strip-label">Block rate by day</span>
            <div className="strip-cells">
              {ACTIVITY.map((d, i) => {
                const rate = d.blocked / d.queries
                return (
                  <motion.i key={d.day} title={`${d.day}: ${(rate * 100).toFixed(1)}% blocked`} initial={{ opacity: 0, scale: 0.4 }} animate={{ opacity: 0.18 + 0.82 * (rate / maxRate), scale: 1 }} transition={{ delay: 0.9 + i * 0.04 }} />
                )
              })}
            </div>
            <span className="strip-label">{(Math.min(...ACTIVITY.map((d) => d.blocked / d.queries)) * 100).toFixed(1)}–{(maxRate * 100).toFixed(1)}%</span>
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h3>Masking coverage</h3>
            <span className="muted small">PII columns protected</span>
          </div>
          <div className="ring">
            <ResponsiveContainer width="100%" height="100%">
              <RadialBarChart data={rings} innerRadius="44%" outerRadius="100%" startAngle={90} endAngle={-270} barSize={8}>
                <PolarAngleAxis type="number" domain={[0, 100]} tick={false} />
                <RadialBar dataKey="pct" background={{ fill: '#EFE9DD' }} cornerRadius={6} animationDuration={1500}>
                  {rings.map((r) => (
                    <Cell key={r.name} fill={r.gap ? '#B47752' : '#183D32'} />
                  ))}
                </RadialBar>
              </RadialBarChart>
            </ResponsiveContainer>
            <div className="ring-center">
              <strong>{coverageNum}%</strong>
              <span>{protectedFields} of {detectedPii} fields</span>
            </div>
          </div>
          <ul className="coverage">
            {rings.map((t, i) => (
              <li key={t.name}>
                <div className="row between small">
                  <span className="mono">{t.name}</span>
                  <span className={t.gap ? 'copper' : ''}>{t.protected}/{t.pii}{t.gap ? ` · ${t.gap} to review` : ''}</span>
                </div>
                <div className="bar"><motion.i initial={{ width: 0 }} animate={{ width: `${t.pct}%` }} transition={{ duration: 1, delay: 0.3 + i * 0.08, ease: [0.22, 1, 0.36, 1] }} style={{ background: t.gap ? 'var(--copper)' : 'var(--forest)' }} /></div>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h3>What each role can see</h3>
            <span className="muted small">{FIELDS.length} fields per role, from the live policy</span>
          </div>
          <div className="legend wide">
            {LEVELS.map((l) => (
              <span key={l}><i style={{ background: LEVEL_COLOR[l] }} /> {LEVEL_LABEL[l]}</span>
            ))}
          </div>
          <div style={{ height: 292 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart layout="vertical" data={exposure} margin={{ top: 6, right: 12, left: 0, bottom: 0 }} barCategoryGap={9}>
                <CartesianGrid stroke="#E8E1D5" strokeDasharray="2 5" horizontal={false} />
                <XAxis type="number" domain={[0, FIELDS.length]} ticks={[0, 2, 4, 6]} tick={axis} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="role" width={78} tick={{ ...axis, fill: '#272B28' }} tickLine={false} axisLine={false} />
                <Tooltip content={<ExposureTip />} cursor={{ fill: 'rgba(24,61,50,.05)' }} />
                {LEVELS.map((l, i) => (
                  <Bar key={l} dataKey={l} name={LEVEL_LABEL[l]} stackId="a" fill={LEVEL_COLOR[l]} animationBegin={i * 140} animationDuration={900} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="note">
            {rawFields.length
              ? `Only ${rawFields.map((f) => f.label.toLowerCase()).join(' and ')} ${rawFields.length === 1 ? 'is' : 'are'} ever shown unmasked — to ${rawRoles.map((r) => SHORT[r.id]).join(', ')}.`
              : 'No role sees any field unmasked.'}{' '}
            {rawHigh ? 'Some high-sensitivity fields are visible raw and need review.' : 'No high-sensitivity field is shown raw to any role.'}
          </p>
        </section>

        <section className="card">
          <div className="card-head">
            <h3>Emergency approvals</h3>
            <Badge tone="copper">Two-key</Badge>
          </div>
          <ul className="approvals">
            {PENDING_APPROVALS.map((a) => (
              <li key={a.id}>
                <div className="row between">
                  <strong className="mono">{a.id}</strong>
                  <span className="small">{a.approvals} of 2 approvals</span>
                </div>
                <div className="small">{a.scope}</div>
                <div className="muted small">{a.requester} — {a.reason}</div>
                <div className="pips"><i className={a.approvals >= 1 ? 'on' : ''} /><i className={a.approvals >= 2 ? 'on' : ''} /></div>
              </li>
            ))}
          </ul>
          <p className="note">
            The Administrator role does not grant raw-data access. Access needs two distinct approvers (never the requester); the 30-minute timer starts only after the second approval. Expiry is simulated here until FastAPI enforces it.
          </p>
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h3>Recent incidents</h3>
          <Link className="link small" to="/agents">Open Agent Activity Center →</Link>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>ID</th><th>Incident</th><th>Severity</th><th>Source</th><th>Status</th></tr>
            </thead>
            <tbody>
              {INCIDENTS.map((i) => (
                <tr key={i.id}>
                  <td className="mono">{i.id}</td>
                  <td>{i.title}<div className="muted small">{i.when}</div></td>
                  <td><Badge tone={sevTone[i.severity]}>{i.severity}</Badge></td>
                  <td>{i.source}</td>
                  <td><span className={`st st-${i.status}`}>{i.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </Page>
  )
}
