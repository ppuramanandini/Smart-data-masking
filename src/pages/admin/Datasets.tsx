import { useEffect, useMemo, useState, type ChangeEvent, type DragEvent } from 'react'
import { FileUp, Upload } from 'lucide-react'
import { ApiError } from '../../services/api'
import { adminApi, DATASET_STATUSES, type Dataset, type ImportFormat, type Preview } from '../../services/admin'
import { useApi } from '../../services/useApi'
import { Page, PageHeader } from '../../components/ui'
import {
  Confirm, DatasetStatusBadge, Drawer, ErrorBox, fmtBytes, fmtDate, fmtInt, humanize, LoadState, Pager, RefreshButton,
} from '../../components/admin'

// Dataset workflow (backend: app/services/datasets.py). Upload = validate + PII scan + stage, in ONE request;
// nothing reaches the business table until an administrator confirms the import. Every state shown here is
// the state the server returned.

const LIMIT = 20

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const id = window.setTimeout(() => setV(value), ms)
    return () => window.clearTimeout(id)
  }, [value, ms])
  return v
}

export const RECOVERY: Record<string, string> = {
  validated: 'Validated and scanned. Review the PII summary and the masked preview, then confirm the import.',
  rejected: 'Nothing was stored in the business tables. Fix the listed rows or columns in the source file and upload it again.',
  import_failed: 'Nothing was imported (the import is all-or-nothing). Fix the cause listed below, then retry the import or discard the dataset.',
  imported: 'Every row was written to the target table in one transaction. Imported rows are read only through the privacy engine.',
  discarded: 'Withdrawn before import. Its staged rows were deleted; the same file can be uploaded again.',
}

