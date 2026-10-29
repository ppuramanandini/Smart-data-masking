import { useEffect, useState } from 'react'
import { adminApi } from '../../services/admin'
import { useApi } from '../../services/useApi'
import { Page, PageHeader } from '../../components/ui'
import { DatasetStatusBadge, fmtDate, fmtInt, humanize, LoadState, Pager, RefreshButton } from '../../components/admin'

// Scan results of uploaded datasets (backend: dataset_pii_findings, GET /admin/pii-findings). Counts only:
// the backend never stores or returns matched values, so the "example" column shows the placeholder the
// sanitiser would use, not data.

const LIMIT = 50

// Placeholders used by the backend's sanitiser (app/privacy/detection.py PLACEHOLDERS).
const PLACEHOLDER: Record<string, string> = {
  email: '[EMAIL]', phone: '[PHONE]', card_number: '[CARD]', aadhaar: '[AADHAAR]', pan: '[PAN]',
  account_number: '[ACCOUNT]', customer_ref: '[CUSTOMER_REF]', name: '••••••', personal_data: '••••••',
}
const CATEGORIES = ['email', 'phone', 'card_number', 'aadhaar', 'pan', 'account_number', 'customer_ref', 'name', 'personal_data', 'unscannable']

const MATCH_HELP: Record<string, string> = {
  schema: 'column is classified as personal data in the schema',
  validated: 'pattern + checksum or structure check passed',
  pattern: 'shape match only',
}

export default function PiiDiscovery() {
  const [resource, setResource] = useState('')
  const [category, setCategory] = useState('')
  const [review, setReview] = useState(false)
  const [offset, setOffset] = useState(0)
  const query = { resource, category, requires_review: review || undefined, limit: LIMIT, offset }
  const findings = useApi((s) => adminApi.piiFindings(query, s), JSON.stringify(query))
  const failed = useApi((s) => adminApi.datasets({ pii_scan_status: 'failed', limit: 20 }, s), 'scan-failed')
  useEffect(() => setOffset(0), [resource, category, review])

  return (
    <Page>
      <PageHeader
        eyebrow="Data management · Administrator"
        title="PII Discovery"
        sub="What the scanner found in each uploaded dataset, per column and category. Counts and categories only, never values."
        right={<RefreshButton onClick={() => { findings.reload(); failed.reload() }} loading={findings.loading} />}
      />

      <div className="grid-2">
        <section className="card">
          <div className="card-head"><h3>How detection works</h3><span className="badge badge-copper">pattern-based, not NER</span></div>
          <p className="small">
            The scanner is the backend's deterministic baseline: regular expressions plus checks (Luhn for card numbers,
            Verhoeff for Aadhaar, holder type for PAN). Columns classified as personal data in the schema are always
            reported (<span className="mono">schema</span>), whatever their content.
          </p>
          <p className="small" style={{ marginTop: 8 }}>
            Text columns are also scanned for e-mail addresses, phone numbers, card, Aadhaar, PAN and account-like numbers,
            and customer references. <strong>Personal names, addresses and dates of birth in free text are not detected.</strong>{' '}
            A clean result means “nothing recognisable found”, not “no personal data”.
          </p>
        </section>
        <section className="card">
          <div className="card-head"><h3>Scan errors</h3></div>
          <LoadState loading={failed.loading && !failed.data} error={failed.error} onRetry={failed.reload} label="scan errors">
            {failed.data && (failed.data.items.length ? (
              <ul className="health">
                {failed.data.items.map((d) => (
                  <li key={d.id}><span>#{d.id} {d.display_name} <span className="mono small">{d.resource}</span></span><DatasetStatusBadge status={d.status} /></li>
                ))}
              </ul>
            ) : <div className="state">No dataset has a failed scan. A failed scan always blocks the import.</div>)}
          </LoadState>
        </section>
      </div>

      <section className="card">
        <div className="toolbar">
          <label className="field">
            <span>Table</span>
            <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Filter by table">
              <option value="">All tables</option>
              {['customers', 'transactions', 'support_tickets', 'loans', 'kyc_documents', 'crm_notes'].map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Category</span>
            <select className="input" value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Filter by category">
              <option value="">All categories</option>
              {CATEGORIES.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
            </select>
          </label>
          <label className="row gap-sm small" style={{ paddingBottom: 8 }}>
            <input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} /> Needs review only
          </label>
        </div>
        <LoadState loading={findings.loading && !findings.data} error={findings.error} onRetry={findings.reload} label="scan results">
          {findings.data && (findings.data.items.length ? (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>Dataset</th><th>Column</th><th>Category</th><th>Match</th><th>Rows</th><th>Occurrences</th><th>Shown as</th><th>Scanned</th></tr>
                  </thead>
                  <tbody>
                    {findings.data.items.map((f, i) => (
                      <tr key={`${f.dataset_id}-${f.column}-${f.category}-${f.match_type}-${i}`}>
                        <td>
                          <strong>#{f.dataset_id}</strong> {f.dataset_name}
                          <div className="small"><span className="mono">{f.resource}</span> · <DatasetStatusBadge status={f.dataset_status} /></div>
                        </td>
                        <td className="mono small">{f.column}</td>
                        <td>
                          {humanize(f.category)}
                          {f.requires_review && <div className="sec-tag" title="Ambiguous pattern: the category is a best guess">needs review</div>}
                          {f.category === 'unscannable' && <div className="small burgundy-text">value too long to scan</div>}
                        </td>
                        <td className="small" title={MATCH_HELP[f.match_type]}>{f.match_type}{f.sensitivity ? ` · ${f.sensitivity}` : ''}</td>
                        <td>{fmtInt(f.rows_affected)}</td>
                        <td>{fmtInt(f.occurrences)}</td>
                        <td><span className="placeholder-token">{PLACEHOLDER[f.category] ?? '••••••'}</span></td>
                        <td className="small nowrap">{humanize(f.pii_scan_status)} · {fmtDate(f.pii_scanned_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={offset} limit={LIMIT} hasMore={findings.data.has_more} count={findings.data.items.length} onChange={setOffset} />
              <p className="note">The backend does not store a confidence score, so none is shown. “Match” says how each finding was made.</p>
            </>
          ) : (
            <div className="state">{resource || category || review ? 'No findings match these filters.' : 'No scan results yet. Upload a dataset to scan it.'}</div>
          ))}
        </LoadState>
      </section>
    </Page>
  )
}
