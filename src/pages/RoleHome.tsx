import { motion } from 'framer-motion'
import { useAuth } from '../services/auth'
import { CUSTOMERS } from '../data/mock'
import { FIELDS, LEVEL_LABEL, POLICY, maskCustomer, type Level } from '../services/masking'
import { Badge, LevelChip, Page, PageHeader } from '../components/ui'
import Scramble from '../components/Scramble'

const LEVELS: Level[] = ['raw', 'partial', 'hash', 'token', 'redacted']
const LEVEL_COLOR: Record<Level, string> = { raw: '#B47752', partial: '#A8B7A0', hash: '#5F9A84', token: '#8DBBA8', redacted: '#183D32' }

export default function RoleHome() {
  const { role } = useAuth()
  if (!role) return null
  const policy = POLICY[role.id]
  const mix = LEVELS.map((l) => ({ l, n: FIELDS.filter((f) => policy[f.key] === l).length })).filter((x) => x.n > 0)

  return (
    <Page>
      <PageHeader
        eyebrow={`${role.label} workspace`}
        title="Your workspace"
        sub="This is the live masking policy for your role, applied to the shared synthetic dataset. Full module screens plug in next."
      />

      <div className="grid-2">
        <section className="card">
          <div className="card-head"><h3>Your masking policy</h3><span className="muted small">Central policy service</span></div>
          <div className="mix" aria-label="Share of fields by masking level">
            {mix.map((m, i) => (
              <motion.i key={m.l} title={`${LEVEL_LABEL[m.l]}: ${m.n}`} style={{ background: LEVEL_COLOR[m.l] }} initial={{ flexGrow: 0 }} animate={{ flexGrow: m.n }} transition={{ duration: 0.9, delay: 0.25 + i * 0.1, ease: [0.22, 1, 0.36, 1] }} />
            ))}
          </div>
          <div className="legend wide">
            {mix.map((m) => (
              <span key={m.l}><i style={{ background: LEVEL_COLOR[m.l] }} /> {LEVEL_LABEL[m.l]} · {m.n}</span>
            ))}
          </div>
          <table className="table compact">
            <thead><tr><th>Field</th><th>Sensitivity</th><th>You see</th></tr></thead>
            <tbody>
              {FIELDS.map((f) => (
                <tr key={f.key}>
                  <td>{f.label}</td>
                  <td><Badge tone={f.sensitivity === 'High' ? 'burgundy' : f.sensitivity === 'Medium' ? 'copper' : 'neutral'}>{f.sensitivity}</Badge></td>
                  <td><LevelChip level={policy[f.key]} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="note">No role receives raw PII by default. Raw access requires a reason, a scope and two distinct approvers.</p>
        </section>

        <section className="card">
          <div className="card-head"><h3>Modules for this role</h3><Badge tone="sage">Next build</Badge></div>
          <ul className="modules">
            {role.modules.map((m) => <li key={m}>{m}</li>)}
          </ul>
        </section>
      </div>

      <section className="card">
        <div className="card-head"><h3>Masked customer sample</h3><span className="muted small">Source records unchanged · duplicate test record CUS-1007-T intentionally kept</span></div>
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>ID</th>{FIELDS.map((f) => <th key={f.key}>{f.label}</th>)}</tr></thead>
            <tbody>
              {CUSTOMERS.map((c, r) => {
                const m = maskCustomer(c, role.id)
                return (
                  <tr key={c.id}>
                    <td className="mono">{c.id}</td>
                    {FIELDS.map((f, k) => <td key={f.key} className="mono"><Scramble text={m[f.key]} delay={r * 60 + k * 40} duration={480} /></td>)}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </Page>
  )
}
