import { useState } from 'react'
import { Info } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Drawer, LoadState, Pager, RefreshButton, fmtInt } from '../../components/admin'
import { Masked } from '../../components/support'
import { api } from '../../services/api'
import { useApi } from '../../services/useApi'
import { sourceDataApi, type SourceColumn } from '../../services/sourceData'

// Task 07: the administrator's view of the stored records, through the same protected data API every role uses
// (/api/v1/{dataset}). Values are masked by the ADMINISTRATOR's policy on the server; fields without an admin rule are
// absent. Used in the cross-role demonstration: the same record looks different to Support and to the Analyst.
// Task 09: the imported source datasets (/api/v1/source-datasets) are listed too, with their real column names; the
// server returns only the datasets and columns the administrator's permissions and saved policies allow.

export const DATASETS: { key: string; path: string; label: string }[] = [
  { key: 'customers', path: '/customers', label: 'Customers' },
  { key: 'accounts', path: '/accounts', label: 'Accounts' },
  { key: 'transactions', path: '/transactions', label: 'Transactions' },
  { key: 'loans', path: '/loans', label: 'Loans' },
  { key: 'fraud_alerts', path: '/fraud-alerts', label: 'Fraud Alerts' },
  { key: 'support_tickets', path: '/support-tickets', label: 'Support Cases' },
  { key: 'kyc_documents', path: '/kyc-documents', label: 'KYC Documents' },
  { key: 'crm_notes', path: '/crm-notes', label: 'CRM Notes' },
]
const SRC = 'src:'
const LIMIT = 25

interface DataPage { items: Record<string, unknown>[]; fields: Record<string, string>; limit: number; offset: number; has_more: boolean }
interface DataItem { item: Record<string, unknown>; fields: Record<string, string> }

