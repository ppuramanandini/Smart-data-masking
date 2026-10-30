import { useState } from 'react'
import { Check, X } from 'lucide-react'
import { Page, PageHeader } from '../../components/ui'
import { Confirm, ErrorBox, LoadState, Pager, RefreshButton, fmtDate, humanize } from '../../components/admin'
import { AccessStatusBadge, Countdown } from '../../components/support'
import { useAuth } from '../../services/auth'
import { ApiError } from '../../services/api'
import { useApi } from '../../services/useApi'
import { approvalsApi, type AccessRequest, type AccessStatus } from '../../services/support'

const STATUSES: ('' | AccessStatus)[] = ['pending', 'approved', 'rejected', 'expired', 'revoked', '']

// Task 05: the approver side of dual-approval temporary access. The server enforces every rule (two different
// approvers, never the requester, any rejection ends it, at most 30 minutes); this page only offers the actions.
export default function Approvals() {
  const { user } = useAuth()
  const [status, setStatus] = useState<'' | AccessStatus>('pending')
  const [offset, setOffset] = useState(0)
  const list = useApi((s) => approvalsApi.list({ status: status || undefined, limit: 20, offset }, s), `approvals-${status}-${offset}`)
  const [act, setAct] = useState<{ r: AccessRequest; kind: 'approve' | 'reject' | 'revoke' } | null>(null)
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<ApiError | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const run = async () => {
    if (!act || busy) return
    setBusy(true); setFail(null)
    try {
      const out = act.kind === 'revoke' ? await approvalsApi.revoke(act.r.id) : await approvalsApi.decide(act.r.id, act.kind, comment.trim())
      setNotice(`Request #${out.id}: ${out.status}${out.status === 'pending' ? ` (${out.approvals} of 2 approvals)` : ''}.`)
      setAct(null); setComment('')
      list.reload()
    } catch (e) {
      setFail(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The decision could not be recorded.'))
      setAct(null)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Page>
      <PageHeader eyebrow="Privacy control · Administrator" title="Access Approvals"
        sub="Temporary access requests from support agents. Two different approvers must approve; neither may be the requester. Access lasts at most 30 minutes."
        right={<RefreshButton onClick={list.reload} loading={list.loading} />} />
      {notice && <div className="ok-box" role="status" style={{ marginBottom: 14 }}>{notice}</div>}
      {fail && <ErrorBox error={fail} />}
      <section className="card">
        <div className="toolbar">
          <label className="field-inline"><span>Status</span>
            <select value={status} onChange={(e) => { setStatus(e.target.value as AccessStatus | ''); setOffset(0) }} aria-label="Status">
              {STATUSES.map((s) => <option key={s} value={s}>{s || 'all'}</option>)}
            </select>
          </label>
        </div>
        <LoadState loading={list.loading && !list.data} error={list.error} onRetry={list.reload} empty={!!list.data && !list.data.items.length} label="requests">
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Request</th><th>Requester</th><th>Record and fields</th><th>Reason</th><th>Approvals</th><th>Status</th><th>Actions</th></tr></thead>
              <tbody>
                {list.data?.items.map((r) => {
                  const decidedByMe = r.approver1_user_id === user?.id || r.approver2_user_id === user?.id
                  return (
                    <tr key={r.id}>
                      <td className="mono">#{r.id}<div className="muted small">{fmtDate(r.requested_at)}</div></td>
                      <td className="small">{r.requester_name}<div className="mono muted">{r.requester_email}</div></td>
                      <td className="small"><span className="mono">{humanize(r.resource)} #{r.record_id}</span><div className="mono">{r.fields.join(', ')}</div><div className="muted">{r.requested_minutes} min</div></td>
                      <td className="small">{r.reason}</td>
                      <td className="small">{r.approvals} of 2{r.approver1_user_id && <div className="muted">#{r.approver1_user_id}: {r.approver1_decision}</div>}{r.approver2_user_id && <div className="muted">#{r.approver2_user_id}: {r.approver2_decision}</div>}</td>
                      <td><AccessStatusBadge status={r.status} />{r.active && <div><Countdown seconds={r.seconds_remaining} /></div>}</td>
                      <td>
                        <div className="row gap-sm wrap">
                          {r.status === 'pending' && (
                            <>
                              <button className="btn btn-primary btn-sm" disabled={decidedByMe} title={decidedByMe ? 'You already decided; a different approver is needed' : undefined} onClick={() => setAct({ r, kind: 'approve' })}><Check size={13} /> Approve</button>
                              <button className="btn btn-ghost btn-sm" disabled={decidedByMe} onClick={() => setAct({ r, kind: 'reject' })}><X size={13} /> Reject</button>
                            </>
                          )}
                          {(r.active || r.status === 'pending') && <button className="btn btn-ghost btn-sm" onClick={() => setAct({ r, kind: 'revoke' })}>Revoke</button>}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {list.data && <Pager offset={offset} limit={20} hasMore={list.data.has_more} count={list.data.items.length} onChange={setOffset} />}
        </LoadState>
      </section>
      {act && (
        <Confirm title={`${act.kind === 'approve' ? 'Approve' : act.kind === 'reject' ? 'Reject' : 'Revoke'} request #${act.r.id}?`}
          confirmLabel={act.kind === 'approve' ? 'Approve' : act.kind === 'reject' ? 'Reject' : 'Revoke'} tone={act.kind === 'approve' ? 'primary' : 'danger'}
          busy={busy} onCancel={() => setAct(null)} onConfirm={run}>
          <p className="small">{humanize(act.r.resource)} #{act.r.record_id} · {act.r.fields.join(', ')} · {act.r.requested_minutes} minutes.</p>
          {act.kind === 'approve' && <p className="small muted">{act.r.approvals === 0 ? 'This is the first approval; a second, different approver is still required.' : 'This is the second approval: access starts now and ends after the approved duration.'}</p>}
          {act.kind !== 'revoke' && (
            <label className="block"><span className="small">Comment (optional)</span>
              <input className="input" maxLength={255} value={comment} onChange={(e) => setComment(e.target.value)} aria-label="Decision comment" />
            </label>
          )}
        </Confirm>
      )}
    </Page>
  )
}
