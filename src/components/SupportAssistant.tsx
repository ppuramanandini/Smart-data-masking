// The privacy-preserving AI assistant for the Customer Support workspace (Task 05): the full-page workspace and the
// floating drawer share this component. Every stage shown comes from the server's response for that request; nothing
// here simulates detection, tokenisation or validation. No email can be sent: no email service is configured.

import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Check, Copy, Loader2, Send, ShieldCheck, Sparkles, X } from 'lucide-react'
import { ErrorBox, LoadState } from './admin'
import { StageList } from './support'
import { ApiError } from '../services/api'
import { useApi } from '../services/useApi'
import { supportApi, type AssistMode, type AssistResult, type AssistantStatus } from '../services/support'

/** Task 06: the analyst workspace reuses this component with its own modes and endpoint (same privacy gateway). */
export interface AssistantClient {
  modes: [string, string][]
  status: (signal?: AbortSignal) => Promise<AssistantStatus>
  /** Sends the prompt; `context` is what the page attached (a record for support, a query run or SQL for analysts). */
  submit: (mode: string, prompt: string) => Promise<AssistResult>
  contextLabel?: string | null
  clearContext?: () => void
}

const MODES: [AssistMode, string][] = [['explain', 'Explain'], ['analyze', 'Analyze'], ['draft_email', 'Draft Email']]
const STATUS_TEXT: Record<AssistResult['status'], string> = {
  completed: 'Ready for your review',
  model_unavailable: 'No AI model is configured — nothing was sent',
  blocked: 'Blocked: personal data could not be removed safely — nothing was sent',
  failed: 'The request failed — no output',
}

interface Exchange {
  id: number
  mode: string
  result: AssistResult
}

