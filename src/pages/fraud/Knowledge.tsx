import { useRef, useState } from 'react'
import { Archive, FileUp, Loader2, RefreshCw, Search } from 'lucide-react'
import { Badge, Page, PageHeader } from '../../components/ui'
import { Drawer, ErrorBox, LoadState, Pager, RefreshButton, fmtBytes, fmtDate, humanize } from '../../components/admin'
import { ApiError } from '../../services/api'
import { useAuth } from '../../services/auth'
import { useApi } from '../../services/useApi'
import { knowledgeApi, type KbCategory, type KbSearch, type KbStatus } from '../../services/fraud'

// Task 08: the Knowledge Base. Documents are uploaded to the server, which validates, extracts, chunks, replaces personal
// data, neutralises instruction-like text and indexes them in the background; every status shown is the server's. The
// retrieval test shows exactly the passages an investigation would cite for a question (access-checked on the server).

const LIMIT = 25
export const KB_CATEGORIES: [KbCategory, string][] = [
  ['fraud_policy', 'Fraud Policies'], ['investigation_sop', 'Investigation SOPs'], ['card_transaction_policy', 'Card Transaction Policies'],
  ['escalation_guideline', 'Escalation Guidelines'], ['risk_procedure', 'Risk Procedures'], ['other', 'Other Approved References'],
]
const STATUS: KbStatus[] = ['uploaded', 'validating', 'processing', 'indexed', 'failed', 'archived']
const TONE: Record<KbStatus, 'neutral' | 'green' | 'copper' | 'burgundy' | 'sage'> = {
  uploaded: 'sage', validating: 'sage', processing: 'sage', indexed: 'green', failed: 'burgundy', archived: 'neutral',
}
const ACCEPT = '.pdf,.docx,.txt'

export default function KnowledgeBase({ admin = false }: { admin?: boolean }) {
  const { can } = useAuth()
  const manage = can('knowledge:manage')
  const [q, setQ] = useState('')
  const [applied, setApplied] = useState({ q: '', category: '', status: '' })
  const [category, setCategory] = useState('')
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const [tick, setTick] = useState(0)
  const [open, setOpen] = useState<number | null>(null)
  const query = { q: applied.q || undefined, category: applied.category || undefined, status: applied.status || undefined, limit: LIMIT, offset }
  const list = useApi((s) => knowledgeApi.list(query, s), JSON.stringify(query) + tick)
  const processing = list.data?.items.some((d) => ['uploaded', 'validating', 'processing'].includes(d.status))

  return (
    <Page>
      <PageHeader eyebrow={admin ? 'Administrator · Knowledge' : 'Fraud Investigator · Knowledge'} title="Knowledge Base"
        sub="Company-approved reference documents used by investigation workflows. Text is extracted, personal data is replaced, instruction-like text is neutralised, and passages are indexed for retrieval with citations."
        right={<RefreshButton onClick={() => setTick((t) => t + 1)} loading={list.loading} />} />
      {manage && <Uploader onDone={() => setTick((t) => t + 1)} />}
      <RetrievalTest />
      <section className="card" aria-label="Documents">
        <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setApplied({ q, category, status }); setOffset(0) }}>
          <input className="input grow" value={q} onChange={(e) => setQ(e.target.value)} maxLength={100} placeholder="Search title or file name" aria-label="Search documents" />
          <label className="field-inline"><span>Category</span><select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category filter">
            <option value="">all</option>{KB_CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <label className="field-inline"><span>Status</span><select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter">
            <option value="">all</option>{STATUS.map((s) => <option key={s} value={s}>{s}</option>)}</select></label>
          <button className="btn btn-ghost btn-sm" type="submit">Apply</button>
        </form>
        {list.data && <div className="row gap-sm">{STATUS.map((s) => <span key={s} className="chip">{s}: {list.data!.status_counts[s] ?? 0}</span>)}
          {processing && <span className="muted small"><Loader2 size={12} className="spin" /> processing on the server — refresh to see the new status</span>}</div>}
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="documents">
          <div className="table-wrap"><table className="table compact" aria-label="Knowledge documents">
            <thead><tr><th>Document</th><th>Category</th><th>Version</th><th>Status</th><th>Passages</th><th>Format</th><th>Uploaded</th><th><span className="sr-only">Open</span></th></tr></thead>
            <tbody>{list.data?.items.map((d) => (
              <tr key={d.id}>
                <td className="small"><strong>{d.title}</strong><div className="muted mono">{d.filename}</div></td>
                <td className="small">{KB_CATEGORIES.find(([v]) => v === d.category)?.[1]}</td>
                <td className="small">v{d.version}</td>
                <td><Badge tone={TONE[d.status]}>{d.status}</Badge>{d.error_code && <div className="burgundy-text small">{humanize(d.error_code)}</div>}</td>
                <td className="small">{d.chunk_count}{d.injection_flags ? <div className="muted">{d.injection_flags} neutralised</div> : null}</td>
                <td className="small mono">{d.extension} · {fmtBytes(d.size_bytes)}{d.page_count ? ` · ${d.page_count} p.` : ''}</td>
                <td className="small nowrap">{fmtDate(d.created_at)}</td>
                <td><button className="btn btn-ghost btn-sm" onClick={() => setOpen(d.id)} aria-label={`Open document ${d.title}`}>Open</button></td>
              </tr>
            ))}</tbody>
          </table></div>
          {list.data && <Pager offset={offset} limit={LIMIT} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>
      {open && <DocumentDrawer id={open} manage={manage} onClose={() => setOpen(null)} onChanged={() => setTick((t) => t + 1)} onOpen={setOpen} />}
    </Page>
  )
}

