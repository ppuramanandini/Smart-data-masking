import { memo, useEffect, useRef, useState, type PointerEvent } from 'react'
import { motion, useMotionValue, useSpring, useTransform, type Variants } from 'framer-motion'
import { KeyRound, ShieldAlert } from 'lucide-react'
import ShieldMark from '../../components/ShieldMark'
import Scramble from '../../components/Scramble'
import { LevelChip } from '../../components/ui'
import { CUSTOMERS, INCIDENTS, PENDING_APPROVALS } from '../../data/mock'
import { FIELDS, POLICY, maskCustomer } from '../../services/masking'
import type { RoleId } from '../../data/roles'

const INNOVATIONS = [
  'Dynamic masking of structured fields',
  'Agentic AI security orchestration',
  'NER-based masking of CRM notes',
  'Privacy-preserving condition checks',
  'Cross-query inference blocking',
  'LLM privacy proxy',
  'Two-key emergency unmasking',
  'Format-preserving encryption interface',
]

const REEL: { id: RoleId; label: string }[] = [
  { id: 'support', label: 'Support' },
  { id: 'analyst', label: 'Analyst' },
  { id: 'fraud', label: 'Fraud' },
  { id: 'loan', label: 'Loan' },
  { id: 'dba', label: 'DBA' },
]
const CYCLE_MS = 3800

/** Topographic rings — the "image" behind everything. Pure SVG, no network. */
const Contours = memo(function Contours() {
  const rings = Array.from({ length: 17 }, (_, k) => {
    const r = 70 + k * 34
    let d = ''
    for (let i = 0; i <= 96; i++) {
      const a = (i / 96) * Math.PI * 2
      const w = 1 + 0.09 * Math.sin(3 * a + k * 0.7) + 0.05 * Math.sin(5 * a - k * 1.3) + 0.03 * Math.sin(9 * a + k)
      d += `${i ? 'L' : 'M'}${(Math.cos(a) * r * w).toFixed(1)} ${(Math.sin(a) * r * w * 0.82).toFixed(1)}`
    }
    return { d: d + 'Z', major: k % 4 === 0 }
  })
  return (
    <svg className="contours" viewBox="-620 -520 1240 1040" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <g>
        {rings.map((r, i) => (
          <path key={i} d={r.d} fill="none" stroke={r.major ? 'rgba(227,169,127,.30)' : 'rgba(255,255,255,.075)'} strokeWidth={r.major ? 1.4 : 1} />
        ))}
      </g>
    </svg>
  )
})

/** One customer record, re-rendered through each role's real masking policy. */
function Specimen() {
  const [i, setI] = useState(0)
  const [prog, setProg] = useState(0)
  const [hold, setHold] = useState(false)
  const progRef = useRef(0)
  const record = CUSTOMERS[0]
  const role = REEL[i].id
  const masked = maskCustomer(record, role)
  const policy = POLICY[role]

  useEffect(() => {
    if (hold) return
    const id = window.setInterval(() => {
      progRef.current += 70 / CYCLE_MS
      if (progRef.current >= 1) {
        progRef.current = 0
        setI((x) => (x + 1) % REEL.length)
      }
      setProg(progRef.current)
    }, 70)
    return () => window.clearInterval(id)
  }, [hold])

  const pick = (idx: number) => {
    progRef.current = 0
    setProg(0)
    setI(idx)
  }

  return (
    <div className="spec" onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)} onFocus={() => setHold(true)} onBlur={() => setHold(false)}>
      <div className="spec-head">
        <div>
          <div className="spec-title">Customer record</div>
          <div className="spec-live"><i /> <span className="mono">{record.id}</span> · source row unchanged</div>
        </div>
      </div>
      <div className="spec-tabs" role="tablist" aria-label="View this record as">
        <span className="spec-as">Viewing as</span>
        {REEL.map((r, idx) => (
          <button key={r.id} role="tab" aria-selected={idx === i} className={`spec-tab ${idx === i ? 'on' : ''}`} onClick={() => pick(idx)}>
            {r.label}
            {idx === i && <i style={{ width: `${prog * 100}%` }} />}
          </button>
        ))}
      </div>
      <dl className="spec-rows">
        <span key={role} className="scan" aria-hidden="true" />
        {FIELDS.map((f, idx) => (
          <div className="spec-row" key={f.key}>
            <dt>{f.label}</dt>
            <dd><Scramble text={masked[f.key]} delay={idx * 70} /></dd>
            <LevelChip level={policy[f.key]} />
          </div>
        ))}
      </dl>
    </div>
  )
}