export default function DataViewer() {
  const [key, setKey] = useState('customers')
  const [offset, setOffset] = useState(0)
  const [tick, setTick] = useState(0)
  const sources = useApi((s) => sourceDataApi.datasets(s), `src-datasets-${tick}`)
  const source = key.startsWith(SRC) ? key.slice(SRC.length) : null
  return (
    <Page>
      <PageHeader eyebrow="Privacy control · Administrator" title="Data Viewer"
        sub="Stored records exactly as the administrator policy returns them. Support and Analyst receive the same records through their own policies."
        right={<RefreshButton onClick={() => setTick((t) => t + 1)} loading={sources.loading} />} />
      <section className="card">
        <div className="toolbar">
          <label className="field-inline"><span>Dataset</span>
            <select value={key} onChange={(e) => { setKey(e.target.value); setOffset(0) }} aria-label="Dataset">
              <optgroup label="Application datasets">
                {DATASETS.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
              </optgroup>
              {!!sources.data?.length && (
                <optgroup label="Imported source datasets">
                  {sources.data.map((d) => <option key={d.name} value={SRC + d.name}>{d.label} ({d.name})</option>)}
                </optgroup>
              )}
            </select>
          </label>
        </div>
        {source
          ? <SourceDataset key={`${source}-${tick}`} name={source} offset={offset} onOffset={setOffset} />
          : <AppDataset key={`${key}-${tick}`} ds={DATASETS.find((d) => d.key === key)!} offset={offset} onOffset={setOffset} />}
      </section>
    </Page>
  )
}

function AppDataset({ ds, offset, onOffset }: { ds: (typeof DATASETS)[number]; offset: number; onOffset: (n: number) => void }) {
  const [open, setOpen] = useState<number | null>(null)
  const page = useApi((s) => api<DataPage>(ds.path, { query: { limit: LIMIT, offset }, signal: s }), `${ds.key}-${offset}`)
  const columns = page.data ? Object.keys(page.data.fields) : []
  return (
    <>
      <div className="unavailable small"><Info size={13} /> Synthetic demo data only. A field without an active administrator rule is not returned at all (default deny); masked values are masked on the server.</div>
      <LoadState loading={page.loading && !page.data} error={page.error} onRetry={page.reload} empty={!!page.data && !page.data.items.length} label="records">
        {page.data && (
          <>
            <div className="table-wrap">
              <table className="table compact" aria-label={`${ds.label} records`}>
                <thead><tr>{columns.map((c) => <th key={c}>{c}{page.data!.fields[c] !== 'none' && <small className="mask-tag">{page.data!.fields[c]}</small>}</th>)}<th><span className="sr-only">Open</span></th></tr></thead>
                <tbody>
                  {page.data.items.map((r, i) => (
                    <tr key={String(r.id ?? i)}>
                      {columns.map((c) => <td key={c} className="small"><Masked value={r[c]} strategy={page.data!.fields[c]} /></td>)}
                      <td>{typeof r.id === 'number' && <button className="btn btn-ghost btn-sm" onClick={() => setOpen(r.id as number)} aria-label={`Open record ${r.id}`}>Open</button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager offset={offset} limit={LIMIT} hasMore={page.data.has_more} count={page.data.items.length} onChange={onOffset} />
          </>
        )}
      </LoadState>
      {open && <RecordDrawer path={ds.path} label={ds.label} id={open} onClose={() => setOpen(null)} />}
    </>
  )
}

function SourceDataset({ name, offset, onOffset }: { name: string; offset: number; onOffset: (n: number) => void }) {
  const [open, setOpen] = useState<string | null>(null)
  const page = useApi((s) => sourceDataApi.page(name, LIMIT, offset, s), `src-${name}-${offset}`)
  const d = page.data
  const shown = d ? d.columns.filter((c) => c.allowed) : []
  const hidden = d ? d.columns.filter((c) => !c.allowed) : []
  const pk = d?.primary_key.length === 1 ? d.columns.find((c) => c.column === d.primary_key[0]) : undefined
  return (
    <>
      <div className="unavailable small"><Info size={13} /> Imported source dataset, read through the privacy engine. Columns without an active administrator rule, and columns not classified in the privacy catalog, are not returned (default deny).</div>
      <LoadState loading={page.loading && !d} error={page.error} onRetry={page.reload} empty={!!d && !d.items.length} label="records">
        {d && (
          <>
            <p className="small muted">{fmtInt(d.total)} record(s) in <span className="mono">{d.dataset}</span> · {shown.length} of {d.columns.length} column(s) visible to you</p>
            <div className="table-wrap">
              <table className="table compact" aria-label={`${d.label} source records`}>
                <thead><tr>{shown.map((c) => <th key={c.column} title={c.explanation}>{c.column}{d.strategies[c.field] && d.strategies[c.field] !== 'none' && <small className="mask-tag">{d.strategies[c.field]}</small>}</th>)}<th><span className="sr-only">Open</span></th></tr></thead>
                <tbody>
                  {d.items.map((r, i) => {
                    const k = pk && pk.allowed && d.strategies[pk.field] === 'none' ? String(r[pk.field] ?? '') : ''
                    return (
                      <tr key={k || i}>
                        {shown.map((c) => <td key={c.column} className="small"><Masked value={r[c.field]} strategy={d.strategies[c.field]} /></td>)}
                        <td>{k && <button className="btn btn-ghost btn-sm" onClick={() => setOpen(k)} aria-label={`Open record ${k}`}>Open</button>}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <Pager offset={offset} limit={LIMIT} hasMore={d.has_more} count={d.items.length} onChange={onOffset} />
            {hidden.length > 0 && <HiddenColumns columns={hidden} />}
          </>
        )}
      </LoadState>
      {open && <SourceRecordDrawer name={name} recordKey={open} onClose={() => setOpen(null)} />}
    </>
  )
}

function HiddenColumns({ columns }: { columns: SourceColumn[] }) {
  return (
    <details className="small" aria-label="Columns not returned">
      <summary>{columns.length} column(s) not returned to you</summary>
      <ul>{columns.map((c) => <li key={c.column}><span className="mono">{c.column}</span>{c.sensitivity ? ` (${c.sensitivity})` : ''}: {c.explanation}</li>)}</ul>
    </details>
  )
}

function SourceRecordDrawer({ name, recordKey, onClose }: { name: string; recordKey: string; onClose: () => void }) {
  const rec = useApi((s) => sourceDataApi.record(name, recordKey, s), `src-${name}/${recordKey}`)
  return (
    <Drawer title={`${name} · ${recordKey}`} onClose={onClose}>
      <LoadState loading={rec.loading && !rec.data} error={rec.error} onRetry={rec.reload} label="record">
        {rec.data && (
          <div className="card">
            <dl className="kv" aria-label="Record fields">
              {rec.data.columns.map((c) => (
                <div key={c.column} className="kv-row" style={{ display: 'contents' }}>
                  <dt className="mono">{c.column}</dt>
                  <dd>{c.allowed ? <Masked value={rec.data!.item[c.field]} strategy={rec.data!.strategies[c.field]} /> : <span className="muted small">not returned · {c.explanation}</span>}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </LoadState>
    </Drawer>
  )
}

function RecordDrawer({ path, label, id, onClose }: { path: string; label: string; id: number; onClose: () => void }) {
  const rec = useApi((s) => api<DataItem>(`${path}/${id}`, { signal: s }), `${path}/${id}`)
  return (
    <Drawer title={`${label} #${id}`} onClose={onClose}>
      <LoadState loading={rec.loading && !rec.data} error={rec.error} onRetry={rec.reload} label="record">
        {rec.data && (
          <div className="card">
            <dl className="kv" aria-label="Record fields">
              {Object.entries(rec.data.item).map(([k, v]) => (
                <div key={k} className="kv-row" style={{ display: 'contents' }}>
                  <dt className="mono">{k}</dt><dd><Masked value={v} strategy={rec.data!.fields[k]} /></dd>
                </div>
              ))}
            </dl>
            <p className="muted small">Shown through the administrator policy. Open the same record as a support agent or analyst to compare.</p>
          </div>
        )}
      </LoadState>
    </Drawer>
  )
}
