import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { BarChart3, Download, Eraser, FileSpreadsheet, History, Info, Loader2, Play, Save, ShieldCheck, Sparkles, Trash2, Wand2 } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge, Page, PageHeader } from '../../components/ui'
import { Confirm, Drawer, ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { Masked, Restricted } from '../../components/support'
import SqlEditor, { lineCol } from '../../components/SqlEditor'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { analystApi, saveDownload, type Chart, type NlResult, type Problem, type RunResult, type SavedQuery } from '../../services/analyst'
import { AccessRequestForm } from '../support/AccessForm'

const PAGE = 25
const CHART_COLORS = ['#183D32', '#B47752', '#5F9A84', '#A8B7A0', '#923F46', '#8DBBA8', '#214e40', '#e3a97f']
type Mode = 'nl' | 'sql'

function asError(e: unknown, fallback: string) {
  return e instanceof ApiError ? e : new ApiError(0, 'client_error', fallback)
}

export default function AnalystRecords() {
  const [params, setParams] = useSearchParams()
  const sources = useApi((s) => analystApi.sources(s), 'analyst-sources')
  const [table, setTable] = useState(params.get('table') ?? '')
  const [mode, setMode] = useState<Mode>('sql')
  const [sql, setSql] = useState('')
  const [nlText, setNlText] = useState('')
  const [nl, setNl] = useState<NlResult | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [problems, setProblems] = useState<Problem[]>([])
  const [failure, setFailure] = useState<ApiError | null>(null)
  const [result, setResult] = useState<RunResult | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [saveOpen, setSaveOpen] = useState(false)
  const [side, setSide] = useState<'saved' | 'history'>('saved')
  const [sideTick, setSideTick] = useState(0)

  const source = sources.data?.[0]
  const tables = source?.tables ?? []
  const current = tables.find((t) => t.name === table) ?? tables[0]
  useEffect(() => { if (!table && current) setTable(current.name) }, [table, current])

  // Reopen from a notification, the overview or history: load the stored SQL (it is re-validated when run).
  const reopenRun = Number(params.get('run')) || null
  const reopenSaved = Number(params.get('saved')) || null
  useEffect(() => {
    if (!reopenRun) return
    analystApi.historyItem(reopenRun).then((h) => { setSql(h.sql_text); setMode('sql'); setNotice(`Query #${h.id} reopened (${h.status}). Run it again to see current results.`) },
      (e) => setFailure(asError(e, 'Could not reopen the query.')))
  }, [reopenRun])
  useEffect(() => {
    if (!reopenSaved) return
    analystApi.saved().then((list) => {
      const s = list.find((q) => q.id === reopenSaved)
      if (s) { setSql(s.sql_text); setMode('sql'); setNotice(`Saved query “${s.name}” opened.${s.valid ? '' : ` It cannot run under the current policy (${s.invalid_reason}).`}`) }
    }, (e) => setFailure(asError(e, 'Could not open the saved query.')))
  }, [reopenSaved])

  const act = async (key: string, fn: () => Promise<void>) => {
    if (busy) return
    setBusy(key)
    setFailure(null)
    try { await fn() } catch (e) { setFailure(asError(e, 'The request could not be completed.')) } finally { setBusy(null) }
  }
  const run = (text = sql, how: 'sql' | 'natural_language' = 'sql') => act('run', async () => {
    if (!text.trim()) return
    const r = await analystApi.run(text, how)
    setResult(r)
    setProblems(r.errors)
    if (r.sql && r.status === 'succeeded') setSql(r.sql)
    setNotice(null)
    setSideTick((t) => t + 1)
  })
  const validate = () => act('validate', async () => {
    const v = await analystApi.validate(sql)
    setProblems(v.errors)
    setNotice(v.ok ? `Valid. Columns: ${v.columns.map((c) => c.name + (c.masked ? ' (masked)' : '')).join(', ')}.${v.warnings.length ? ' ' + v.warnings.join(' ') : ''}` : null)
  })
  const format = () => act('format', async () => {
    const f = await analystApi.format(sql)
    setProblems(f.errors)
    if (f.ok && f.sql) setSql(f.sql)
  })
  const generate = () => act('nl', async () => {
    if (!current || !nlText.trim()) return
    const r = await analystApi.nl(current.name, nlText.trim())
    setNl(r)
    setProblems(r.validation?.errors ?? [])
  })

  const firstError = problems.find((p) => p.pos != null)
  return (
    <Page>
      <PageHeader eyebrow="Data Analyst · Analysis" title="Customer Records"
        sub="Query permitted datasets in natural language or SQL. The server validates every query against your current policy, masks every value, and hides groups smaller than the protection threshold." />

      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} empty={!!sources.data && !tables.length} label="permitted tables">
        <div className="analyst-grid">
          <aside className="card schema" aria-label="Schema explorer">
            <label className="field-inline"><span>Database</span>
              <select value={source?.id ?? ''} disabled aria-label="Database"><option value={source?.id}>{source?.label}</option></select>
            </label>
            <label className="field-inline"><span>Table</span>
              <select value={current?.name ?? ''} onChange={(e) => setTable(e.target.value)} aria-label="Table">
                {tables.map((t) => <option key={t.name} value={t.name}>{t.label} ({t.name})</option>)}
              </select>
            </label>
            {source?.synthetic && <p className="muted small"><Info size={12} /> {source.description}</p>}
            <div className="small muted">Available fields</div>
            <ul className="schema-fields" aria-label="Available fields">
              {current?.columns.map((c) => (
                <li key={c.field}>
                  <button type="button" className="schema-field" disabled={!c.allowed} title={c.allowed ? 'Insert into the SQL editor' : 'Not permitted for your role'}
                    onClick={() => { setMode('sql'); setSql((s) => (s ? `${s.replace(/\s+$/, '')} ${c.field}` : `SELECT ${c.field} FROM ${current.name}`)) }}>
                    <span className="mono">{c.field}</span>
                    {!c.allowed ? <Badge tone="burgundy">denied</Badge> : c.searchable ? <Badge tone="green">full</Badge> : <Badge tone="copper">{c.strategy}</Badge>}
                  </button>
                </li>
              ))}
            </ul>
            <p className="note small">Full fields can be filtered, grouped, sorted and aggregated; masked fields can only be selected (shown masked); denied fields cannot be used.</p>
          </aside>

          <section className="card workbench">
            <div className="tabs" role="tablist" aria-label="Query method">
              <button role="tab" aria-selected={mode === 'nl'} className={`tab${mode === 'nl' ? ' on' : ''}`} onClick={() => setMode('nl')}>Natural Language</button>
              <button role="tab" aria-selected={mode === 'sql'} className={`tab${mode === 'sql' ? ' on' : ''}`} onClick={() => setMode('sql')}>SQL Query</button>
            </div>

            {mode === 'nl' ? (
              <div className="stack-sm">
                <label className="block"><span>Describe the analysis ({current?.label ?? 'table'})</span>
                  <textarea className="input" rows={3} maxLength={1000} value={nlText} onChange={(e) => setNlText(e.target.value)} aria-label="Natural language request"
                    placeholder="e.g. count transactions by status in the last 30 days" />
                </label>
                <div className="row gap-sm">
                  <button className="btn btn-primary btn-sm" onClick={generate} disabled={!nlText.trim() || !!busy}>{busy === 'nl' ? <Loader2 size={13} className="spin" /> : <Wand2 size={13} />} Generate SQL</button>
                  <small className="muted">The SQL is shown for review; nothing runs until you choose Run.</small>
                </div>
                {nl && (
                  <div className="nl-result" aria-label="Generated SQL">
                    <div className="small"><Badge tone={nl.engine === 'deterministic_fallback' ? 'neutral' : 'green'}>{nl.engine === 'deterministic_fallback' ? 'deterministic fallback (no AI model)' : nl.engine ?? 'no engine'}</Badge> {nl.explanation}</div>
                    {nl.sql && <pre className="draft-text mono">{nl.sql}</pre>}
                    {nl.validation && !nl.validation.ok && <div className="error small" role="alert">Not permitted: {nl.validation.errors[0]?.message}</div>}
                    {nl.sql && (
                      <div className="row gap-sm">
                        <button className="btn btn-ghost btn-sm" onClick={() => { setSql(nl.sql!); setMode('sql') }}>Open in SQL editor</button>
                        <button className="btn btn-primary btn-sm" disabled={!nl.validation?.ok || !!busy} onClick={() => run(nl.sql!, 'natural_language')}><Play size={13} /> Run</button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <div className="stack-sm">
                <SqlEditor value={sql} onChange={setSql} onRun={() => run()} errorPos={firstError?.pos ?? null} />
                <div className="row gap-sm wrap">
                  <button className="btn btn-primary btn-sm" onClick={() => run()} disabled={!sql.trim() || !!busy}>{busy === 'run' ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Run Query</button>
                  <button className="btn btn-ghost btn-sm" onClick={validate} disabled={!sql.trim() || !!busy}><ShieldCheck size={13} /> Validate</button>
                  <button className="btn btn-ghost btn-sm" onClick={format} disabled={!sql.trim() || !!busy}><Wand2 size={13} /> Format SQL</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => { setSql(''); setProblems([]); setNotice(null) }}><Eraser size={13} /> Clear Query</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => setSaveOpen(true)} disabled={!sql.trim()}><Save size={13} /> Save</button>
                  <small className="muted">Ctrl+Enter runs. Read-only SELECT only.</small>
                </div>
              </div>
            )}

            {problems.length > 0 && (
              <div className="error" role="alert" aria-label="Validation feedback">
                {problems.map((p, i) => (
                  <div key={i}><strong>{humanize(p.code)}</strong>: {p.message}{p.pos != null && mode === 'sql' ? <span className="muted small"> (line {lineCol(sql, p.pos).line}, column {lineCol(sql, p.pos).col})</span> : null}</div>
                ))}
              </div>
            )}
            {notice && <div className="notice ok" role="status">{notice}</div>}
            {failure && <ErrorBox error={failure} />}
            {result && <ResultArea result={result} onReload={() => setSideTick((t) => t + 1)} />}
          </section>
        </div>

        <section className="card">
          <div className="tabs" role="tablist" aria-label="Saved queries and history">
            <button role="tab" aria-selected={side === 'saved'} className={`tab${side === 'saved' ? ' on' : ''}`} onClick={() => setSide('saved')}><Save size={13} /> Saved queries</button>
            <button role="tab" aria-selected={side === 'history'} className={`tab${side === 'history' ? ' on' : ''}`} onClick={() => setSide('history')}><History size={13} /> Query history</button>
          </div>
          {side === 'saved'
            ? <SavedList tick={sideTick} onOpen={(q) => { setSql(q.sql_text); setMode('sql'); setNotice(`Saved query “${q.name}” opened.`) }}
                onRun={(q) => act('run', async () => { const r = await analystApi.runSaved(q.id); setResult(r); setProblems(r.errors); setSql(q.sql_text); setSideTick((t) => t + 1) })} />
            : <HistoryList tick={sideTick} onOpen={(h) => { setSql(h.sql_text); setMode('sql'); setNotice(`Query #${h.id} reopened.`) }}
                onRerun={(id) => act('run', async () => { const r = await analystApi.rerun(id); setResult(r); setProblems(r.errors); setSideTick((t) => t + 1) })} />}
        </section>
      </LoadState>
      {saveOpen && <SaveDialog sql={sql} onClose={() => setSaveOpen(false)} onSaved={(q) => { setSaveOpen(false); setNotice(`Saved as “${q.name}”.`); setSideTick((t) => t + 1); setSide('saved') }} />}
      {params.get('record') && params.get('table') && (
        <RecordDrawer table={params.get('table')!} id={Number(params.get('record'))} onClose={() => { const n = new URLSearchParams(params); n.delete('record'); setParams(n, { replace: true }) }} />
      )}
    </Page>
  )
}

function ResultArea({ result, onReload }: { result: RunResult; onReload: () => void }) {
  const [, setParams] = useSearchParams()
  const [page, setPage] = useState(0)
  const [sortBy, setSortBy] = useState<string | null>(null)
  const [desc, setDesc] = useState(false)
  const [filter, setFilter] = useState('')
  const [chartOpen, setChartOpen] = useState(false)
  const [exportBusy, setExportBusy] = useState<string | null>(null)
  const [exportError, setExportError] = useState<ApiError | null>(null)
  useEffect(() => { setPage(0); setSortBy(null); setFilter('') }, [result.run_id])

  // Sorting and filtering happen on the MASKED values the server returned (they cannot reveal hidden values).
  const rows = useMemo(() => {
    const f = filter.trim().toLowerCase()
    let r = f ? result.rows.filter((row) => Object.values(row).some((v) => String(v ?? '').toLowerCase().includes(f))) : result.rows
    if (sortBy) {
      r = [...r].sort((a, b) => {
        const x = a[sortBy], y = b[sortBy]
        const n = typeof x === 'number' && typeof y === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''), undefined, { numeric: true })
        return desc ? -n : n
      })
    }
    return r
  }, [result.rows, filter, sortBy, desc])
  const view = rows.slice(page * PAGE, page * PAGE + PAGE)
  const single = result.tables.length === 1 && result.columns.some((c) => c.name === 'id' && c.source?.endsWith('.id'))

  const download = async (format: 'csv' | 'xlsx') => {
    if (!result.run_id || exportBusy) return
    setExportBusy(format)
    setExportError(null)
    try {
      saveDownload(await analystApi.exportRun(result.run_id, format))
      onReload()
    } catch (e) {
      setExportError(asError(e, 'The export failed.'))
    } finally {
      setExportBusy(null)
    }
  }

  return (
    <div className="result-area" aria-label="Query result">
      <div className="row gap-sm wrap result-meta" role="status">
        <Badge tone={result.status === 'succeeded' ? 'green' : result.status === 'denied' ? 'copper' : 'burgundy'}>{result.status}</Badge>
        {result.run_id && <span className="small mono">#{result.run_id}</span>}
        <span className="small">{result.row_count} row(s)</span>
        <span className="small">{result.duration_ms} ms</span>
        {result.suppressed_groups > 0 && <span className="small copper">{result.suppressed_groups} small group(s) hidden</span>}
      </div>
      {result.warnings.map((w) => <div key={w} className="unavailable small"><Info size={13} /> {w}</div>)}
      {result.status === 'succeeded' && (
        <>
          <div className="toolbar">
            <input className="input grow" value={filter} onChange={(e) => { setFilter(e.target.value); setPage(0) }} placeholder="Filter the returned (masked) values" aria-label="Filter results" />
            <button className="btn btn-ghost btn-sm" onClick={() => setChartOpen((o) => !o)} disabled={!result.rows.length}><BarChart3 size={13} /> Visualize</button>
            <button className="btn btn-ghost btn-sm" onClick={() => download('csv')} disabled={!!exportBusy || !result.rows.length}>{exportBusy === 'csv' ? <Loader2 size={13} className="spin" /> : <Download size={13} />} CSV</button>
            <button className="btn btn-ghost btn-sm" onClick={() => download('xlsx')} disabled={!!exportBusy || !result.rows.length}>{exportBusy === 'xlsx' ? <Loader2 size={13} className="spin" /> : <FileSpreadsheet size={13} />} Excel</button>
          </div>
          {exportError && <ErrorBox error={exportError} title="Export not completed" />}
          {chartOpen && result.run_id && <VisualizePanel result={result} />}
          {result.rows.length === 0 ? <div className="state">The query returned no rows{result.suppressed_groups ? ' (small groups were hidden)' : ''}.</div> : (
            <>
              <div className="table-wrap">
                <table className="table compact" aria-label="Result rows">
                  <thead>
                    <tr>
                      {result.columns.map((c) => (
                        <th key={c.name} title={c.masked ? `Masked on the server (${c.strategy})` : c.kind === 'aggregate' ? `${c.func} over unmasked values` : undefined}>
                          <button className="th-sort" onClick={() => { setDesc(sortBy === c.name ? !desc : false); setSortBy(c.name) }} aria-label={`Sort by ${c.name}`}>
                            {c.name}{sortBy === c.name ? (desc ? ' ▼' : ' ▲') : ''}
                          </button>
                          {c.masked && <small className="mask-tag">{c.strategy}</small>}
                        </th>
                      ))}
                      {single && <th><span className="sr-only">Open</span></th>}
                    </tr>
                  </thead>
                  <tbody>
                    {view.map((r, i) => (
                      <tr key={i}>
                        {result.columns.map((c) => <td key={c.name} className="small"><Masked value={r[c.name]} strategy={c.masked ? c.strategy : null} /></td>)}
                        {single && <td><button className="btn btn-ghost btn-sm" onClick={() => setParams({ table: result.tables[0], record: String(r.id) })} aria-label={`Open record ${r.id}`}>Open</button></td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={page * PAGE} limit={PAGE} count={view.length} hasMore={(page + 1) * PAGE < rows.length} onChange={(o) => setPage(Math.floor(o / PAGE))} />
            </>
          )}
        </>
      )}
    </div>
  )
}

function VisualizePanel({ result }: { result: RunResult }) {
  const dims = result.columns.filter((c) => c.role === 'dimension')
  const measures = result.columns.filter((c) => c.role === 'measure')
  const [type, setType] = useState<Chart['chart_type']>('bar')
  const [dim, setDim] = useState(dims[0]?.name ?? '')
  const [measure, setMeasure] = useState(measures[0]?.name ?? '__count__')
  const [title, setTitle] = useState('')
  const [chart, setChart] = useState<Chart | null>(null)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  if (!dims.length) return <div className="unavailable small"><Info size={13} /> No column of this result can be charted: a chart needs an unmasked category or date column.</div>
  return (
    <div className="card chart-panel" aria-label="Visualize results">
      <div className="toolbar">
        <label className="field-inline"><span>Chart</span><select value={type} onChange={(e) => setType(e.target.value as Chart['chart_type'])} aria-label="Chart type"><option value="bar">Bar</option><option value="line">Line</option><option value="pie">Pie</option></select></label>
        <label className="field-inline"><span>Dimension</span><select value={dim} onChange={(e) => setDim(e.target.value)} aria-label="Dimension">{dims.map((d) => <option key={d.name}>{d.name}</option>)}</select></label>
        <label className="field-inline"><span>Measure</span><select value={measure} onChange={(e) => setMeasure(e.target.value)} aria-label="Measure">
          {measures.map((m) => <option key={m.name}>{m.name}</option>)}<option value="__count__">row count</option></select></label>
        <input className="input grow" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} placeholder="Chart title (optional)" aria-label="Chart title" />
        <button className="btn btn-primary btn-sm" disabled={busy || !dim} onClick={async () => {
          setBusy(true); setFail(null)
          try { setChart(await analystApi.visualize(result.run_id!, { chart_type: type, dimension: dim, measure, title: title || undefined })) } catch (e) { setFail(asError(e, 'The chart could not be built.')) } finally { setBusy(false) }
        }}>{busy ? <Loader2 size={13} className="spin" /> : <BarChart3 size={13} />} Build chart</button>
      </div>
      {fail && <ErrorBox error={fail} />}
      {chart && (
        <figure className="chart-figure" aria-label={chart.title}>
          <figcaption><strong>{chart.title}</strong> <small className="muted">· computed on the server from query #{chart.run_id} under your current policy</small></figcaption>
          {chart.points.length === 0 ? <div className="state">Nothing to chart (all categories were below the protection threshold).</div> : (
            <div style={{ height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                {chart.chart_type === 'pie' ? (
                  <PieChart><Pie data={chart.points} dataKey="value" nameKey="label" outerRadius={100} label>{chart.points.map((p, i) => <Cell key={p.label} fill={CHART_COLORS[i % CHART_COLORS.length]} />)}</Pie><Tooltip /></PieChart>
                ) : chart.chart_type === 'line' ? (
                  <LineChart data={chart.points}><CartesianGrid strokeDasharray="2 5" stroke="#E8E1D5" /><XAxis dataKey="label" /><YAxis /><Tooltip /><Line dataKey="value" stroke="#183D32" strokeWidth={2} /></LineChart>
                ) : (
                  <BarChart data={chart.points}><CartesianGrid strokeDasharray="2 5" stroke="#E8E1D5" vertical={false} /><XAxis dataKey="label" /><YAxis /><Tooltip /><Bar dataKey="value" fill="#183D32" radius={[3, 3, 0, 0]} /></BarChart>
                )}
              </ResponsiveContainer>
            </div>
          )}
          {chart.warnings.map((w) => <div key={w} className="muted small">{w}</div>)}
        </figure>
      )}
    </div>
  )
}

function SavedList({ tick, onOpen, onRun }: { tick: number; onOpen: (q: SavedQuery) => void; onRun: (q: SavedQuery) => void }) {
  const list = useApi((s) => analystApi.saved(s), `saved-${tick}`)
  const [del, setDel] = useState<SavedQuery | null>(null)
  const [edit, setEdit] = useState<SavedQuery | null>(null)
  const [busy, setBusy] = useState(false)
  return (
    <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.length} label="saved queries">
      <div className="table-wrap">
        <table className="table compact" aria-label="Saved queries">
          <thead><tr><th>Name</th><th>Description</th><th>Status</th><th>Last run</th><th>Actions</th></tr></thead>
          <tbody>
            {list.data?.map((q) => (
              <tr key={q.id}>
                <td>{q.name}</td>
                <td className="small muted">{q.description ?? '—'}</td>
                <td>{q.valid ? <Badge tone="green">runnable</Badge> : <Badge tone="burgundy">blocked · {q.invalid_reason}</Badge>}</td>
                <td className="small nowrap">{fmtDate(q.last_run_at)}</td>
                <td><div className="row gap-sm wrap">
                  <button className="btn btn-ghost btn-sm" onClick={() => onOpen(q)} aria-label={`Open ${q.name}`}>Open</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => onRun(q)} aria-label={`Run ${q.name}`}><Play size={12} /> Run</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => setEdit(q)} aria-label={`Edit ${q.name}`}>Edit</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => setDel(q)} aria-label={`Delete ${q.name}`}><Trash2 size={12} /></button>
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {del && (
        <Confirm title={`Delete “${del.name}”?`} confirmLabel="Delete" tone="danger" busy={busy} onCancel={() => setDel(null)}
          onConfirm={async () => { setBusy(true); try { await analystApi.deleteSaved(del.id) } finally { setBusy(false); setDel(null); list.reload() } }}>
          The saved query is removed. Its past runs stay in your history.
        </Confirm>
      )}
      {edit && <SaveDialog sql={edit.sql_text} existing={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); list.reload() }} />}
    </LoadState>
  )
}

function HistoryList({ tick, onOpen, onRerun }: { tick: number; onOpen: (h: { id: number; sql_text: string }) => void; onRerun: (id: number) => void }) {
  const [offset, setOffset] = useState(0)
  const list = useApi((s) => analystApi.history({ limit: 10, offset }, s), `hist-${offset}-${tick}`)
  return (
    <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="query history">
      <div className="row between"><span className="muted small">Your executed and rejected queries (stored SQL only, never results).</span><RefreshButton onClick={list.reload} loading={list.loading} /></div>
      <div className="table-wrap">
        <table className="table compact" aria-label="Query history">
          <thead><tr><th>#</th><th>When</th><th>Tables</th><th>Mode</th><th>Status</th><th>Rows</th><th>Actions</th></tr></thead>
          <tbody>
            {list.data?.items.map((h) => (
              <tr key={h.id}>
                <td className="mono small">{h.id}</td>
                <td className="small nowrap">{fmtDate(h.created_at)}</td>
                <td className="small mono">{h.tables.join(', ') || '—'}</td>
                <td className="small">{humanize(h.mode)}</td>
                <td><Badge tone={h.status === 'succeeded' ? 'green' : h.status === 'denied' ? 'copper' : 'burgundy'}>{h.status}</Badge>{h.reason && h.status !== 'succeeded' && <div className="small mono muted">{h.reason}</div>}</td>
                <td className="small">{h.row_count}</td>
                <td><div className="row gap-sm">
                  <button className="btn btn-ghost btn-sm" onClick={() => onOpen(h)} aria-label={`Reopen query ${h.id}`}>Reopen</button>
                  {h.status === 'succeeded' && <button className="btn btn-ghost btn-sm" onClick={() => onRerun(h.id)} aria-label={`Rerun query ${h.id}`}><Play size={12} /> Rerun</button>}
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {list.data && <Pager offset={offset} limit={10} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />}
    </LoadState>
  )
}

function SaveDialog({ sql, existing, onClose, onSaved }: { sql: string; existing?: SavedQuery; onClose: () => void; onSaved: (q: SavedQuery) => void }) {
  const [name, setName] = useState(existing?.name ?? '')
  const [description, setDescription] = useState(existing?.description ?? '')
  const [text, setText] = useState(sql)
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  return (
    <Drawer title={existing ? `Edit “${existing.name}”` : 'Save query'} onClose={onClose}>
      <form className="form card" onSubmit={async (e) => {
        e.preventDefault()
        if (busy || !name.trim()) return
        setBusy(true); setFail(null)
        try {
          const body = { name: name.trim(), description: description.trim() || null, sql: text }
          onSaved(existing ? await analystApi.updateSaved(existing.id, body) : await analystApi.save(body))
        } catch (err) { setFail(asError(err, 'Could not save.')) } finally { setBusy(false) }
      }}>
        <label className="block"><span>Name</span><input className="input" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} aria-label="Query name" required /></label>
        <label className="block"><span>Description</span><input className="input" maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} aria-label="Query description" /></label>
        <div className="block"><span>SQL</span><SqlEditor value={text} onChange={setText} label="Saved query SQL" rows={8} /></div>
        <p className="muted small">Saving keeps only the SQL. Every run is checked against the policy at that moment.</p>
        {fail && <ErrorBox error={fail} />}
        <button className="btn btn-primary" type="submit" disabled={busy || !name.trim()}>{busy ? <Loader2 size={14} className="spin" /> : <Save size={14} />} Save</button>
      </form>
    </Drawer>
  )
}

function RecordDrawer({ table, id, onClose }: { table: string; id: number; onClose: () => void }) {
  const rec = useApi((s) => analystApi.record('nishjay_business', table, id, s), `arec-${table}-${id}`)
  const [request, setRequest] = useState(false)
  const [done, setDone] = useState<number | null>(null)
  return (
    <Drawer title={`${humanize(table)} #${id}`} onClose={onClose}>
      <LoadState loading={rec.loading && !rec.data} error={rec.error} onRetry={rec.reload} label="record">
        {rec.data && (
          <>
            <div className="card">
              <dl className="kv">
                {rec.data.fields.map((f) => (
                  <div key={f.field} className="kv-row" style={{ display: 'contents' }}>
                    <dt className="mono">{f.field}</dt>
                    <dd>{f.allowed ? <Masked value={rec.data!.item[f.field]} strategy={rec.data!.strategies[f.field]} /> : <Restricted reason={f.reason} />}<div className="muted small">{f.explanation}</div></dd>
                  </div>
                ))}
              </dl>
            </div>
            {rec.data.grants.length > 0 && (
              <div className="card grant">
                <h3>Temporary access (two approvals)</h3>
                <dl className="kv">{Object.entries(rec.data.granted).map(([k, v]) => <div key={k} className="kv-row" style={{ display: 'contents' }}><dt className="mono">{k}</dt><dd>{String(v ?? '—')}</dd></div>)}</dl>
                <p className="muted small">Visible to you only, for this record, until {fmtDate(rec.data.grants[0].expires_at)}. It never applies to query results or exports.</p>
              </div>
            )}
            {table === 'customers' && <AnalystBlindCheck customerId={id} />}
            <div className="card">
              {done ? <div className="notice ok" role="status">Request #{done} submitted. <Link className="link" to={`/analyst/masking?tab=requests&request=${done}`}>View status</Link></div>
                : request ? <AccessRequestForm table={table} recordId={id} showCase={false} client={analystApi} onCancel={() => setRequest(false)} onCreated={(r) => { setDone(r.id); setRequest(false) }} />
                  : <button className="btn btn-ghost btn-sm" onClick={() => setRequest(true)}><Sparkles size={13} /> Request Temporary Access</button>}
            </div>
          </>
        )}
      </LoadState>
    </Drawer>
  )
}

/** Blind checks for analysts: only rules without customer-stated input (the server enforces this). TRUE/FALSE only. */
function AnalystBlindCheck({ customerId }: { customerId: number }) {
  const rules = useApi((s) => analystApi.blindRules(s), 'analyst-blind-rules')
  const [result, setResult] = useState<{ name: string; value: boolean | null; ref: number } | null>(null)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  if (!rules.data?.length) return null
  return (
    <div className="card" aria-label="Blind checks">
      <h3>Blind checks</h3>
      <div className="row gap-sm wrap">
        {rules.data.map((r) => (
          <button key={r.id} className="btn btn-ghost btn-sm" disabled={busy} title={r.description} onClick={async () => {
            setBusy(true); setFail(null)
            try { const out = await analystApi.blindCheck({ rule_id: r.id, customer_id: customerId }); setResult({ name: r.name, value: out.result, ref: out.audit_event_id }) }
            catch (e) { setFail(asError(e, 'The check could not run.')) } finally { setBusy(false) }
          }}>{r.name} (v{r.version})</button>
        ))}
      </div>
      {result && <div className="blind-result" role="status" aria-label="Blind check result"><div className="blind-value">{result.value === null ? 'NOT EVALUABLE' : result.value ? 'TRUE' : 'FALSE'}</div><div className="small muted">{result.name} · activity ref #{result.ref}. The stored value was not sent to your browser.</div></div>}
      {fail && <ErrorBox error={fail} />}
    </div>
  )
}