const item: Variants = {
  hidden: { opacity: 0, y: 16 },
  show: { opacity: 1, y: 0, transition: { duration: 0.7, ease: [0.22, 1, 0.36, 1] } },
}

export default function LoginHero() {
  const mx = useMotionValue(0)
  const my = useMotionValue(0)
  const sx = useSpring(mx, { stiffness: 70, damping: 18 })
  const sy = useSpring(my, { stiffness: 70, damping: 18 })
  const cardRX = useTransform(sy, [-0.5, 0.5], [9, -9])
  const cardRY = useTransform(sx, [-0.5, 0.5], [-13, 13])
  const cardX = useTransform(sx, [-0.5, 0.5], [-10, 10])
  const ringX = useTransform(sx, [-0.5, 0.5], [18, -18])
  const ringY = useTransform(sy, [-0.5, 0.5], [12, -12])

  const onMove = (e: PointerEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    mx.set((e.clientX - r.left) / r.width - 0.5)
    my.set((e.clientY - r.top) / r.height - 0.5)
  }

  const inc = INCIDENTS[0]
  const emr = PENDING_APPROVALS[0]
  const reel = [...INNOVATIONS, ...INNOVATIONS]

  return (
    <motion.section className="hero" onPointerMove={onMove} initial="hidden" animate="show" variants={{ show: { transition: { staggerChildren: 0.11, delayChildren: 0.2 } } }}>
      <motion.div className="contours-wrap" style={{ x: ringX, y: ringY }}>
        <Contours />
      </motion.div>

      <motion.div className="hero-top" variants={item}>
        <div className="brand brand-lg">
          <ShieldMark size={28} draw />
          <span className="wordmark">NISHJAY</span>
        </div>
        <span className="hero-pill">Smart data masking for banking teams</span>
      </motion.div>

      <div className="hero-body">
        <h1 className="hero-title" aria-label="Every sensitive field, masked by default.">
          {['Every sensitive field,', 'masked by default.'].map((l, n) => (
            <span className="line" key={l} aria-hidden="true">
              <motion.span initial={{ y: '112%' }} animate={{ y: 0 }} transition={{ duration: 0.9, delay: 0.35 + n * 0.14, ease: [0.22, 1, 0.36, 1] }}>
                {l}
              </motion.span>
            </span>
          ))}
        </h1>
        <motion.p className="login-lede" variants={item}>
          Policy-driven masking, auditable access and an AI security agent that cannot approve its own actions. Pick a role below and watch the same record change.
        </motion.p>

        <motion.div className="stage" variants={{ hidden: { opacity: 0, y: 26, filter: 'blur(8px)' }, show: { opacity: 1, y: 0, filter: 'blur(0px)', transition: { duration: 0.9, ease: [0.22, 1, 0.36, 1] } } }}>
          <div className="bcard-wrap">
            <motion.div style={{ rotateX: cardRX, rotateY: cardRY, x: cardX, rotate: 7 }} className="bcard-tilt">
              <div className="bcard" aria-hidden="true">
                <span className="bcard-sheen" />
                <div className="bcard-top">
                  <span className="bcard-brand">NISHJAY</span>
                  <span className="bcard-chip" />
                </div>
                <div className="bcard-num mono">•••• •••• •••• {CUSTOMERS[0].card.slice(-4)}</div>
                <div className="bcard-bot">
                  <span>{maskCustomer(CUSTOMERS[0], 'support').name}</span>
                  <span className="bcard-tag">masked</span>
                </div>
              </div>
            </motion.div>
          </div>

          <Specimen />

          <div className="float-chip a">
            <ShieldAlert size={15} />
            <div>
              <strong>Inference blocked</strong>
              <small className="mono">{inc.id} · firewall</small>
            </div>
          </div>
          <div className="float-chip b">
            <KeyRound size={15} />
            <div>
              <strong>Two-key request</strong>
              <small className="mono">{emr.id} · {emr.approvals} of 2</small>
            </div>
          </div>
        </motion.div>
      </div>

      <motion.div className="hero-foot" variants={item}>
        <div className="marquee" aria-label="Capabilities">
          <div className="marquee-track">
            {reel.map((t, n) => (
              <span key={n} aria-hidden={n >= INNOVATIONS.length}><i />{t}</span>
            ))}
          </div>
        </div>
        <div className="login-brand-foot">Synthetic data only · Demo environment · No real banking records</div>
      </motion.div>
    </motion.section>
  )
}
