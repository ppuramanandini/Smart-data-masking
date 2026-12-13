import { useEffect, useMemo, useState, type ChangeEvent, type DragEvent } from 'react'
import { FileUp, Upload } from 'lucide-react'
import { ApiError } from '../../services/api'
import { adminApi, DATASET_STATUSES, XLSX_TYPE, type Dataset, type ImportFormat, type Preview } from '../../services/admin'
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

// Task 10: three kinds of upload target, and "Detect automatically" (the server picks one from the file's header row).
// * application tables: validated, staged, imported only after the administrator confirms;
// * the imported source datasets (src_*: the nine B1 tables): validated against that dataset's columns, scanned and
//   STORED in the registry; the imported table is read-only, so they are never imported (409 not_importable);
// * PII review: any other well-formed file, every column kept; never imported either.
export const REVIEW = 'pii_review'
export const AUTO = 'auto'
const REVIEW_LABEL = 'Any other file – PII review'
const REVIEW_READY = 'Validated and scanned for PII review. Every column and row of the file is kept in staging; review the PII summary and the masked preview. It has no target table, so it is never imported: discard it when the review is done.'
const SOURCE_READY = 'Stored successfully. The file was validated against the columns of this imported dataset and scanned for personal data; it is kept in the dataset registry with a masked preview. The imported table itself is not changed, so there is nothing to import: discard it when it is no longer needed.'
const isSource = (resource: string) => resource.startsWith('src_')
const storedOnly = (resource: string) => resource === REVIEW || isSource(resource)

