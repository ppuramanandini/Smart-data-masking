import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Info, KeyRound, Loader2, Search, ShieldQuestion, X } from 'lucide-react'
import { Page, PageHeader, Badge } from '../../components/ui'
import { Drawer, ErrorBox, LoadState, Pager, fmtDate, humanize } from '../../components/admin'
import { Masked, Restricted } from '../../components/support'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { supportApi, type BlindResult, type RecordDetail } from '../../services/support'
import { AccessRequestForm } from './AccessForm'

const LIMIT = 25

export default function CustomerRecords() {
  const [params, setParams] = useSearchParams()
  const nav = useNavigate()
  const sources = useApi((s) => supportApi.sources(s), 'sources')
  const [sourceId, setSourceId] = useState('')
  const [table, setTable] = useState(params.get('table') ?? '')
  const [field, setField] = useState('')
  const [value, setValue] = useState('')
  const [query, setQuery] = useState<{ field: string; value: string } | null>(null)
  const [sort, setSort] = useState('')
  const [order, setOrder] = useState<'asc' | 'desc'>('asc')
  const [offset, setOffset] = useState(0)
  const openRecord = Number(params.get('record')) || null

  const source = sources.data?.find((s) => s.id === sourceId) ?? sources.data?.[0]
  const tableDef = source?.tables.find((t) => t.name === table)
  useEffect(() => {
    if (source && !sourceId) setSourceId(source.id)
    if (source && !tableDef && source.tables.length) setTable(source.tables.find((t) => t.name === 'customers')?.name ?? source.tables[0].name)
  }, [source, sourceId, tableDef])

  const searchable = useMemo(() => tableDef?.columns.filter((c) => c.searchable) ?? [], [tableDef])
  const key = JSON.stringify({ s: source?.id, table, query, sort, order, offset })
  const results = useApi(
    (s) => (source && tableDef
      ? supportApi.records({ source: source.id, table, field: query?.field, value: query?.value, sort: sort || undefined, order, limit: LIMIT, offset }, s)
      : Promise.resolve(null)),
    key,
  )

  const setRecord = (id: number | null) => {
    const next = new URLSearchParams(params)
    if (id) { next.set('record', String(id)); next.set('table', table) } else { next.delete('record'); next.delete('action') }
    setParams(next, { replace: !id })
  }

  return (
    <Page>
      <PageHeader eyebrow="Customer Support · Records" title="Customer Records" sub="Choose the source before searching records." />

      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} empty={!!sources.data && !sources.data.length} label="data sources">
        {source && (
          <section className="card">
            <div className="unavailable"><Info size={14} /><div><strong>{source.label}</strong><div className="muted small">{source.description}</div></div></div>
            <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setOffset(0); setQuery(field && value.trim() ? { field, value: value.trim() } : null) }}>
              <label className="field-inline"><span>Database</span>
                <select value={source.id} onChange={(e) => setSourceId(e.target.value)} aria-label="Database">
                  {sources.data?.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                </select>
              </label>
              <label className="field-inline"><span>Table</span>
                <select value={table} onChange={(e) => { setTable(e.target.value); setField(''); setValue(''); setQuery(null); setSort(''); setOffset(0) }} aria-label="Table">
                  {source.tables.map((t) => <option key={t.name} value={t.name}>{t.label}</option>)}
                </select>
              </label>
              <label className="field-inline"><span>Search field</span>
                <select value={field} onChange={(e) => setField(e.target.value)} aria-label="Search field">
                  <option value="">— none —</option>
                  {searchable.map((c) => <option key={c.field} value={c.field}>{c.field}</option>)}
                </select>
              </label>
              <input className="input grow" value={value} onChange={(e) => setValue(e.target.value)} maxLength={255} disabled={!field}
                placeholder={field ? `Exact ${field}` : 'Choose a search field'} aria-label="Search value" />
              <button className="btn btn-primary btn-sm" type="submit" disabled={!field || !value.trim()}><Search size={13} /> Search</button>
              <button className="btn btn-ghost btn-sm" type="button" onClick={() => { setField(''); setValue(''); setQuery(null); setSort(''); setOffset(0) }}><X size={13} /> Clear</button>
            </form>
            <p className="muted small">
              Only fields your policy shows unmasked can be searched or sorted (a match would reveal a masked value).
              {tableDef && searchable.length === 0 && ' No field of this table is searchable for your role.'}
            </p>

            <LoadState loading={results.loading && !results.data} error={results.error} onRetry={results.reload}
              empty={!!results.data && results.data.items.length === 0} label="records">
              {results.data && (
                <>
                  <div className="table-wrap">
                    <table className="table compact" aria-label={`${table} results`}>
                      <thead>
                        <tr>
                          {results.data.columns.map((c) => {
                            const col = tableDef?.columns.find((x) => x.field === c)
                            return (
                              <th key={c}>
                                {col?.searchable ? (
                                  <button className="th-sort" onClick={() => { setSort(c); setOrder(sort === c && order === 'asc' ? 'desc' : 'asc'); setOffset(0) }} aria-label={`Sort by ${c}`}>
                                    {c}{sort === c ? (order === 'asc' ? ' ▲' : ' ▼') : ''}
                                  </button>
                                ) : <>{c}{results.data!.strategies[c] && results.data!.strategies[c] !== 'none' ? <small className="mask-tag">{results.data!.strategies[c]}</small> : null}</>}
                              </th>
                            )
                          })}
                          <th><span className="sr-only">Open</span></th>
                        </tr>
                      </thead>
                      <tbody>
                        {results.data.items.map((r, i) => (
                          <tr key={String(r.id ?? i)}>
                            {results.data!.columns.map((c) => <td key={c} className="small"><Masked value={r[c]} strategy={results.data!.strategies[c]} /></td>)}
                            <td>{typeof r.id === 'number'
                              ? <button className="btn btn-ghost btn-sm" onClick={() => setRecord(r.id as number)} aria-label={`Open record ${r.id}`}>Open</button>
                              : <span className="muted small" title="The policy does not return this table's id to you">no id</span>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <Pager offset={offset} limit={LIMIT} hasMore={results.data.has_more} count={results.data.items.length} onChange={setOffset} />
                </>
              )}
            </LoadState>
          </section>
        )}
      </LoadState>

      {openRecord && source && table && (
        <RecordDrawer source={source.id} table={table} id={openRecord} startBlind={params.get('action') === 'blind'}
          onClose={() => setRecord(null)} onRequested={(rid) => nav(`/support/masking?tab=requests&request=${rid}`)} />
      )}
    </Page>
  )
}

function RecordDrawer({ source, table, id, startBlind, onClose, onRequested }: {
  source: string; table: string; id: number; startBlind: boolean; onClose: () => void; onRequested: (requestId: number) => void
}) {
  const { data, error, loading, reload } = useApi((s) => supportApi.record(source, table, id, s), `${source}/${table}/${id}`)
  const [panel, setPanel] = useState<'none' | 'blind' | 'access'>(startBlind ? 'blind' : 'none')
  return (
    <Drawer title={`${humanize(table)} #${id}`} onClose={onClose}>
      <LoadState loading={loading && !data} error={error} onRetry={reload} label="record">
        {data && (
          <>
            <RecordFields data={data} />
            {data.grants.length > 0 && (
              <div className="card grant">
                <h3><KeyRound size={14} /> Temporary access (approved by two approvers)</h3>
                {data.grants.map((g) => <div key={g.id} className="small">Grant #{g.id}: {g.fields.join(', ')} · expires {fmtDate(g.expires_at)}</div>)}
                <dl className="kv">{Object.entries(data.granted).map(([k, v]) => <div key={k} className="kv-row"><dt className="mono">{k}</dt><dd>{String(v ?? '—')}</dd></div>)}</dl>
                <p className="muted small">Shown only to you, only for this record, until the grant expires. The server checks it on every request.</p>
              </div>
            )}
            {data.related.cases && <RelatedList title="Related support cases" rel={data.related.cases} cols={['ticket_ref', 'subject', 'status', 'description']} />}
            {data.related.notes && <RelatedList title="Interaction notes" rel={data.related.notes} cols={['note_text']} />}
            <div className="card">
              <div className="row gap-sm wrap">
                <button className="btn btn-ghost btn-sm" onClick={() => setPanel(panel === 'blind' ? 'none' : 'blind')} disabled={!data.assigned_to_me || data.customer_id == null}><ShieldQuestion size={13} /> Run Blind Check</button>
                <button className="btn btn-ghost btn-sm" onClick={() => setPanel(panel === 'access' ? 'none' : 'access')} disabled={!data.assigned_to_me}><KeyRound size={13} /> Request Temporary Access</button>
              </div>
              {!data.assigned_to_me && <p className="muted small">Blind checks and temporary access are available for customers assigned to you.</p>}
              {panel === 'blind' && data.customer_id != null && data.assigned_to_me && <BlindCheckPanel customerId={data.customer_id} />}
              {panel === 'access' && data.assigned_to_me && (
                <AccessRequestForm table={table} recordId={id} onCancel={() => setPanel('none')} onCreated={(r) => onRequested(r.id)} />
              )}
            </div>
          </>
        )}
      </LoadState>
    </Drawer>
  )
}

function RecordFields({ data }: { data: RecordDetail }) {
  const [why, setWhy] = useState<string | null>(null)
  return (
    <div className="card">
      <h3>Fields</h3>
      <div className="table-wrap">
        <table className="table compact">
          <thead><tr><th>Field</th><th>Value</th><th>Masking</th><th><span className="sr-only">Why</span></th></tr></thead>
          <tbody>
            {data.fields.map((f) => (
              <tr key={f.field}>
                <td className="mono small">{f.field}{f.sensitivity && <Badge tone="copper">{f.sensitivity}</Badge>}</td>
                <td className="small">{f.allowed ? <Masked value={data.item[f.field]} strategy={data.strategies[f.field]} /> : <Restricted reason={f.reason} />}</td>
                <td className="small">{f.allowed ? (f.strategy === 'none' ? 'shown in full' : f.strategy) : 'denied'}</td>
                <td>
                  <button className="btn btn-ghost btn-sm" aria-expanded={why === f.field} onClick={() => setWhy(why === f.field ? null : f.field)} aria-label={`Why is ${f.field} ${f.allowed && f.strategy === 'none' ? 'shown' : 'masked'}?`}>Why?</button>
                  {why === f.field && (
                    <div className="why small" role="note">
                      <div>{f.explanation}</div>
                      <div className="muted">{f.classification} {f.rule_id ? `Policy rule #${f.rule_id}.` : 'No rule applies.'} Reason code: <span className="mono">{f.reason}</span>.</div>
                      {data.granted[f.field] !== undefined && <div className="ok">An approved temporary grant currently shows this value to you (see below).</div>}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Values are masked on the server before they reach your browser. There is no raw-data toggle.</p>
    </div>
  )
}

function RelatedList({ title, rel, cols }: { title: string; rel: { items: Record<string, unknown>[]; strategies?: Record<string, string>; restricted_reason: string | null }; cols: string[] }) {
  return (
    <div className="card">
      <h3>{title}</h3>
      {rel.restricted_reason ? <Restricted reason={rel.restricted_reason} /> : rel.items.length === 0 ? <div className="state">None.</div> : (
        <ul className="timeline">
          {rel.items.map((r, i) => (
            <li key={String(r.id ?? i)}>{cols.filter((c) => c in r).map((c) => <div key={c} className="small"><Masked value={r[c]} strategy={rel.strategies?.[c]} /></div>)}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

function BlindCheckPanel({ customerId }: { customerId: number }) {
  const rules = useApi((s) => supportApi.blindRules(s), 'blind-rules')
  const [ruleId, setRuleId] = useState('')
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<BlindResult | null>(null)
  const [fail, setFail] = useState<ApiError | null>(null)
  const rule = rules.data?.find((r) => r.id === ruleId)
  const valid = rule && (rule.input === null || (rule.input === 'digits4' ? /^\d{4}$/.test(value) : /^[^@\s]+@[^@\s]+$/.test(value.trim())))

  return (
    <LoadState loading={rules.loading} error={rules.error} onRetry={rules.reload} empty={!!rules.data && !rules.data.length} label="verification rules">
      <form className="form blind" aria-label="Blind check" onSubmit={async (e) => {
        e.preventDefault()
        if (!rule || !valid || busy) return
        setBusy(true); setFail(null); setResult(null)
        try {
          setResult(await supportApi.blindCheck({ rule_id: rule.id, customer_id: customerId, value: rule.input ? value.trim() : null }))
          setValue('')
        } catch (err) {
          setFail(err instanceof ApiError ? err : new ApiError(0, 'client_error', 'The check could not be run.'))
        } finally {
          setBusy(false)
        }
      }}>
        <label><span>Verification rule</span>
          <select value={ruleId} onChange={(e) => { setRuleId(e.target.value); setValue(''); setResult(null) }} aria-label="Verification rule">
            <option value="">Choose a rule…</option>
            {rules.data?.map((r) => <option key={r.id} value={r.id}>{r.name} (v{r.version})</option>)}
          </select>
        </label>
        {rule && <p className="muted small">{rule.description}</p>}
        {rule?.input && (
          <label><span>{rule.input_label}</span>
            <input className="input" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="off" aria-label={rule.input_label ?? 'Value'}
              inputMode={rule.input === 'digits4' ? 'numeric' : 'email'} maxLength={rule.input === 'digits4' ? 4 : 254} />
          </label>
        )}
        <button className="btn btn-primary btn-sm" type="submit" disabled={!valid || busy}>{busy ? <Loader2 size={13} className="spin" /> : <ShieldQuestion size={13} />} Run check</button>
        {fail && <ErrorBox error={fail} />}
        {result && (
          <div className={`blind-result ${result.result === true ? 'true' : result.result === false ? 'false' : 'na'}`} role="status" aria-label="Blind check result">
            <div className="blind-value">{result.result === null ? 'NOT EVALUABLE' : result.result ? 'TRUE' : 'FALSE'}</div>
            <dl className="kv small">
              <dt>Rule</dt><dd>{result.rule_name} · version {result.rule_version}</dd>
              <dt>Status</dt><dd>{result.status.replace('_', ' ')}</dd>
              <dt>Executed</dt><dd>{fmtDate(result.executed_at)}</dd>
              <dt>Reason</dt><dd className="mono">{result.reason_code}</dd>
              <dt>Activity ref</dt><dd className="mono">#{result.audit_event_id}</dd>
            </dl>
            <p className="muted small">Evaluated on the server; the stored value was not sent to your browser.</p>
          </div>
        )}
      </form>
    </LoadState>
  )
}
