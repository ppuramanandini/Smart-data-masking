import { useEffect, useRef, useState, type ReactNode } from 'react'
import { motion } from 'framer-motion'
import { LEVEL_LABEL, type Level } from '../services/masking'

const prefersReduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

export function Page({ children }: { children: ReactNode }) {
  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}>
      {children}
    </motion.div>
  )
}

export function PageHeader({ eyebrow, title, sub, right }: { eyebrow: string; title: string; sub?: string; right?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1 className="display">{title}</h1>
        {sub && <p className="sub">{sub}</p>}
      </div>
      {right}
    </header>
  )
}

export function Badge({ tone = 'neutral', children }: { tone?: 'neutral' | 'green' | 'copper' | 'burgundy' | 'sage'; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>
}

export function SimTag({ children = 'Simulated' }: { children?: ReactNode }) {
  return <span className="simtag">{children}</span>
}

/** Colour-coded masking level, shared by the login demo, charts and tables. */
export function LevelChip({ level }: { level: Level }) {
  return <span className={`lvl lvl-${level}`}>{LEVEL_LABEL[level]}</span>
}

export function useCountUp(target: number, ms = 1100) {
  const [v, setV] = useState(0)
  useEffect(() => {
    if (prefersReduced()) {
      setV(target)
      return
    }
    let raf = 0
    const t0 = performance.now()
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / ms)
      setV(Math.round(target * (1 - Math.pow(1 - p, 4))))
      if (p < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, ms])
  return v
}

/** Eases from the previous value to the new one (used by the risk gauge). */
export function useTween(target: number, ms = 600) {
  const [v, setV] = useState(target)
  const from = useRef(target)
  useEffect(() => {
    if (prefersReduced()) {
      from.current = target
      setV(target)
      return
    }
    const a = from.current
    const t0 = performance.now()
    let raf = 0
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / ms)
      const val = a + (target - a) * (1 - Math.pow(1 - p, 3))
      from.current = val
      setV(Math.round(val))
      if (p < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, ms])
  return v
}

export function Sparkline({ data, color = 'var(--forest)', w = 92, h = 30 }: { data: number[]; color?: string; w?: number; h?: number }) {
  const max = Math.max(...data)
  const min = Math.min(...data)
  const pts = data.map((v, i) => [(i / (data.length - 1)) * w, h - 3 - ((v - min) / (max - min || 1)) * (h - 8)])
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ')
  const last = pts[pts.length - 1]
  return (
    <svg className="spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <motion.path d={`${line} L${w} ${h} L0 ${h}Z`} fill={color} opacity={0.1} initial={{ opacity: 0 }} animate={{ opacity: 0.1 }} transition={{ delay: 0.9 }} />
      <motion.path d={line} fill="none" stroke={color} strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 1.1, ease: 'easeOut', delay: 0.15 }} />
      <motion.circle cx={last[0]} cy={last[1]} r={2.6} fill={color} initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ delay: 1.2 }} />
    </svg>
  )
}

export function Metric({ label, value, hint, tone, spark }: { label: string; value: number; hint?: string; tone?: 'burgundy' | 'copper'; spark?: number[] }) {
  const v = useCountUp(value)
  const color = tone === 'burgundy' ? 'var(--burgundy)' : tone === 'copper' ? 'var(--copper)' : 'var(--forest)'
  return (
    <div className="metric">
      <div className="metric-label">{label}</div>
      <div className={`metric-value ${tone ?? ''}`}>{v.toLocaleString('en-IN')}</div>
      {hint && <div className="metric-hint">{hint}</div>}
      {spark && <Sparkline data={spark} color={color} />}
    </div>
  )
}