export default function Datasets() {
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [resource, setResource] = useState('')
  const [offset, setOffset] = useState(0)
  const [openId, setOpenId] = useState<number | null>(null)
  const [uploading, setUploading] = useState(false)
  const term = useDebounced(q.trim())
  const query = { q: term, status, resource, limit: LIMIT, offset }
  const list = useApi((s) => adminApi.datasets(query, s), JSON.stringify(query))
  const format = useApi((s) => adminApi.importFormat(s), 'import-format')
  useEffect(() => setOffset(0), [term, status, resource])

  return (
    <Page>
      <PageHeader
        eyebrow="Data management · Administrator"
        title="Datasets"
        sub="Upload CSV files into one of the six business tables. Each file is validated and scanned first; you confirm the import."
        right={
          <div className="row gap-sm">
            <RefreshButton onClick={list.reload} loading={list.loading} />
            <button className="btn btn-primary" onClick={() => setUploading((u) => !u)}><Upload size={15} /> Upload CSV</button>
          </div>
        }
      />

      {uploading && (
        <UploadPanel
          format={format.data}
          formatError={format.error}
          onDone={(id) => {
            list.reload()
            if (id) setOpenId(id)
          }}
          onClose={() => setUploading(false)}
        />
      )}

      <section className="card">
        <div className="toolbar">
          <label className="field grow">
            <span>Search</span>
            <input className="input" placeholder="Name or file name" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search datasets" />
          </label>
          <label className="field">
            <span>Status</span>
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filter by status">
              <option value="">All statuses</option>
              {DATASET_STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Target table</span>
            <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Filter by table">
              <option value="">All tables</option>
              {(format.data?.resources ?? []).map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
            </select>
          </label>
        </div>
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} label="datasets">
          {list.data && (list.data.items.length ? (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>Dataset</th><th>Table</th><th>Status</th><th>Rows × cols</th><th>PII scan</th><th>Uploaded</th><th /></tr>
                  </thead>
                  <tbody>
                    {list.data.items.map((d) => (
                      <tr key={d.id}>
                        <td>
                          <strong>{d.display_name}</strong>
                          <div className="muted small mono">#{d.id}{d.original_filename ? ` · ${d.original_filename}` : ''}</div>
                        </td>
                        <td className="mono small">{d.resource}</td>
                        <td>
                          <DatasetStatusBadge status={d.status} />
                          {d.error_count > 0 && <div className="small burgundy-text">{d.error_count} problem(s)</div>}
                        </td>
                        <td className="small">{fmtInt(d.row_count)} × {d.column_count}</td>
                        <td className="small">{humanize(d.pii_scan_status)}</td>
                        <td className="small nowrap">{fmtDate(d.created_at)}</td>
                        <td><button className="btn btn-ghost btn-sm" onClick={() => setOpenId(d.id)}>Open</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={offset} limit={LIMIT} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />
            </>
          ) : (
            <div className="state">{term || status || resource ? 'No datasets match these filters.' : 'No datasets uploaded yet. Use “Upload CSV” to add one.'}</div>
          ))}
        </LoadState>
      </section>

      {openId != null && <DatasetDrawer id={openId} onClose={() => setOpenId(null)} onChanged={list.reload} />}
    </Page>
  )
}

// ---------------------------------------------------------------- upload

type Phase = 'idle' | 'sending' | 'done' | 'failed'

function UploadPanel({
  format, formatError, onDone, onClose,
}: { format: ImportFormat | null; formatError: ApiError | null; onDone: (id?: number) => void; onClose: () => void }) {
  const [resource, setResource] = useState('customers')
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [over, setOver] = useState(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const [result, setResult] = useState<{ dataset: Dataset; preview: Preview } | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const spec = format?.resources.find((r) => r.resource === resource)
  const tooBig = !!file && !!format && file.size > format.max_upload_bytes

  const pick = (f: File | null | undefined) => {
    setFile(f ?? null)
    setResult(null)
    setError(null)
    setPhase('idle')
    if (f && !name) setName(f.name.replace(/\.csv$/i, '').slice(0, 100))
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    pick(e.dataTransfer.files?.[0])
  }

  const submit = async () => {
    if (!file || !name.trim() || tooBig) return
    setPhase('sending')
    setError(null)
    setResult(null)
    try {
      const safeName = /^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,115}\.[Cc][Ss][Vv]$/.test(file.name) ? file.name : undefined
      const r = await adminApi.upload(resource, name.trim(), file, safeName)
      setResult(r)
      setPhase('done')
      onDone(r.dataset.id)
    } catch (e) {
      const err = e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The upload could not be sent.')
      setError(err)
      setPhase('failed')
      if (err.details.refId != null) onDone() // a rejected upload is still registered: refresh the list
    }
  }

  const step = (label: string, state: 'done' | 'now' | 'bad' | '') => <li className={state}>{label}</li>

  return (
    <section className="card">
      <div className="card-head">
        <h3>Upload a CSV</h3>
        <button className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>
      </div>
      {formatError && <ErrorBox error={formatError} title="The import rules could not be loaded." />}
      <div className="form-grid">
        <label className="field">
          <span>Target table</span>
          <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} disabled={phase === 'sending'}>
            {(format?.resources ?? [{ resource: 'customers', columns: [] }]).map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
          </select>
        </label>
        <label className="field">
          <span>Display name</span>
          <input className="input" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. October customers" disabled={phase === 'sending'} />
        </label>
      </div>
      <label
        className={`dropzone${over ? ' over' : ''}`}
        style={{ marginTop: 14 }}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <FileUp size={20} />
        <strong>{file ? file.name : 'Choose a CSV file or drop it here'}</strong>
        <span className="small">
          {file ? fmtBytes(file.size) : 'UTF-8, comma-separated, one header row.'}
          {format && ` Limit ${fmtBytes(format.max_upload_bytes)} and ${fmtInt(format.max_rows)} rows.`}
        </span>
        <input className="sr-only" type="file" accept=".csv,text/csv" aria-label="CSV file" onChange={(e: ChangeEvent<HTMLInputElement>) => pick(e.target.files?.[0])} />
      </label>
      {tooBig && <div className="error" role="alert" style={{ marginTop: 10 }}>The file is larger than the server's limit. Split it and upload the parts.</div>}

      {spec && (
        <details className="demo-box">
          <summary>Columns accepted for <span className="mono">{resource}</span> ({spec.columns.filter((c) => c.required).length} required)</summary>
          <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>Column</th><th>Type</th><th>Rules</th></tr></thead>
              <tbody>
                {spec.columns.map((c) => (
                  <tr key={c.name}>
                    <td className="mono small">{c.name}{c.required ? ' *' : ''}</td>
                    <td className="small">{c.type}{c.max_length ? ` (≤${c.max_length})` : ''}</td>
                    <td className="small">
                      {[
                        c.choices.length ? `one of ${c.choices.join(', ')}` : '',
                        c.unique ? 'unique' : '',
                        c.references ? `existing ${c.references} id` : '',
                        c.allowed_roles?.length ? `active ${c.allowed_roles.join(' / ')} user` : '',
                        c.sensitivity ? `PII: ${c.sensitivity}` : '',
                      ].filter(Boolean).join(' · ') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      <div className="row between" style={{ marginTop: 16, flexWrap: 'wrap', gap: 10 }}>
        <ul className="steps" aria-label="Upload progress">
          {step('File selected', file ? 'done' : '')}
          {step(phase === 'sending' ? 'Sending & validating on the server…' : 'Validated & scanned', phase === 'sending' ? 'now' : phase === 'done' ? 'done' : phase === 'failed' ? 'bad' : '')}
          {step('Awaiting your import', phase === 'done' ? 'now' : '')}
        </ul>
        <button className="btn btn-primary" onClick={submit} disabled={!file || !name.trim() || tooBig || phase === 'sending'}>
          <Upload size={15} /> {phase === 'sending' ? 'Validating…' : 'Upload and validate'}
        </button>
      </div>

      {error && (
        <div style={{ marginTop: 14 }}>
          <ErrorBox
            error={error}
            title={
              error.code === 'validation_failed' ? `Rejected: the file was registered as dataset #${error.details.refId} but nothing was staged.`
                : error.code === 'duplicate_upload' ? `These rows were already uploaded for this table (dataset #${error.details.refId}).`
                  : undefined
            }
          />
          {error.code === 'validation_failed' && <p className="note">{RECOVERY.rejected}</p>}
          {error.code === 'duplicate_upload' && <p className="note">Open the existing dataset instead, or discard it first if it has not been imported.</p>}
        </div>
      )}
      {result && (
        <div className="ok-box" role="status" style={{ marginTop: 14 }}>
          Dataset #{result.dataset.id} validated: {fmtInt(result.dataset.row_count)} rows, {result.dataset.column_count} columns,
          PII scan {result.dataset.pii_scan_status}. Nothing has been imported yet. Open it to review and confirm.
        </div>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- detail

function DatasetDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const ds = useApi((s) => adminApi.dataset(id, s), `ds-${id}`)
  const staged = ds.data?.status === 'validated' || ds.data?.status === 'import_failed'
  const preview = useApi((s) => (staged ? adminApi.preview(id, s) : Promise.resolve(null)), `pv-${id}-${staged}-${ds.data?.updated_at}`)
  const [confirm, setConfirm] = useState<'import' | 'discard' | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<ApiError | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const run = async (what: 'import' | 'discard') => {
    setBusy(true)
    setActionError(null)
    setMessage(null)
    try {
      if (what === 'import') {
        const r = await adminApi.importDataset(id)
        setMessage(r.replayed ? 'This dataset had already been imported; nothing was written again.' : `Imported ${fmtInt(r.dataset.imported_rows)} rows into ${r.dataset.resource}.`)
      } else {
        await adminApi.discardDataset(id)
        setMessage('Dataset discarded. Its staged rows were deleted.')
      }
    } catch (e) {
      setActionError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The request failed.'))
    } finally {
      setBusy(false)
      setConfirm(null)
      ds.reload()
      onChanged()
    }
  }

  const d = ds.data
  const findings = useMemo(() => d?.pii_findings ?? [], [d])
  return (
    <Drawer title={d ? d.display_name : `Dataset #${id}`} onClose={onClose}>
      <LoadState loading={ds.loading && !d} error={ds.error} onRetry={ds.reload} label="the dataset">
        {d && (
          <>
            <section className="card">
              <div className="card-head">
                <h3>Status</h3>
                <DatasetStatusBadge status={d.status} />
              </div>
              <p className="small">{RECOVERY[d.status]}</p>
              <dl className="kv" style={{ marginTop: 12 }}>
                <dt>Dataset</dt><dd className="mono">#{d.id}{d.original_filename ? ` · ${d.original_filename}` : ''}</dd>
                <dt>Target table</dt><dd className="mono">{d.resource}</dd>
                <dt>Size</dt><dd>{fmtBytes(d.size_bytes)} · {fmtInt(d.row_count)} rows × {d.column_count} columns</dd>
                <dt>Validation</dt><dd>{d.validation_status}{d.error_count ? ` · ${d.error_count} problem(s)` : ''}</dd>
                <dt>PII scan</dt><dd>{humanize(d.pii_scan_status)}{d.pii_scanned_at ? ` · ${fmtDate(d.pii_scanned_at)}` : ''}</dd>
                <dt>Uploaded</dt><dd>{fmtDate(d.created_at)}{d.created_by_user_id ? ` by user #${d.created_by_user_id}` : ''}</dd>
                <dt>Import attempts</dt><dd>{d.import_attempts}</dd>
                {d.imported_at && <><dt>Imported</dt><dd>{fmtDate(d.imported_at)} · {fmtInt(d.imported_rows)} rows{d.imported_by_user_id ? ` by user #${d.imported_by_user_id}` : ''}</dd></>}
                {d.discarded_at && <><dt>Discarded</dt><dd>{fmtDate(d.discarded_at)}</dd></>}
                <dt>SHA-256</dt><dd className="mono small">{d.content_sha256}</dd>
              </dl>
              {message && <div className="ok-box" role="status" style={{ marginTop: 12 }}>{message}</div>}
              {actionError && <div style={{ marginTop: 12 }}><ErrorBox error={actionError} /></div>}
              {staged && (
                <div className="row gap-sm" style={{ marginTop: 14 }}>
                  <button className="btn btn-primary" onClick={() => setConfirm('import')} disabled={busy || d.pii_scan_status !== 'completed'}>
                    {d.status === 'import_failed' ? 'Retry import' : 'Import into table'}
                  </button>
                  <button className="btn btn-ghost" onClick={() => setConfirm('discard')} disabled={busy}>Discard</button>
                </div>
              )}
            </section>

            {d.errors.length > 0 && (
              <section className="card">
                <div className="card-head"><h3>Problems</h3><span className="muted small">{d.error_count} total · locations only, never values</span></div>
                <div className="table-wrap">
                  <table className="table compact">
                    <thead><tr><th>Row</th><th>Column</th><th>Problem</th></tr></thead>
                    <tbody>
                      {d.errors.map((p, i) => (
                        <tr key={i}><td>{p.row ?? 'file'}</td><td className="mono small">{p.column ?? '—'}</td><td className="small">{p.message} <span className="muted mono">({p.code})</span></td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            <section className="card">
              <div className="card-head"><h3>PII scan summary</h3><span className="muted small">pattern-based detection · counts only</span></div>
              {findings.length ? (
                <div className="table-wrap">
                  <table className="table compact">
                    <thead><tr><th>Column</th><th>Category</th><th>Match</th><th>Rows</th><th>Occurrences</th></tr></thead>
                    <tbody>
                      {findings.map((f, i) => (
                        <tr key={i}>
                          <td className="mono small">{f.column}</td>
                          <td>{humanize(f.category)}{f.requires_review && <span className="sec-tag">review</span>}</td>
                          <td className="small">{f.match_type}{f.sensitivity ? ` · ${f.sensitivity}` : ''}</td>
                          <td>{fmtInt(f.rows_affected)}</td><td>{fmtInt(f.occurrences)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="state">{d.pii_scan_status === 'completed' ? 'No personal data found by the pattern detector or the column classification.' : 'The scan has not run for this dataset.'}</div>
              )}
            </section>

            {staged && (
              <section className="card">
                <div className="card-head"><h3>Preview</h3><span className="muted small">first rows · personal-data columns masked by the server</span></div>
                <LoadState loading={preview.loading && !preview.data} error={preview.error} onRetry={preview.reload} label="the preview">
                  {preview.data && (
                    <div className="table-wrap">
                      <table className="table compact">
                        <thead><tr>{preview.data.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                        <tbody>
                          {preview.data.rows.map((r, i) => (
                            <tr key={i}>{preview.data!.columns.map((c) => <td key={c} className="small">{r[c] == null ? <span className="muted">—</span> : String(r[c])}</td>)}</tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </LoadState>
              </section>
            )}

            {confirm === 'import' && (
              <Confirm title="Import this dataset?" confirmLabel="Import" busy={busy} onCancel={() => setConfirm(null)} onConfirm={() => run('import')}>
                <p>All {fmtInt(d.row_count)} rows will be written to <span className="mono">{d.resource}</span> in one transaction. If any row fails its checks, nothing is imported.</p>
                <p className="muted small">Imported rows cannot be removed from this screen.</p>
              </Confirm>
            )}
            {confirm === 'discard' && (
              <Confirm title="Discard this dataset?" confirmLabel="Discard" tone="danger" busy={busy} onCancel={() => setConfirm(null)} onConfirm={() => run('discard')}>
                <p>The staged rows are deleted and the dataset is marked discarded. Its record stays in the registry.</p>
              </Confirm>
            )}
          </>
        )}
      </LoadState>
    </Drawer>
  )
}
