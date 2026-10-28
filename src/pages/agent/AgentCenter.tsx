import { useEffect, useMemo, useState } from 'react'
import { motion } from 'framer-motion'
import { Area, AreaChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from 'recharts'
import { Check, Pause, Play, RotateCcw, ShieldAlert } from 'lucide-react'
import { SCENARIOS, SIGNALS, TOOLS } from '../../data/agent'
import { Badge, Page, PageHeader, SimTag, useTween } from '../../components/ui'

const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

function Gauge({ value }: { value: number }) {
  const shown = useTween(value)
  const r = 46
  const c = 2 * Math.PI * r * 0.75
  const hot = value >= 70
  const color = hot ? 'var(--burgundy)' : value >= 40 ? 'var(--copper)' : 'var(--forest)'
  const at = (v: number, rad: number) => {
    const a = ((135 + v * 2.7) * Math.PI) / 180
    return { x: 60 + Math.cos(a) * rad, y: 60 + Math.sin(a) * rad }
  }
  return (
    <svg viewBox="0 0 120 120" className={`gauge ${hot ? 'hot' : ''}`} role="img" aria-label={`Risk score ${value} out of 100`}>
      {[0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100].map((v) => {
        const a = at(v, 54.5)
        const b = at(v, v % 50 === 0 ? 59 : 57.2)
        return <line key={v} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={v === 70 ? 'var(--burgundy)' : '#cdc5b3'} strokeWidth={v === 70 ? 1.6 : 1} strokeLinecap="round" />
      })}
      <circle cx="60" cy="60" r={r} fill="none" stroke="var(--sand)" strokeWidth="9" strokeDasharray={`${c} 999`} strokeLinecap="round" transform="rotate(135 60 60)" />
      <circle cx="60" cy="60" r={r} fill="none" stroke={color} strokeWidth="9" strokeDasharray={`${(c * value) / 100} 999`} strokeLinecap="round" transform="rotate(135 60 60)" style={{ transition: 'stroke-dasharray .7s cubic-bezier(.22,1,.36,1), stroke .4s' }} />
      <text x="60" y="64" textAnchor="middle" className="gauge-num" style={{ fill: color }}>{shown}</text>
      <text x="60" y="80" textAnchor="middle" className="gauge-sub">risk / 100</text>
    </svg>
  )
}

export default function AgentCenter() {
  const [scId, setScId] = useState(SCENARIOS[0].id)
  const sc = useMemo(() => SCENARIOS.find((s) => s.id === scId)!, [scId])
  const [done, setDone] = useState(0)
  const [running, setRunning] = useState(false)
  const [stamps, setStamps] = useState<string[]>([])

  const total = sc.steps.length
  const finished = done >= total
  const paused = !running && done > 0 && !finished

  const reset = () => {
    setRunning(false)
    setDone(0)
    setStamps([])
  }

  useEffect(() => {
    if (!running) return
    if (done >= total) {
      setRunning(false)
      return
    }
    const id = window.setTimeout(() => {
      setDone((d) => d + 1)
      setStamps((s) => [...s, new Date().toLocaleTimeString('en-GB')])
    }, reduced() ? 300 : 1500)
    return () => window.clearTimeout(id)
  }, [running, done, total])

  const run = () => {
    if (finished) {
      setDone(0)
      setStamps([])
    }
    setRunning(true)
  }

  const risk = done > 0 ? sc.steps[done - 1].risk : sc.baseline
  const current = sc.steps[Math.min(done, total - 1)]
  const status = finished ? 'Complete' : running ? 'Working' : paused ? 'Paused' : 'Idle'
  const statusTone = finished ? 'green' : running ? 'copper' : 'neutral'
  const approvalDone = sc.humanApprovalsRequired ? false : done > sc.approvalStep
  const used = new Set(sc.steps.map((s) => s.tool))
  const calls = sc.steps.slice(0, done)
  const traj: { n: number; risk: number | null }[] = [{ n: 0, risk: sc.baseline }, ...sc.steps.map((s, i) => ({ n: i + 1, risk: i < done ? s.risk : null }))]

  return (
    <Page>
      <PageHeader
        eyebrow="Agentic AI security orchestrator"
        title="Agent Activity Center"
        sub="A deterministic mock orchestrator. Every action below is simulated and recorded as a concise, auditable summary."
        right={<SimTag>Simulation — no real tools or models</SimTag>}
      />

      <div className="scenario-tabs" role="tablist">
        {SCENARIOS.map((s) => (
          <button key={s.id} role="tab" aria-selected={s.id === scId} className={s.id === scId ? 'on' : ''} onClick={() => { setScId(s.id); reset() }}>
            {s.id === scId && <motion.span layoutId="sc-pill" className="sc-pill" transition={{ type: 'spring', stiffness: 420, damping: 36 }} />}
            <span className="sc-t">{s.label}</span>
          </button>
        ))}
      </div>

      <div className="agent-top">
        <section className="card agent-status">
          <div className="row between">
            <div>
              <div className="eyebrow">Agent status</div>
              <div className="row gap-sm" style={{ marginTop: 4 }}>
                <span className={`pulse ${running ? 'on' : ''}`} />
                <Badge tone={statusTone}>{status}</Badge>
              </div>
            </div>
            <div className="row gap-sm">
              {!running && !paused && <button className="btn btn-primary" onClick={run}><Play size={14} /> {finished ? 'Run again' : 'Run'}</button>}
              {running && <button className="btn btn-ghost" onClick={() => setRunning(false)}><Pause size={14} /> Pause</button>}
              {paused && <button className="btn btn-primary" onClick={() => setRunning(true)}><Play size={14} /> Resume</button>}
              <button className="btn btn-ghost" onClick={reset} disabled={done === 0 && !running}><RotateCcw size={14} /> Reset</button>
            </div>
          </div>
          <div className="task">
            <span className="muted small">Current task</span>
            <p>{finished ? 'Scenario complete — result verified' : done === 0 && !running ? 'Waiting for a signal' : current.title}</p>
          </div>
          <div className="signal">
            <span className="muted small">Trigger signal</span>
            <p>{sc.signal}</p>
          </div>
          <div className={`progress ${running ? 'live' : ''}`}><i style={{ width: `${(done / total) * 100}%` }} /></div>
          <div className="muted small">{done} of {total} steps</div>
          <div className="traj">
            <div className="traj-title">Risk trajectory</div>
            <ResponsiveContainer width="100%" height={150}>
              <AreaChart data={traj} margin={{ top: 8, right: 8, left: -22, bottom: 0 }}>
                <defs>
                  <linearGradient id="gRisk" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#B47752" stopOpacity={0.35} />
                    <stop offset="100%" stopColor="#B47752" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <XAxis dataKey="n" hide />
                <YAxis domain={[0, 100]} ticks={[0, 40, 70, 100]} tick={{ fontSize: 10, fill: '#6B726C' }} tickLine={false} axisLine={false} />
                <ReferenceLine y={70} stroke="#923F46" strokeDasharray="3 3" />
                <Area type="monotone" dataKey="risk" stroke="#B47752" strokeWidth={2} fill="url(#gRisk)" dot={{ r: 3, fill: '#fff', stroke: '#B47752', strokeWidth: 1.5 }} isAnimationActive={false} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>

        <section className="card gauge-card">
          <div className="eyebrow">Risk score</div>
          <Gauge value={risk} />
          <div className="muted small center">
            {risk >= 70 ? 'Above restriction threshold (70)' : risk >= 40 ? 'Elevated' : 'Within normal range'}
          </div>
        </section>
      </div>

      <div className="agent-grid">
        <section className="card">
          <div className="card-head">
            <h3>Execution timeline</h3>
            <span className="muted small">Decision summaries only</span>
          </div>
          <ol className="timeline">
            {sc.steps.map((s, i) => {
              const state = i < done ? 'done' : i === done && running ? 'active' : i === done && paused ? 'paused' : 'pending'
              return (
                <motion.li key={s.tool + i} className={`tl ${state}`} initial={false} animate={{ opacity: state === 'pending' ? 0.5 : 1 }}>
                  <span className="tl-dot">{state === 'done' ? <Check size={12} /> : i + 1}</span>
                  <div className="tl-body">
                    <div className="row between wrap">
                      <strong>{s.title}</strong>
                      <span className="row gap-sm">
                        <Badge tone={s.actor === 'policy-engine' ? 'green' : s.actor === 'system' ? 'sage' : 'neutral'}>{s.actor}</Badge>
                        <span className="mono small muted">{stamps[i] ?? '—'}</span>
                      </span>
                    </div>
                    <div className="mono small tool">{s.tool}</div>
                    {(state === 'done' || state === 'active') && (
                      <motion.div style={{ overflow: 'hidden' }} initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}>
                      <div className="io">
                        <div><span>Input</span>{s.input}</div>
                        {state === 'done' && <div><span>Output</span>{s.output}</div>}
                        {state === 'done' && <div className="muted"><span>Note</span>{s.note}</div>}
                        {state === 'active' && <div className="muted"><span>Status</span>Running…</div>}
                      </div>
                      </motion.div>
                    )}
                  </div>
                </motion.li>
              )
            })}
          </ol>
        </section>

        <div className="stack">
          <section className="card">
            <div className="card-head"><h3>Action approval</h3></div>
            <div className="approval-row">
              <p className="small">{sc.approvalText}</p>
              {sc.humanApprovalsRequired ? (
                <>
                  <div className="pips"><i /><i /></div>
                  <Badge tone="copper">{done >= total ? '0 of 2 human approvals' : 'Not yet routed'}</Badge>
                  <p className="muted small">The 30-minute grant timer has not started. It begins only after two distinct human approvers sign off.</p>
                </>
              ) : (
                <Badge tone={approvalDone ? 'green' : 'neutral'}>{approvalDone ? 'Validated by policy engine' : 'Awaiting validation'}</Badge>
              )}
            </div>
            <div className="guard"><ShieldAlert size={14} /> Agent self-approval, policy bypass and silent rule changes are blocked by design.</div>
          </section>

          <section className="card">
            <div className="card-head"><h3>Incoming signals</h3></div>
            <ul className="signals">
              {SIGNALS.map((s) => (
                <li key={s.id} className={s.id === scId ? 'on' : ''}>
                  <span>{s.text}</span><small>{s.age}</small>
                </li>
              ))}
            </ul>
          </section>

          <section className="card">
            <div className="card-head"><h3>Security tools</h3><span className="muted small">{TOOLS.length} registered</span></div>
            <ul className="tools">
              {TOOLS.map((t) => (
                <li key={t.name} className={used.has(t.name) ? 'used' : ''}>
                  <span className="mono">{t.name}</span><small>{t.access}</small>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>

      <section className="card">
        <div className="card-head">
          <h3>Tool-call history</h3>
          <span className="muted small">{calls.length} call{calls.length === 1 ? '' : 's'} this run</span>
        </div>
        {calls.length === 0 ? (
          <div className="empty">No tool calls yet. Choose a scenario and press Run.</div>
        ) : (
          <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>Time</th><th>Tool</th><th>Actor</th><th>Result</th><th>Status</th></tr></thead>
              <tbody>
                {calls.map((c, i) => (
                  <motion.tr key={i} initial={{ opacity: 0, x: -12 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.3 }}>
                    <td className="mono">{stamps[i]}</td>
                    <td className="mono">{c.tool}</td>
                    <td>{c.actor}</td>
                    <td>{c.output}</td>
                    <td><Badge tone="green">OK</Badge></td>
                  </motion.tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {finished && (
          <div className="result">
            <strong>Result</strong>
            <span>
              {sc.humanApprovalsRequired
                ? 'Request routed to human approvers. No access granted.'
                : `Scenario verified · residual risk ${risk}.`}{' '}
              Audit references: <span className="mono">{sc.audit.join(', ')}</span> <SimTag />
            </span>
          </div>
        )}
      </section>
    </Page>
  )
}
