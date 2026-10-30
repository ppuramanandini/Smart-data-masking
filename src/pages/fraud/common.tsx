// Small presentational pieces shared by the Fraud Investigator pages (Task 08). Labels only: every state shown comes
// from the server (case status, eligibility, execution status, outcomes).

import { Badge } from '../../components/ui'
import { humanize } from '../../components/admin'
import type { CaseStatus, Eligibility, ExecutionStatus, Outcome, Priority } from '../../services/fraud'

type Tone = 'neutral' | 'green' | 'copper' | 'burgundy' | 'sage'
const STATUS_TONE: Record<CaseStatus, Tone> = {
  open: 'neutral', queued: 'sage', running: 'sage', awaiting_evidence: 'copper', human_review: 'copper', escalated: 'burgundy',
  agent_resolved: 'green', failed: 'burgundy', closed: 'green',
}
const PRIO_TONE: Record<Priority, Tone> = { critical: 'burgundy', high: 'copper', medium: 'sage', low: 'neutral' }
const ELIG: Record<string, [string, Tone]> = {
  agent_executable: ['Agent Executable', 'green'], human_required: ['Human Required', 'copper'],
  awaiting_evidence: ['Awaiting Evidence', 'sage'], blocked: ['Blocked', 'neutral'],
}
const OUTCOME_TONE: Record<string, Tone> = { agent_resolved: 'green', human_review: 'copper', awaiting_evidence: 'sage', escalated: 'burgundy', failed: 'burgundy' }

export const CaseStatusBadge = ({ s }: { s: CaseStatus }) => <Badge tone={STATUS_TONE[s] ?? 'neutral'}>{humanize(s)}</Badge>
export const PriorityTag = ({ p }: { p: Priority }) => <Badge tone={PRIO_TONE[p]}>{p}</Badge>
export const EligibilityBadge = ({ e }: { e: Eligibility }) => (
  <span title={e.explanation}><Badge tone={ELIG[e.label]?.[1] ?? 'neutral'}>{ELIG[e.label]?.[0] ?? e.label}</Badge></span>
)
export const OutcomeBadge = ({ o, status }: { o: Outcome | null; status?: ExecutionStatus | null }) =>
  o ? <Badge tone={OUTCOME_TONE[o] ?? 'neutral'}>{humanize(o)}</Badge> : status ? <Badge tone="sage">{status}</Badge> : <span className="muted">—</span>
export const ELIGIBILITY_LABELS = ELIG

export function duration(ms: number | null | undefined): string {
  if (ms == null) return '—'
  if (ms < 1000) return `${ms} ms`
  const s = Math.round(ms / 100) / 10
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`
}

export const CATEGORIES: [string, string][] = [
  ['', 'all categories'], ['high_value', 'High value'], ['velocity', 'Velocity'], ['card_testing', 'Card testing'],
  ['merchant_risk', 'Merchant risk'], ['geo_anomaly', 'Geo anomaly'], ['new_device', 'New device'],
]
export const STATUSES: CaseStatus[] = ['open', 'queued', 'running', 'awaiting_evidence', 'human_review', 'escalated', 'agent_resolved', 'failed', 'closed']
