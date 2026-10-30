import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Info, KeyRound, Search, X } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Drawer, LoadState, Pager, humanize } from '../../components/admin'
import { Masked, Restricted } from '../../components/support'
import { useApi } from '../../services/useApi'
import { fraudApi } from '../../services/fraud'

// Task 08: structured record inspection for investigations (no SQL). Tables, fields, search and sort come from the
// server's policy for the fraud role; values are masked before they leave the server; denied fields are absent. With a
// ticket attached (?case=), searches are limited to that ticket's customer and a record outside it is refused (404).

const LIMIT = 25
const RELATED: [string, string, string[]][] = [
  ['accounts', 'Accounts', ['account_ref', 'account_type', 'status', 'balance']],
  ['transactions', 'Transactions', ['txn_ref', 'occurred_at', 'amount', 'channel', 'counterparty', 'status']],
  ['fraud_alerts', 'Fraud alerts', ['alert_ref', 'alert_type', 'severity', 'risk_score', 'status']],
  ['loans', 'Loans', ['loan_ref', 'loan_type', 'principal_amount', 'status']],
  ['support_tickets', 'Support cases', ['ticket_ref', 'subject', 'status', 'priority']],
]

export default function FraudRecords() {
  const [params, setParams] = useSearchParams()
  const nav = useNavigate()
  const caseId = Number(params.get('case')) || null
  const sources = useApi((s) => fraudApi.sources(s), 'fraud-sources')
  const ticket = useApi((s) => (caseId ? fraudApi.case(caseId, s) : Promise.resolve(null)), `fraud-rec-case-${caseId}`)
  const source = sources.data?.[0]
  const [table, setTable] = useState(params.get('table') ?? 'transactions')
  const tableDef = source?.tables.find((t) => t.name === table)
  useEffect(() => { if (source && !tableDef && source.tables.length) setTable(source.tables[0].name) }, [source, tableDef])
  const [field, setField] = useState('')
  const [value, setValue] = useState('')
  const [query, setQuery] = useState<{ field: string; value: string } | null>(null)
  const [sort, setSort] = useState('')
  const [order, setOrder] = useState<'asc' | 'desc'>('desc')
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<{ table: string; id: number } | null>(null)
  const searchable = useMemo(() => tableDef?.columns.filter((c) => c.searchable) ?? [], [tableDef])
  const key = JSON.stringify({ table, query, sort, order, offset, caseId })
  const results = useApi((s) => (source && tableDef
    ? fraudApi.records({ source: source.id, table, field: caseId ? undefined : query?.field, value: caseId ? undefined : query?.value, sort: sort || undefined, order, limit: LIMIT, offset, case_id: caseId ?? undefined }, s)
    : Promise.resolve(null)), key)

  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · Evidence" title="Customer Records"
        sub="Inspect authorised records through your policy: choose the database, table and field. Masking is applied on the server; fields your role may not see are not sent." />
      {caseId && (
        <div className="notice" role="status">
          <Info size={14} /> Evidence for ticket <strong className="mono">{ticket.data?.case_ref ?? `#${caseId}`}</strong>: only records of that ticket's customer are listed.
          <button className="btn btn-ghost btn-sm" onClick={() => { const n = new URLSearchParams(params); n.delete('case'); setParams(n) }}><X size={12} /> Leave ticket context</button>
        </div>
      )}
      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} empty={!!sources.data && !source?.tables.length} label="authorised tables">
        {source && (
          <section className="card">
            <div className="unavailable"><Info size={14} /><div><strong>{source.label}</strong><div className="muted small">{source.description}</div></div></div>
            <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setOffset(0); setQuery(field && value.trim() ? { field, value: value.trim() } : null) }}>
              <label className="field-inline"><span>Database</span><select disabled aria-label="Database"><option>{source.label}</option></select></label>
              <label className="field-inline"><span>Table</span>
                <select value={table} onChange={(e) => { setTable(e.target.value); setField(''); setValue(''); setQuery(null); setSort(''); setOffset(0) }} aria-label="Table">
                  {source.tables.map((t) => <option key={t.name} value={t.name}>{t.label} ({t.visible_columns} visible)</option>)}
                </select></label>
              {!caseId && (<>
                <label className="field-inline"><span>Field</span>
                  <select value={field} onChange={(e) => setField(e.target.value)} aria-label="Search field">
                    <option value="">— none —</option>{searchable.map((c) => <option key={c.field} value={c.field}>{c.field}</option>)}
                  </select></label>
                <input className="input grow" value={value} onChange={(e) => setValue(e.target.value)} maxLength={255} disabled={!field} placeholder={field ? `Exact ${field}` : 'Choose a permitted field'} aria-label="Search value" />
                <button className="btn btn-primary btn-sm" type="submit" disabled={!field || !value.trim()}><Search size={13} /> Search</button>
              </>)}
              <label className="field-inline"><span>Sort</span>
                <select value={sort} onChange={(e) => { setSort(e.target.value); setOffset(0) }} aria-label="Sort field">
                  <option value="">default</option>{searchable.map((c) => <option key={c.field} value={c.field}>{c.field}</option>)}
                </select></label>
              <select value={order} onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')} aria-label="Sort order"><option value="desc">desc</option><option value="asc">asc</option></select>
            </form>
            <p className="muted small">Search and sort are offered only on fields you see unmasked (a masked field cannot be searched without revealing it).</p>
            <LoadState loading={results.loading && !results.data} error={results.error} onRetry={results.reload} empty={!!results.data && !results.data.items.length} label="records">
              {results.data && (
                <>
                  <div className="table-wrap"><table className="table compact" aria-label={`${table} records`}>
                    <thead><tr>{results.data.columns.map((c) => <th key={c}>{c}{results.data!.strategies[c] !== 'none' && <small className="mask-tag">{results.data!.strategies[c]}</small>}</th>)}<th><span className="sr-only">Open</span></th></tr></thead>
                    <tbody>{results.data.items.map((r, i) => (
                      <tr key={String(r.id ?? i)}>
                        {results.data!.columns.map((c) => <td key={c} className="small"><Masked value={r[c]} strategy={results.data!.strategies[c]} /></td>)}
                        <td>{typeof r.id === 'number' && <button className="btn btn-ghost btn-sm" onClick={() => setOpen({ table, id: r.id as number })} aria-label={`Open record ${r.id}`}>Open</button>}</td>
                      </tr>
                    ))}</tbody>
                  </table></div>
                  <Pager offset={offset} limit={LIMIT} hasMore={results.data.has_more} count={results.data.items.length} onChange={setOffset} />
                </>
              )}
            </LoadState>
          </section>
        )}
      </LoadState>
      {open && source && <RecordDrawer source={source.id} table={open.table} id={open.id} caseId={caseId} onClose={() => setOpen(null)}
        onRequest={() => nav(`/fraud/masking?tab=requests&new=1&table=${open.table}&record=${open.id}${caseId ? `&case=${caseId}` : ''}`)} />}
    </Page>
  )
}

