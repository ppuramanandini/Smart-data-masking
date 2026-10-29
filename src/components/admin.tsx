// Building blocks shared by the Admin pages. Reuses the existing design tokens and classes (card, btn,
// badge, table, error, notice); the few new classes live in global.css under "Task 04: Admin".

import { useEffect, useRef, type ReactNode } from 'react'
import { AlertTriangle, Info, Loader2, RefreshCw } from 'lucide-react'
import type { ApiError, ProblemDetail } from '../services/api'
import type { AuditEvent, DatasetStatus } from '../services/admin'
import { Badge } from './ui'

const DATE = new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

/** The API returns naive UTC timestamps; show them as UTC, labelled. */
export function fmtDate(value: string | null | undefined): string {
  if (!value) return '—'
  const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`)
  return Number.isNaN(d.getTime()) ? value : `${DATE.format(d)} UTC`
}

export const fmtInt = (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString('en-IN'))

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}

export const humanize = (s: string) => s.replace(/_/g, ' ')

const STATUS_TONE: Record<DatasetStatus, 'green' | 'copper' | 'burgundy' | 'sage' | 'neutral'> = {
  validated: 'sage',
  imported: 'green',
  import_failed: 'burgundy',
  rejected: 'burgundy',
  discarded: 'neutral',
}

export function DatasetStatusBadge({ status }: { status: DatasetStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{humanize(status)}</Badge>
}

export function OutcomeBadge({ outcome }: { outcome: string }) {
  const tone = outcome === 'success' ? 'green' : outcome === 'denied' ? 'copper' : 'burgundy'
  const label = outcome === 'success' ? 'allowed / ok' : outcome
  return <Badge tone={tone}>{label}</Badge>
}

/** Loading, error and empty states in one place. Children render only when there is data. */
export function LoadState({
  loading, error, empty, onRetry, children, label = 'data',
}: { loading: boolean; error: ApiError | null; empty?: boolean; onRetry?: () => void; children: ReactNode; label?: string }) {
  if (error) return <ErrorBox error={error} onRetry={onRetry} />
  if (loading) {
    return (
      <div className="state" role="status" aria-live="polite">
        <Loader2 size={15} className="spin" /> Loading {label}…
      </div>
    )
  }
  if (empty) return <div className="state">No {label} yet.</div>
  return <>{children}</>
}

const STATUS_HINT: Record<number, string> = {
  0: 'The server could not be reached.',
  401: 'Your session is no longer valid. Sign in again.',
  403: 'Your account is not allowed to do this. The server refused the request.',
  404: 'It no longer exists, or it was never created.',
  409: 'The request conflicts with the current state.',
  413: 'The file is too large.',
  415: 'The file type is not accepted.',
  422: 'The server rejected the input.',
  503: 'The service or database is unavailable. Nothing was changed.',
}

export function problemText(p: ProblemDetail): string {
  const where = [p.row != null ? `Row ${p.row}` : null, p.column ? `column ${p.column}` : null, p.loc?.length ? p.loc.join('.') : null]
    .filter(Boolean)
    .join(', ')
  const what = p.message ?? p.msg ?? (p.code ? humanize(p.code) : 'Invalid')
  return where ? `${where}: ${what}` : what
}

/** Shows the server's message and problem list. Problems hold locations and codes only, never values. */
export function ErrorBox({ error, onRetry, title }: { error: ApiError; onRetry?: () => void; title?: string }) {
  const problems = error.details.errors ?? []
  return (
    <div className="error" role="alert">
      <div className="row gap-sm">
        <AlertTriangle size={14} />
        <strong>{title ?? error.message}</strong>
      </div>
      {title && <div>{error.message}</div>}
      {STATUS_HINT[error.status] && <div className="muted small">{STATUS_HINT[error.status]} <span className="mono">({error.code})</span></div>}
      {problems.length > 0 && (
        <ul className="problems">
          {problems.slice(0, 50).map((p, i) => <li key={i}>{problemText(p)}</li>)}
        </ul>
      )}
      {error.details.errorCount != null && error.details.errorCount > problems.length && (
        <div className="small">…and {error.details.errorCount - problems.length} more problem(s).</div>
      )}
      {onRetry && error.status !== 401 && error.status !== 403 && (
        <button className="btn btn-ghost btn-sm" onClick={onRetry}><RefreshCw size={13} /> Try again</button>
      )}
    </div>
  )
}

export function RefreshButton({ onClick, loading }: { onClick: () => void; loading?: boolean }) {
  return (
    <button className="btn btn-ghost btn-sm" onClick={onClick} disabled={loading} aria-label="Refresh">
      <RefreshCw size={13} className={loading ? 'spin' : ''} /> Refresh
    </button>
  )
}

export function Unavailable({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="unavailable">
      <Info size={14} />
      <div>
        <strong>{title}</strong>
        <div className="muted small">{detail}</div>
      </div>
    </div>
  )
}

/** Modal confirmation for consequential actions. Escape and the Cancel button close it. */
export function Confirm({
  title, children, confirmLabel, tone = 'primary', busy, onConfirm, onCancel,
}: {
  title: string; children: ReactNode; confirmLabel: string; tone?: 'primary' | 'danger'; busy?: boolean
  onConfirm: () => void; onCancel: () => void
}) {
  const ref = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    ref.current?.focus()
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [onCancel])
  return (
    <div className="modal-scrim" onMouseDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <h3 id="confirm-title">{title}</h3>
        <div className="modal-body">{children}</div>
        <div className="row gap-sm modal-actions">
          <button className="btn btn-ghost" onClick={onCancel} disabled={busy}>Cancel</button>
          <button ref={ref} className={`btn btn-primary${tone === 'danger' ? ' danger' : ''}`} onClick={onConfirm} disabled={busy}>
            {busy ? <Loader2 size={14} className="spin" /> : null} {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

/** A panel that slides over the page content (dataset detail, rule editor, ...). */
export function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [onClose])
  return (
    <div className="modal-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={title}>
        <div className="row between drawer-head">
          <h3>{title}</h3>
          <button className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </div>
  )
}

export function Pager({
  offset, limit, hasMore, onChange, count,
}: { offset: number; limit: number; hasMore: boolean; onChange: (offset: number) => void; count: number }) {
  return (
    <div className="pager">
      <span className="muted small">
        {count ? `Showing ${offset + 1}–${offset + count}` : 'Nothing to show'}
      </span>
      <div className="row gap-sm">
        <button className="btn btn-ghost btn-sm" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</button>
        <button className="btn btn-ghost btn-sm" disabled={!hasMore} onClick={() => onChange(offset + limit)}>Next</button>
      </div>
    </div>
  )
}

/** Keyset pagination for audit-style lists (newest first, `before_id`). */
export function KeysetPager({
  cursors, nextCursor, onNewest, onOlder, onNewer, count,
}: { cursors: number[]; nextCursor: number | null; onNewest: () => void; onOlder: () => void; onNewer: () => void; count: number }) {
  return (
    <div className="pager">
      <span className="muted small">Page {cursors.length + 1} · {count} event(s)</span>
      <div className="row gap-sm">
        <button className="btn btn-ghost btn-sm" disabled={!cursors.length} onClick={onNewest}>Newest</button>
        <button className="btn btn-ghost btn-sm" disabled={!cursors.length} onClick={onNewer}>Newer</button>
        <button className="btn btn-ghost btn-sm" disabled={nextCursor == null} onClick={onOlder}>Older</button>
      </div>
    </div>
  )
}

/** Security-relevant events (denials, failures, auth problems) are marked so they stand out. */
const SECURITY_EVENTS = new Set([
  'login_failed', 'login_rate_limited', 'session_invalid', 'access_denied', 'csrf_rejected', 'origin_rejected',
  'session_revoked', 'policy_changed', 'user_created', 'user_updated', 'password_set',
])
export const isSecurityRelevant = (e: AuditEvent) => e.outcome !== 'success' || SECURITY_EVENTS.has(e.event_type)

export function AuditTable({ events, compact }: { events: AuditEvent[]; compact?: boolean }) {
  if (!events.length) return <div className="state">No events match.</div>
  return (
    <div className="table-wrap">
      <table className={`table${compact ? ' compact' : ''}`}>
        <thead>
          <tr>
            <th>When</th><th>Event</th><th>Result</th><th>Actor</th><th>Target / dataset</th>
            {!compact && <th>Reason</th>}
            {!compact && <th>Request</th>}
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} className={isSecurityRelevant(e) ? 'sec' : ''}>
              <td className="nowrap small">{fmtDate(e.occurred_at)}</td>
              <td>
                <span className="mono">{e.event_type}</span>
                {isSecurityRelevant(e) && <span className="sec-tag" title="Security-relevant">security</span>}
              </td>
              <td><OutcomeBadge outcome={e.outcome} /></td>
              <td className="small">{e.actor_user_id != null ? <>#{e.actor_user_id}{e.actor_role ? ` · ${e.actor_role}` : ''}</> : <span className="muted">unknown</span>}</td>
              <td className="small">
                {e.target_user_id != null && <div>user #{e.target_user_id}</div>}
                {e.resource && <div className="mono">{e.resource}{e.operation ? ` · ${e.operation}` : ''}{e.record_id ? ` · #${e.record_id}` : ''}</div>}
                {e.target_user_id == null && !e.resource && <span className="muted">—</span>}
              </td>
              {!compact && <td className="mono small">{e.reason ?? '—'}</td>}
              {!compact && (
                <td className="mono small" title={e.path ?? undefined}>
                  {e.http_method ?? ''} {e.request_id ? e.request_id.slice(0, 12) : '—'}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
