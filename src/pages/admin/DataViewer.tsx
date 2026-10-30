import { useState } from 'react'
import { Info } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Drawer, LoadState, Pager, RefreshButton } from '../../components/admin'
import { Masked } from '../../components/support'
import { api } from '../../services/api'
import { useApi } from '../../services/useApi'

// Task 07: the administrator's view of the stored records, through the same protected data API every role uses
// (/api/v1/{dataset}). Values are masked by the ADMINISTRATOR's policy on the server; fields without an admin rule are
// absent. Used in the cross-role demonstration: the same record looks different to Support and to the Analyst.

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
const LIMIT = 25

interface DataPage { items: Record<string, unknown>[]; fields: Record<string, string>; limit: number; offset: number; has_more: boolean }
interface DataItem { item: Record<string, unknown>; fields: Record<string, string> }

export default function DataViewer() {
  const [key, setKey] = useState('customers')
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<number | null>(null)
  const ds = DATASETS.find((d) => d.key === key)!
  const page = useApi((s) => api<DataPage>(ds.path, { query: { limit: LIMIT, offset }, signal: s }), `${key}-${offset}`)
  const columns = page.data ? Object.keys(page.data.fields) : []
  return (
    <Page>
      <PageHeader eyebrow="Privacy control · Administrator" title="Data Viewer"
        sub="Stored records exactly as the administrator policy returns them. Support and Analyst receive the same records through their own policies."
        right={<RefreshButton onClick={page.reload} loading={page.loading} />} />
      <section className="card">
        <div className="toolbar">
          <label className="field-inline"><span>Dataset</span>
            <select value={key} onChange={(e) => { setKey(e.target.value); setOffset(0) }} aria-label="Dataset">
              {DATASETS.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
            </select>
          </label>
        </div>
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
              <Pager offset={offset} limit={LIMIT} hasMore={page.data.has_more} count={page.data.items.length} onChange={setOffset} />
            </>
          )}
        </LoadState>
      </section>
      {open && <RecordDrawer path={ds.path} label={ds.label} id={open} onClose={() => setOpen(null)} />}
    </Page>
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
