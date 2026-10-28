import { useEffect, useState } from 'react'

const GLYPHS = '•*#%&@$0123456789abcdef'
const prefersReduced = () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

const noise = (text: string, settled: number) => {
  let s = ''
  for (let i = 0; i < text.length; i++) {
    s += i < settled || text[i] === ' ' ? text[i] : GLYPHS[Math.floor(Math.random() * GLYPHS.length)]
  }
  return s
}

/** Decodes from random glyphs into `text`, left to right. Re-runs whenever `text` changes. */
export default function Scramble({ text, delay = 0, duration = 520, className }: { text: string; delay?: number; duration?: number; className?: string }) {
  const [out, setOut] = useState(text)

  useEffect(() => {
    if (prefersReduced()) {
      setOut(text)
      return
    }
    setOut(noise(text, 0))
    let raf = 0
    let last = 0
    const start = performance.now() + delay
    const tick = (now: number) => {
      if (now >= start && now - last > 34) {
        last = now
        const p = Math.min(1, (now - start) / duration)
        setOut(p >= 1 ? text : noise(text, Math.floor(p * text.length)))
        if (p >= 1) return
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [text, delay, duration])

  return (
    <span className={className}>
      <span aria-hidden="true">{out}</span>
      <span className="sr-only">{text}</span>
    </span>
  )
}