function Uploader({ onDone }: { onDone: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [category, setCategory] = useState<KbCategory>('fraud_policy')
  const [roles, setRoles] = useState<string[]>(['fraud', 'admin'])
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState<{ name: string; ok: boolean; text: string }[]>([])
  const upload = async (files: FileList | null) => {
    if (!files?.length) return
    setBusy(true)
    const out: { name: string; ok: boolean; text: string }[] = []
    for (const f of Array.from(files)) { // one request per file; the server validates each independently
      try {
        const r = await knowledgeApi.upload(f, category, undefined, roles)
        out.push({ name: f.name, ok: true, text: `stored as document #${r.document.id} v${r.document.version} — status ${r.document.status}` })
      } catch (e) {
        const err = e instanceof ApiError ? e : null
        const reason = err?.details?.reason
        out.push({ name: f.name, ok: false, text: `${err?.message ?? 'Upload failed.'}${reason ? ` (${humanize(reason)})` : ''}` })
      }
    }
    setResults(out); setBusy(false); onDone()
    if (input.current) input.current.value = ''
  }
  const toggle = (r: string) => setRoles((cur) => (cur.includes(r) ? cur.filter((x) => x !== r) : [...cur, r]))
  return (
    <section className="card" aria-label="Upload documents">
      <div className="card-head"><h3>Upload documents</h3><span className="muted small">PDF, DOCX or TXT · validated on the server (type, content, size, structure)</span></div>
      <div className="toolbar">
        <label className="field-inline"><span>Category</span><select value={category} onChange={(e) => setCategory(e.target.value as KbCategory)} aria-label="Upload category">
          {KB_CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <span className="small muted">Retrievable by:</span>
        {['fraud', 'admin', 'analyst', 'support'].map((r) => <label key={r} className="check small"><input type="checkbox" checked={roles.includes(r)} onChange={() => toggle(r)} /> {r}</label>)}
      </div>
      <label className="dropzone">
        <FileUp size={18} /><strong>{busy ? 'Uploading…' : 'Choose one or more files'}</strong><span className="small">The bytes are stored in the database; the file name is never used as a path.</span>
        <input ref={input} type="file" multiple accept={ACCEPT} disabled={busy || !roles.length} onChange={(e) => upload(e.target.files)} aria-label="Upload files" style={{ display: 'none' }} />
      </label>
      {results.length > 0 && <ul className="small" aria-label="Upload results">{results.map((r, i) => <li key={i} className={r.ok ? '' : 'burgundy-text'}><span className="mono">{r.name}</span>: {r.text}</li>)}</ul>}
    </section>
  )
}

function RetrievalTest() {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<KbSearch | null>(null)
  const [fail, setFail] = useState<ApiError | null>(null)
  const run = async (e: React.FormEvent) => {
    e.preventDefault()
    if (text.trim().length < 2) return
    setBusy(true); setFail(null)
    try { setRes(await knowledgeApi.search(text.trim())) } catch (err) { setFail(err instanceof ApiError ? err : null) } finally { setBusy(false) }
  }
  return (
    <section className="card" aria-label="Retrieval test">
      <div className="card-head"><h3>Retrieval test</h3><span className="muted small">the passages an investigation would cite (only documents your role may retrieve)</span></div>
      <form className="toolbar" onSubmit={run}>
        <input className="input grow" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} placeholder="e.g. velocity card testing failed transactions" aria-label="Retrieval question" />
        <button className="btn btn-primary btn-sm" disabled={busy || text.trim().length < 2}><Search size={13} /> Retrieve</button>
      </form>
      {fail && <ErrorBox error={fail} />}
      {res && (res.hits.length === 0 ? <p className="small muted">No relevant approved knowledge source was retrieved ({res.searched_passages} passage(s) searched).</p> : (
        <ol className="small" aria-label="Retrieved passages">{res.hits.map((h) => (
          <li key={h.chunk_id}><strong>{h.title} v{h.version}</strong> · passage {h.ordinal}{h.page ? ` · page ${h.page}` : ''}{h.section ? ` · ${h.section}` : ''} · score {h.score}{h.flagged ? ' · contained neutralised instructions' : ''}
            <blockquote className="muted">{h.text.slice(0, 400)}{h.text.length > 400 ? '…' : ''}</blockquote></li>
        ))}</ol>
      ))}
      {res && <p className="muted small">Retriever: {res.model} (sparse lexical vectors with BM25 ranking; not a neural embedding model). A passage must contain at least {res.min_matched_words} of the question's words.</p>}
    </section>
  )
}

function DocumentDrawer({ id, manage, onClose, onChanged, onOpen }: { id: number; manage: boolean; onClose: () => void; onChanged: () => void; onOpen: (id: number) => void }) {
  const d = useApi((s) => knowledgeApi.get(id, s), `kb-${id}`)
  const [fail, setFail] = useState<ApiError | null>(null)
  const act = async (fn: () => Promise<unknown>) => { setFail(null); try { await fn(); d.reload(); onChanged() } catch (e) { setFail(e instanceof ApiError ? e : null) } }
  const doc = d.data?.document
  return (
    <Drawer title={doc ? `${doc.title} v${doc.version}` : `Document #${id}`} onClose={onClose}>
      <LoadState loading={d.loading && !d.data} error={d.error} onRetry={d.reload} label="document">
        {doc && d.data && (
          <div className="stack-sm">
            {fail && <ErrorBox error={fail} />}
            <div className="row gap-sm"><Badge tone={TONE[doc.status]}>{doc.status}</Badge>
              {manage && doc.status === 'failed' && <button className="btn btn-ghost btn-sm" onClick={() => act(() => knowledgeApi.reprocess(id))}><RefreshCw size={13} /> Reprocess</button>}
              {manage && ['indexed', 'failed', 'uploaded'].includes(doc.status) && <button className="btn btn-ghost btn-sm" onClick={() => act(() => knowledgeApi.archive(id))}><Archive size={13} /> Archive</button>}
            </div>
            <dl className="kv small">
              <dt>File</dt><dd className="mono">{doc.filename} · {doc.mime_type} · {fmtBytes(doc.size_bytes)}</dd>
              <dt>SHA-256</dt><dd className="mono">{doc.sha256.slice(0, 16)}…</dd>
              <dt>Category</dt><dd>{KB_CATEGORIES.find(([v]) => v === doc.category)?.[1]}</dd>
              <dt>Retrievable by</dt><dd>{doc.allowed_roles.join(', ')}</dd>
              <dt>Pages / passages</dt><dd>{doc.page_count ?? '—'} / {doc.chunk_count}</dd>
              <dt>Personal data replaced</dt><dd>{doc.pii_redactions}</dd>
              <dt>Instruction-like text neutralised</dt><dd>{doc.injection_flags}</dd>
              <dt>Index</dt><dd>{doc.embedding_model ?? '—'} · {fmtDate(doc.indexed_at)}</dd>
              {doc.error_code && <><dt>Error</dt><dd className="burgundy-text">{humanize(doc.error_code)}</dd></>}
              <dt>Processing attempts</dt><dd>{doc.processing_attempts}</dd>
            </dl>
            <section className="card"><h4>Versions</h4>
              <ul className="small">{d.data.versions.map((v) => <li key={v.id}>{v.id === id ? <strong>v{v.version}</strong> : <button className="link" onClick={() => onOpen(v.id)}>v{v.version}</button>} · {v.status} · {fmtDate(v.created_at)}</li>)}</ul>
            </section>
            <section className="card"><h4>Upload and processing history</h4>
              <ul className="small">{d.data.history.map((h) => <li key={h.id}>{fmtDate(h.occurred_at)} · {h.operation} · {h.outcome} · <span className="mono">{h.reason}</span>{h.actor_role ? ` · ${h.actor_role}` : ' · worker'}</li>)}</ul>
            </section>
            <section className="card"><h4>Indexed passages</h4>
              {!d.data.chunks.length ? <p className="small muted">No passages (not indexed).</p> : (
                <ol className="small">{d.data.chunks.map((c) => <li key={c.ordinal}><span className="muted">{c.page ? `page ${c.page} · ` : ''}{c.section ?? 'no section'}{c.flagged ? ' · neutralised instructions' : ''}</span><div>{c.text.slice(0, 300)}{c.text.length > 300 ? '…' : ''}</div></li>)}</ol>
              )}
            </section>
          </div>
        )}
      </LoadState>
    </Drawer>
  )
}