export function AssistantWorkspace({ compact, initialMode, initialPrompt, initialContext, client }: {
  compact?: boolean; initialMode?: string; initialPrompt?: string; initialContext?: { table: string; record_id: number } | null; client?: AssistantClient
}) {
  const status = useApi((s) => (client ? client.status(s) : supportApi.assistantStatus(s)), 'assistant-status')
  const modes = client?.modes ?? MODES
  const [mode, setMode] = useState<string>(initialMode ?? modes[0][0])
  const [prompt, setPrompt] = useState(initialPrompt ?? '')
  const [context, setContext] = useState<{ table: string; record_id: number } | null>(initialContext ?? null)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [history, setHistory] = useState<Exchange[]>([])
  const seq = useRef(0)
  useEffect(() => { if (initialPrompt) setPrompt(initialPrompt) }, [initialPrompt])
  useEffect(() => { if (initialContext) setContext(initialContext) }, [initialContext])

  const ask = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy || !prompt.trim()) return
    setBusy(true)
    setFail(null)
    try {
      const result = client
        ? await client.submit(mode, prompt.trim())
        : await supportApi.assist({ mode: mode as AssistMode, prompt: prompt.trim(), table: context?.table ?? null, record_id: context?.record_id ?? null })
      seq.current += 1
      setHistory((h) => [...h, { id: seq.current, mode, result }])
      setPrompt('') // the typed text (which may hold personal data) is not kept in the page
    } catch (err) {
      setFail(err instanceof ApiError ? err : new ApiError(0, 'client_error', 'The assistant could not be reached.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={`assistant-ws${compact ? ' compact' : ''}`}>
      <LoadState loading={status.loading && !status.data} error={status.error} onRetry={status.reload} label="assistant status">
        {status.data && (
          <div className={`shield ${status.data.model_configured ? 'on' : 'off'}`} role="status" aria-label="Privacy Shield status">
            <ShieldCheck size={15} />
            <div>
              <strong>Privacy Shield active</strong>
              <div className="small muted">
                Detection: {status.data.detector}. Model: {status.data.model ?? 'not configured (no request leaves the server)'}.
                Email service: {status.data.email_service ?? 'none configured'}.
              </div>
            </div>
          </div>
        )}
      </LoadState>

      <div className="conversation" aria-live="polite">
        {history.length === 0 && <div className="state">Ask a question or request a draft. Personal data is replaced by placeholders before any model sees it.</div>}
        {history.map((x) => <ExchangeView key={x.id} x={x} />)}
      </div>

      <form onSubmit={ask} className="assistant-form" aria-label="Ask the assistant">
        <div className="chips" role="radiogroup" aria-label="Mode">
          {modes.map(([m, label]) => (
            <button key={m} type="button" role="radio" aria-checked={mode === m} className={`chip${mode === m ? ' on' : ''}`} onClick={() => setMode(m)}>{label}</button>
          ))}
        </div>
        {!compact && client && (
          <div className="row gap-sm wrap small">
            <span className="muted">Context:</span>
            {client.contextLabel ? (
              <><span className="mono">{client.contextLabel}</span>{client.clearContext && <button type="button" className="btn btn-ghost btn-sm" onClick={client.clearContext}>Remove</button>}</>
            ) : <span className="muted">none (open a query result or SQL to attach it)</span>}
          </div>
        )}
        {!compact && !client && (
          <div className="row gap-sm wrap small">
            <span className="muted">Record context:</span>
            {context ? (
              <><span className="mono">{context.table} #{context.record_id}</span><button type="button" className="btn btn-ghost btn-sm" onClick={() => setContext(null)}>Remove</button></>
            ) : <span className="muted">none (attach one from a task or record)</span>}
          </div>
        )}
        <textarea className="input" rows={compact ? 3 : 4} maxLength={4000} value={prompt} onChange={(e) => setPrompt(e.target.value)}
          aria-label="Prompt" placeholder={mode === 'draft_email' ? 'Describe the email to draft…' : 'Ask about a record, a policy or a masked value…'} />
        {fail && <ErrorBox error={fail} />}
        <div className="row between">
          <small className="muted">{prompt.length}/4000</small>
          <button className="btn btn-primary btn-sm" type="submit" disabled={busy || !prompt.trim()}>
            {busy ? <Loader2 size={13} className="spin" /> : <Sparkles size={13} />} {busy ? 'Processing…' : 'Run'}
          </button>
        </div>
      </form>
    </div>
  )
}

function ExchangeView({ x }: { x: Exchange }) {
  const r = x.result
  const sources = (r as { sources?: { title: string; version: number; ordinal: number; page: number | null }[] }).sources
  const [draft, setDraft] = useState(r.output ?? '')
  const [editing, setEditing] = useState(false)
  const [reviewed, setReviewed] = useState(false)
  const [copied, setCopied] = useState(false)
  const [open, setOpen] = useState(r.status !== 'completed')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(draft)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1200)
    } catch {
      /* clipboard unavailable */
    }
  }
  return (
    <article className="exchange" aria-label={`Assistant result (${x.mode})`}>
      {r.sanitized_prompt && <div className="sent small"><span className="muted">Sent as (sanitised):</span> <span className="mono">{r.sanitized_prompt}</span></div>}
      <div className={`result-status st-${r.status}`} role="status">{STATUS_TEXT[r.status]}{r.engine ? <small className="muted"> · {r.engine === 'local_template' ? 'local template (no AI model)' : r.engine}</small> : null}</div>
      <button className="btn btn-ghost btn-sm" aria-expanded={open} onClick={() => setOpen((o) => !o)}>Privacy Processing {open ? '▾' : '▸'}</button>
      {open && <StageList stages={r.stages} />}
      {r.warnings.length > 0 && <ul className="problems">{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
      {/* Task 08: sources the SERVER retrieved for this answer (never the model's own claims) */}
      {sources && (
        <div className="small" aria-label="Cited sources">
          <strong>Sources retrieved by the server:</strong>{' '}
          {sources.length
            ? sources.map((s, i) => <span key={i} className="mono">[{i + 1}] {s.title} v{s.version} §{s.ordinal}{s.page ? ` p.${s.page}` : ''}{' '}</span>)
            : <span className="muted">no relevant approved knowledge source was retrieved</span>}
        </div>
      )}
      {r.output !== null && (
        <div className="draft">
          {editing ? (
            <textarea className="input" rows={8} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Edit response" />
          ) : <pre className="draft-text">{draft}</pre>}
          <div className="row gap-sm wrap">
            <button className="btn btn-ghost btn-sm" onClick={copy}>{copied ? <Check size={13} /> : <Copy size={13} />} {copied ? 'Copied' : 'Copy'}</button>
            <button className="btn btn-ghost btn-sm" onClick={() => setEditing((e) => !e)}>{editing ? 'Done editing' : 'Edit'}</button>
            <label className="check small"><input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} /> Reviewed</label>
            {x.mode === 'draft_email' && (
              <button className="btn btn-ghost btn-sm" disabled title="No email service is configured" aria-label="Send (unavailable: no email service is configured)"><Send size={13} /> Send</button>
            )}
          </div>
          {x.mode === 'draft_email' && <p className="muted small">Not sent. No email service is connected: review it, then copy it into your email client.</p>}
        </div>
      )}
    </article>
  )
}

/** Floating assistant: stays mounted in the shell across all six sections, opens a compact drawer in place. */
export function SupportAssistantFab({ client }: { client?: AssistantClient } = {}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="assistant-fab" onClick={() => setOpen(true)} aria-label="Open AI assistant">
        <Sparkles size={18} /> <span>Assistant</span>
      </button>
      <AnimatePresence>
        {open && (
          <motion.aside className="assistant-drawer" role="dialog" aria-label="AI assistant" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 16 }} transition={{ duration: 0.18 }}>
            <div className="row between drawer-head">
              <strong>AI Assistant</strong>
              <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)} aria-label="Close assistant"><X size={14} /></button>
            </div>
            <AssistantWorkspace compact client={client} />
          </motion.aside>
        )}
      </AnimatePresence>
    </>
  )
}
