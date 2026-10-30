// Building blocks shared by the Customer Support pages (Task 05). Values shown here come from the server already
// masked by the privacy engine; these components only label them (e.g. "masked · phone"), they never unmask.

import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, Bell, BookOpen, CheckCircle2, Circle, CircleSlash, Database, Download, KeyRound, Layers, PlayCircle, Save, ShieldAlert, ShieldCheck, UserPlus, XCircle, type LucideIcon } from 'lucide-react'
import { useAuth } from '../services/auth'
import { Badge } from './ui'
import { fmtDate, humanize } from './admin'
import { notificationsApi, notificationTarget, type AccessStatus, type AssistStage, type NotificationItem, type Priority, type TaskStatus } from '../services/support'

const STATUS_TONE: Record<TaskStatus, 'green' | 'copper' | 'sage' | 'neutral'> = { new: 'copper', pending: 'neutral', in_progress: 'sage', completed: 'green' }
export const TaskStatusBadge = ({ status }: { status: TaskStatus }) => <Badge tone={STATUS_TONE[status]}>{humanize(status)}</Badge>

const PRIO_TONE: Record<Priority, 'burgundy' | 'copper' | 'sage' | 'neutral'> = { urgent: 'burgundy', high: 'copper', medium: 'sage', low: 'neutral' }
export const PriorityBadge = ({ priority }: { priority: Priority }) => <Badge tone={PRIO_TONE[priority]}>{priority}</Badge>

const ACCESS_TONE: Record<AccessStatus, 'green' | 'copper' | 'burgundy' | 'neutral' | 'sage'> = {
  pending: 'copper', approved: 'green', rejected: 'burgundy', expired: 'neutral', revoked: 'neutral',
}
export const AccessStatusBadge = ({ status }: { status: AccessStatus }) => <Badge tone={ACCESS_TONE[status]}>{status}</Badge>

export const taskRef = (id: number) => `T-${id}`

/** A value as returned by the server, labelled with the masking applied (none = shown in full by policy). */
export function Masked({ value, strategy }: { value: unknown; strategy?: string | null }) {
  if (value === null || value === undefined || value === '') return <span className="muted">—</span>
  const text = typeof value === 'boolean' ? (value ? 'yes' : 'no') : String(value)
  if (!strategy || strategy === 'none') return <span>{text}</span>
  return (
    <span className="masked" title={`Masked by policy (${strategy}) before it left the server`}>
      <span className="mono">{text}</span> <small className="mask-tag">{strategy}</small>
    </span>
  )
}

/** Shown where the policy returned nothing for a value. */
export function Restricted({ reason }: { reason: string | null | undefined }) {
  return (
    <span className="restricted" title="The server returned no value: denied by policy">
      <CircleSlash size={12} /> restricted{reason ? <small className="mono"> · {reason}</small> : null}
    </span>
  )
}

export function remaining(seconds: number): string {
  if (seconds <= 0) return 'expired'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${String(s).padStart(2, '0')} left`
}

/** Counts down locally for display only; the server re-checks expiry on every request. */
export function Countdown({ seconds }: { seconds: number }) {
  const [left, setLeft] = useState(seconds)
  useEffect(() => {
    setLeft(seconds)
    if (seconds <= 0) return
    const t = window.setInterval(() => setLeft((s) => Math.max(0, s - 1)), 1000)
    return () => window.clearInterval(t)
  }, [seconds])
  return <span className="mono small">{remaining(left)}</span>
}

const NOTE_ICON: Record<NotificationItem['category'], LucideIcon> = {
  assignment: UserPlus, case_update: Bell, access_request: KeyRound, access_decision: ShieldCheck,
  access_expired: XCircle, blind_check: CheckCircle2, denied: ShieldAlert,
  query_result: Database, export: Download, inference_risk: AlertTriangle, saved_query: Save, source_down: XCircle,
  fraud_case: ShieldAlert, investigation: PlayCircle, batch: Layers, knowledge: BookOpen, // Task 08
}

/** Persisted notifications; clicking one marks it read and opens its target (which re-checks access). */
export function NotificationList({ items, onChanged, compact }: { items: NotificationItem[]; onChanged?: () => void; compact?: boolean }) {
  const nav = useNavigate()
  const { role } = useAuth()
  if (!items.length) return <div className="state">No notifications yet.</div>
  const open = async (n: NotificationItem) => {
    if (!n.read_at) {
      try {
        await notificationsApi.read(n.id)
      } catch {
        /* the list reload shows the real state */
      }
      onChanged?.()
    }
    const to = notificationTarget(n, role?.id)
    if (to) nav(to)
  }
  return (
    <ul className={`notes-list${compact ? ' compact' : ''}`}>
      {items.map((n) => {
        const Icon = NOTE_ICON[n.category] ?? Bell
        return (
          <li key={n.id} className={n.read_at ? '' : 'unread'}>
            <button className="note-btn" onClick={() => open(n)} aria-label={`${n.read_at ? '' : 'Unread: '}${n.message}`}>
              <Icon size={15} className={['denied', 'access_expired', 'inference_risk', 'source_down'].includes(n.category) ? 'copper' : ''} />
              <span className="grow">
                <span>{n.message}</span>
                <small className="muted"> · {fmtDate(n.created_at)} · {humanize(n.category)}</small>
              </span>
              {!n.read_at && <span className="unread-dot" aria-hidden="true" />}
            </button>
          </li>
        )
      })}
    </ul>
  )
}

const STAGE_ICON = { done: CheckCircle2, skipped: Circle, failed: XCircle, pending: Circle } as const

/** The real stages reported by the server for one AI request (no client-side simulation). */
export function StageList({ stages }: { stages: AssistStage[] }) {
  return (
    <ol className="stages">
      {stages.map((s) => {
        const Icon = STAGE_ICON[s.status]
        return (
          <li key={s.key} className={`stage stage-${s.status}`}>
            <Icon size={14} />
            <div>
              <strong>{s.label}</strong> <small className="muted">· {s.status}</small>
              {s.detail && <div className="small muted">{s.detail}</div>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
