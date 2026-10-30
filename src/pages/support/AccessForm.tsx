import { useState } from 'react'
import { KeyRound, Loader2 } from 'lucide-react'
import { ErrorBox, LoadState, humanize } from '../../components/admin'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { supportApi, type AccessRequest, type AccessRequestInput } from '../../services/support'

/** The endpoints the form needs; the support and analyst clients both provide them (Task 06). */
export interface AccessFormClient {
  requestable: (signal?: AbortSignal) => Promise<{ resource: string; fields: string[] }[]>
  requestAccess: (body: AccessRequestInput) => Promise<AccessRequest>
}

const MAX_MINUTES = 30

/** Request temporary access to specific fields of ONE record. Validated here for usability and again on the
 *  server, which grants nothing until two different approvers approve. */
export function AccessRequestForm({
  table: initialTable, recordId: initialRecord, onCreated, onCancel, client = supportApi, showCase = true,
}: { table?: string; recordId?: number | null; onCreated: (r: AccessRequest) => void; onCancel?: () => void; client?: AccessFormClient; showCase?: boolean }) {
  const { data: options, error, loading, reload } = useApi((s) => client.requestable(s), 'requestable')
  const [table, setTable] = useState(initialTable ?? '')
  const current = table || options?.[0]?.resource || ''
  const [record, setRecord] = useState(initialRecord ? String(initialRecord) : '')
  const [fields, setFields] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const [minutes, setMinutes] = useState(MAX_MINUTES)
  const [ticket, setTicket] = useState('')
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [problems, setProblems] = useState<string[]>([])

  const available = options?.find((o) => o.resource === current)?.fields ?? []
  const toggle = (f: string) => setFields((cur) => (cur.includes(f) ? cur.filter((x) => x !== f) : [...cur, f].slice(0, 10)))

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    const p: string[] = []
    const rid = Number(record)
    if (!Number.isInteger(rid) || rid < 1) p.push('Enter the record id.')
    if (!fields.length) p.push('Choose at least one field.')
    if (reason.trim().length < 10) p.push('Give a reason of at least 10 characters.')
    if (!(minutes >= 1 && minutes <= MAX_MINUTES)) p.push(`Duration must be 1–${MAX_MINUTES} minutes.`)
    const tid = ticket.trim() ? Number(ticket) : null
    if (tid !== null && (!Number.isInteger(tid) || tid < 1)) p.push('The related case must be a numeric id.')
    setProblems(p)
    if (p.length) return
    setBusy(true)
    setFail(null)
    try {
      onCreated(await client.requestAccess({ table: current, record_id: rid, fields, reason: reason.trim(), minutes, ticket_id: tid }))
    } catch (err) {
      setFail(err instanceof ApiError ? err : new ApiError(0, 'client_error', 'The request could not be sent.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <LoadState loading={loading} error={error} onRetry={reload} label="requestable datasets">
      <form className="form" onSubmit={submit} aria-label="Request temporary access">
        <div className="form-grid">
          <label><span>Database</span><select disabled value="nishjay_business" aria-label="Database"><option value="nishjay_business">NISHJAY business data (MySQL)</option></select></label>
          <label><span>Table</span>
            <select value={current} onChange={(e) => { setTable(e.target.value); setFields([]) }} aria-label="Table">
              {options?.map((o) => <option key={o.resource} value={o.resource}>{humanize(o.resource)}</option>)}
            </select>
          </label>
          <label><span>Record id</span><input className="input" inputMode="numeric" value={record} onChange={(e) => setRecord(e.target.value)} aria-label="Record id" /></label>
          <label><span>Duration (minutes, max {MAX_MINUTES})</span><input className="input" type="number" min={1} max={MAX_MINUTES} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="Duration in minutes" /></label>
          {showCase && <label><span>Related case id (optional)</span><input className="input" inputMode="numeric" value={ticket} onChange={(e) => setTicket(e.target.value)} aria-label="Related case id" /></label>}
        </div>
        <fieldset className="field-picks">
          <legend>Fields requested</legend>
          {available.map((f) => (
            <label key={f} className="check"><input type="checkbox" checked={fields.includes(f)} onChange={() => toggle(f)} /> <span className="mono small">{f}</span></label>
          ))}
        </fieldset>
        <label className="block"><span>Reason for access</span>
          <textarea className="input" rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason for access"
            placeholder="Why you need these values (identifiers you type here are replaced before storage)." />
        </label>
        {problems.length > 0 && <ul className="problems" role="alert">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
        {fail && <ErrorBox error={fail} />}
        <p className="note small">Access starts only after two different approvers approve, lasts at most {MAX_MINUTES} minutes, covers only this record and these fields, and is checked by the server on every request.</p>
        <div className="row gap-sm">
          {onCancel && <button type="button" className="btn btn-ghost" onClick={onCancel}>Cancel</button>}
          <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? <Loader2 size={14} className="spin" /> : <KeyRound size={14} />} Submit request</button>
        </div>
      </form>
    </LoadState>
  )
}