export function targetLabel(resource: string, format: ImportFormat | null | undefined): string {
  if (resource === REVIEW) return 'PII review (any file)'
  if (!isSource(resource)) return resource
  const s = format?.sources?.find((x) => x.resource === resource)
  return `${s ? s.label : resource.slice(4)} (imported dataset)`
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
        sub="Upload CSV or Excel files. Each file is validated and scanned for personal data first, then stored; files for an application table are imported only after you confirm."
        right={
          <div className="row gap-sm">
            <RefreshButton onClick={list.reload} loading={list.loading} />
            <button className="btn btn-primary" onClick={() => setUploading((u) => !u)}><Upload size={15} /> Upload CSV / Excel</button>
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
            <span>Dataset / table</span>
            <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Filter by table">
              <option value="">All datasets</option>
              {(format.data?.sources ?? []).map((s) => <option key={s.resource} value={s.resource}>{s.label} (imported dataset)</option>)}
              {(format.data?.resources ?? []).map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
              <option value={REVIEW}>PII review (any file)</option>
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
                        <td className="small">{targetLabel(d.resource, format.data)}</td>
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
            <div className="state">{term || status || resource ? 'No datasets match these filters.' : 'No datasets uploaded yet. Use “Upload CSV / Excel” to add one.'}</div>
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
  const [resource, setResource] = useState(AUTO)
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [over, setOver] = useState(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const [result, setResult] = useState<{ dataset: Dataset; preview: Preview } | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const spec = format?.resources.find((r) => r.resource === resource)
  const source = format?.sources?.find((s) => s.resource === resource)
  const tooBig = !!file && !!format && file.size > format.max_upload_bytes

  const pick = (f: File | null | undefined) => {
    setFile(f ?? null)
    setResult(null)
    setError(null)
    setPhase('idle')
    if (f && !name) setName(f.name.replace(/\.(csv|xlsx)$/i, '').slice(0, 100))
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
      const safeName = /^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,114}\.([Cc][Ss][Vv]|[Xx][Ll][Ss][Xx])$/.test(file.name) ? file.name : undefined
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
  const target = result ? result.dataset.resource : resource
  const duplicate = error?.code === 'duplicate_upload'
  const mismatch = error?.code === 'validation_failed' && resource !== AUTO && resource !== REVIEW
    && (error.details.errors ?? []).some((p) => p.code === 'unknown_column' || p.code === 'missing_required_column')

  return (
    <section className="card">
      <div className="card-head">
        <h3>Upload a CSV or Excel file</h3>
        <button className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>
      </div>
      {formatError && <ErrorBox error={formatError} title="The import rules could not be loaded." />}
      <div className="form-grid">
        <label className="field">
          <span>Dataset</span>
          <select className="input" value={resource} onChange={(e) => { setResource(e.target.value); setError(null) }} disabled={phase === 'sending'} aria-label="Dataset">
            <option value={AUTO}>Detect automatically from the file's columns (recommended)</option>
            {(format?.sources ?? []).length > 0 && (
              <optgroup label="Imported datasets – stored, never written to the table">
                {format!.sources.map((s) => <option key={s.resource} value={s.resource}>{s.label} ({s.table})</option>)}
              </optgroup>
            )}
            <optgroup label="Application tables – validated, imported after you confirm">
              {(format?.resources ?? [{ resource: 'customers', columns: [] }]).map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
            </optgroup>
            <optgroup label="Other">
              <option value={REVIEW}>{REVIEW_LABEL}</option>
            </optgroup>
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
        <strong>{file ? file.name : 'Choose a CSV or Excel (.xlsx) file or drop it here'}</strong>
        <span className="small">
          {file ? fmtBytes(file.size) : 'CSV (UTF-8, one header row) or an Excel workbook (its first sheet).'}
          {format && ` Limit ${fmtBytes(format.max_upload_bytes)} and ${fmtInt(format.max_rows)} rows.`}
        </span>
        <input className="sr-only" type="file" accept={`.csv,.xlsx,text/csv,${XLSX_TYPE}`} aria-label="CSV or Excel file" onChange={(e: ChangeEvent<HTMLInputElement>) => pick(e.target.files?.[0])} />
      </label>
      {tooBig && <div className="error" role="alert" style={{ marginTop: 10 }}>The file is larger than the server's limit. Split it and upload the parts.</div>}

      {resource === AUTO && (
        <p className="note" style={{ marginTop: 10 }}>
          The server reads the file's header row and stores it as the matching dataset: one of the imported datasets (for example the B1
          customers.csv), an application table, or else a PII review that keeps every column. Tip: upload CSV files directly. Excel turns
          values such as +91-98765… into formulas when it opens a CSV.
        </p>
      )}
      {resource === REVIEW && (
        <p className="note" style={{ marginTop: 10 }}>
          Any well-formed CSV or workbook: every column and row is kept as written, validated as text with the same safety
          rules, scanned for personal data and shown as a masked preview. It cannot be imported into an application table.
        </p>
      )}
      {source && (
        <details className="demo-box">
          <summary>Columns of the imported {source.label} dataset ({source.columns.length}, all expected)</summary>
          <p className="small mono" style={{ marginTop: 8 }}>{source.columns.join(', ')}</p>
          <p className="small muted">The file is validated against these columns, scanned and stored. The imported {source.table} table itself is never changed.</p>
        </details>
      )}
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
          {step(phase === 'sending' ? 'Sending & validating on the server…' : 'Validated & scanned', phase === 'sending' ? 'now' : phase === 'done' ? 'done' : phase === 'failed' && !duplicate ? 'bad' : '')}
          {step(target === AUTO || storedOnly(target) ? 'Stored' : 'Stored · awaiting your import', phase === 'done' ? 'now' : '')}
        </ul>
        <button className="btn btn-primary" onClick={submit} disabled={!file || !name.trim() || tooBig || phase === 'sending'}>
          <Upload size={15} /> {phase === 'sending' ? 'Validating…' : 'Upload and validate'}
        </button>
      </div>

      {duplicate && (
        <div className="ok-box" role="status" style={{ marginTop: 14 }}>
          These rows were already uploaded for this table (dataset #{error.details.refId}): the file is already stored, nothing was added twice.{' '}
          <button className="btn btn-ghost btn-sm" onClick={() => onDone(error.details.refId ?? undefined)}>Open dataset #{error.details.refId}</button>
        </div>
      )}
      {error && !duplicate && (
        <div style={{ marginTop: 14 }}>
          <ErrorBox
            error={error}
            title={error.code === 'validation_failed' ? `Rejected: the file was registered as dataset #${error.details.refId} but nothing was staged.` : undefined}
          />
          {error.code === 'validation_failed' && <p className="note">{RECOVERY.rejected}</p>}
          {mismatch && (
            <p className="note">
              The file's columns do not match <span className="mono">{targetLabel(resource, format)}</span>. Let the server pick the dataset that
              matches the file's columns, or keep every column as a PII review.{' '}
              <button className="btn btn-ghost btn-sm" onClick={() => { setResource(AUTO); setError(null); setPhase('idle') }}>Detect automatically</button>{' '}
              <button className="btn btn-ghost btn-sm" onClick={() => { setResource(REVIEW); setError(null); setPhase('idle') }}>Use {REVIEW_LABEL}</button>
            </p>
          )}
        </div>
      )}
      {result && (
        <div className="ok-box" role="status" style={{ marginTop: 14 }}>
          <strong>Dataset #{result.dataset.id} stored successfully</strong> as {targetLabel(result.dataset.resource, format)}:{' '}
          {fmtInt(result.dataset.row_count)} rows, {result.dataset.column_count} columns, PII scan {result.dataset.pii_scan_status}.{' '}
          {result.dataset.resource === REVIEW
            ? 'Every column was kept and staged for PII review. Open it to see the PII summary and the masked preview.'
            : isSource(result.dataset.resource)
              ? 'It is kept in the dataset registry with its PII summary and a masked preview; the imported table itself is not changed.'
              : `It is not in the ${result.dataset.resource} table yet: open it to review the masked preview, then confirm the import.`}
        </div>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- detail

function DatasetDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const ds = useApi((s) => adminApi.dataset(id, s), `ds-${id}`)
  const format = useApi((s) => adminApi.importFormat(s), 'import-format')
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
  const review = d?.resource === REVIEW
  const stored = !!d && storedOnly(d.resource)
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
              <p className="small">{stored && d.status === 'validated' ? (review ? REVIEW_READY : SOURCE_READY) : RECOVERY[d.status]}</p>
              <dl className="kv" style={{ marginTop: 12 }}>
                <dt>Dataset</dt><dd className="mono">#{d.id}{d.original_filename ? ` · ${d.original_filename}` : ''}</dd>
                <dt>Stored as</dt><dd>{review ? 'PII review only (no target table)' : isSource(d.resource) ? `${targetLabel(d.resource, format.data)} · stored only, never written to the table` : <span className="mono">{d.resource}</span>}</dd>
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
                  {!stored && (
                    <button className="btn btn-primary" onClick={() => setConfirm('import')} disabled={busy || d.pii_scan_status !== 'completed'}>
                      {d.status === 'import_failed' ? 'Retry import' : 'Import into table'}
                    </button>
                  )}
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
                <div className="card-head"><h3>Preview</h3><span className="muted small">{review ? 'first rows · every value masked by the server (no column is classified)' : 'first rows · personal-data columns masked by the server'}</span></div>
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