function RecordDrawer({ source, table, id, caseId, onClose, onRequest }: { source: string; table: string; id: number; caseId: number | null; onClose: () => void; onRequest: () => void }) {
  const rec = useApi((s) => fraudApi.record(source, table, id, caseId, s), `frec-${table}-${id}-${caseId}`)
  const d = rec.data
  return (
    <Drawer title={`${humanize(table)} #${id}`} onClose={onClose}>
      <LoadState loading={rec.loading && !d} error={rec.error} onRetry={rec.reload} label="record">
        {d && (
          <div className="stack-sm">
            <section className="card">
              <div className="row between"><h4>Fields</h4><button className="btn btn-ghost btn-sm" onClick={onRequest}><KeyRound size={13} /> Request temporary access</button></div>
              <table className="table compact" aria-label="Record fields"><tbody>
                {d.fields.map((f) => (
                  <tr key={f.field}>
                    <td className="mono small">{f.field}</td>
                    <td className="small">{f.field in d.granted ? <span title="Temporary grant (dual-approved, expires)"><strong>{String(d.granted[f.field])}</strong> <small className="mask-tag">granted</small></span>
                      : f.allowed ? <Masked value={d.item[f.field]} strategy={d.strategies[f.field]} /> : <Restricted reason={f.reason} />}</td>
                    <td className="muted small">{f.explanation}</td>
                  </tr>
                ))}
              </tbody></table>
              {d.grants.length > 0 && <p className="small">Active temporary access: {d.grants.map((g) => `#${g.id} (${g.fields.join(', ')})`).join('; ')}</p>}
            </section>
            {RELATED.filter(([t]) => t !== table && d.related[t]).map(([t, label, cols]) => {
              const rel = d.related[t]
              return (
                <section key={t} className="card" aria-label={`Related ${label}`}>
                  <h4>{label}</h4>
                  {rel.restricted_reason ? <Restricted reason={rel.restricted_reason} /> : !rel.items.length ? <p className="muted small">None.</p> : (
                    <table className="table compact"><thead><tr>{cols.filter((c) => rel.strategies && c in rel.strategies).map((c) => <th key={c}>{c}</th>)}</tr></thead>
                      <tbody>{rel.items.slice(0, 10).map((r, i) => <tr key={i}>{cols.filter((c) => rel.strategies && c in rel.strategies).map((c) => <td key={c} className="small"><Masked value={r[c]} strategy={rel.strategies?.[c]} /></td>)}</tr>)}</tbody></table>
                  )}
                </section>
              )
            })}
          </div>
        )}
      </LoadState>
    </Drawer>
  )
}
