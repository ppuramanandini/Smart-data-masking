import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Copy, Sparkles, Trash2, X, Send, Check } from 'lucide-react'
import { useAuth } from '../services/auth'
import { reply, SUGGESTIONS } from '../services/assistant'

interface Msg {
  from: 'user' | 'ai'
  text: string
}

const GREETING: Msg = {
  from: 'ai',
  text: 'Hello. I am the NISHJAY assistant (mock). Ask about masking, blocked queries or emergency access. I only see what your role can see.',
}

export default function AssistantPanel() {
  const { role } = useAuth()
  const [open, setOpen] = useState(false)
  const [msgs, setMsgs] = useState<Msg[]>([GREETING])
  const [text, setText] = useState('')
  const [typing, setTyping] = useState(false)
  const [copied, setCopied] = useState<number | null>(null)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth' })
  }, [msgs, typing, open])

  const send = (q: string) => {
    const t = q.trim()
    if (!t || !role) return
    setMsgs((m) => [...m, { from: 'user', text: t }])
    setText('')
    setTyping(true)
    window.setTimeout(() => {
      setMsgs((m) => [...m, { from: 'ai', text: reply(t, role.id) }])
      setTyping(false)
    }, 700)
  }

  const copy = async (i: number, t: string) => {
    try {
      await navigator.clipboard.writeText(t)
      setCopied(i)
      window.setTimeout(() => setCopied(null), 1200)
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <>
      <motion.button className="assistant-fab" onClick={() => setOpen(true)} aria-label="Open NISHJAY assistant" initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 1.2, type: 'spring', stiffness: 260, damping: 20 }} whileTap={{ scale: 0.95 }}>
        <Sparkles size={18} />
        <span>Assistant</span>
      </motion.button>

      <AnimatePresence>
        {open && (
          <>
            <motion.div className="scrim" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setOpen(false)} />
            <motion.aside
              className="assistant"
              role="dialog"
              aria-label="NISHJAY assistant"
              initial={{ x: 420 }}
              animate={{ x: 0 }}
              exit={{ x: 420 }}
              transition={{ type: 'spring', stiffness: 380, damping: 38 }}
            >
              <div className="assistant-head">
                <div>
                  <div className="display" style={{ fontSize: 20 }}>Assistant</div>
                  <div className="muted small">Mock responses · role-scoped · no external LLM</div>
                </div>
                <div className="row gap-sm">
                  <button className="icon-btn" title="Clear chat" onClick={() => setMsgs([GREETING])}>
                    <Trash2 size={16} />
                  </button>
                  <button className="icon-btn" title="Close" onClick={() => setOpen(false)}>
                    <X size={16} />
                  </button>
                </div>
              </div>

              <div className="assistant-body">
                {msgs.map((m, i) => (
                  <motion.div key={i} className={`bubble ${m.from}`} initial={i === 0 ? false : { opacity: 0, y: 10, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}>
                    <p>{m.text}</p>
                    {m.from === 'ai' && i > 0 && (
                      <button className="icon-btn tiny" title="Copy response" onClick={() => copy(i, m.text)}>
                        {copied === i ? <Check size={13} /> : <Copy size={13} />}
                      </button>
                    )}
                  </motion.div>
                ))}
                {typing && (
                  <div className="bubble ai typing" aria-label="Assistant is typing">
                    <span /><span /><span />
                  </div>
                )}
                <div ref={end} />
              </div>

              <div className="assistant-foot">
                <div className="chips">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} className="chip" onClick={() => send(s)}>
                      {s}
                    </button>
                  ))}
                </div>
                <form
                  className="row gap-sm"
                  onSubmit={(e) => {
                    e.preventDefault()
                    send(text)
                  }}
                >
                  <input className="input" placeholder="Ask about masking, queries, approvals…" value={text} onChange={(e) => setText(e.target.value)} />
                  <button className="btn btn-primary" type="submit" aria-label="Send">
                    <Send size={15} />
                  </button>
                </form>
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  )
}
