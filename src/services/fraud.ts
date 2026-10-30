// Typed client for the Fraud Investigator workspace (/api/v1/fraud), the Knowledge Base (/api/v1/knowledge) and the
// administrator's fraud oversight (/api/v1/admin/fraud-cases), backend Task 08. Every call goes through `api()`
// (credentialed, CSRF header on writes). The server decides eligibility, runs investigations and masks every value;
// the browser only displays persisted state and subscribes to persisted events (Server-Sent Events).

import { API_BASE, api, type Query } from './api'
import type { Page } from './admin'
import type { AccessRequest, AccessRequestInput, ActivityItem, AssistResult, AssistantStatus, RecordDetail, Source } from './support'

export type CaseStatus = 'open' | 'queued' | 'running' | 'awaiting_evidence' | 'human_review' | 'escalated' | 'agent_resolved' | 'failed' | 'closed'
export type Priority = 'critical' | 'high' | 'medium' | 'low'
export type EligibilityLabel = 'agent_executable' | 'human_required' | 'awaiting_evidence' | 'blocked'
export type Category = 'high_value' | 'velocity' | 'geo_anomaly' | 'new_device' | 'merchant_risk' | 'card_testing'
export type ExecutionStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type Outcome = 'agent_resolved' | 'human_review' | 'awaiting_evidence' | 'escalated' | 'failed'

export interface Eligibility { label: EligibilityLabel; reason: string; explanation: string }

export interface FraudCase {
  id: number
  case_ref: string
  title: string
  priority: Priority
  status: CaseStatus
  assigned_to_user_id: number | null
  assignee_name: string | null
  retry_count: number
  created_at: string
  updated_at: string
  fraud_alert_id: number
  customer_id: number
  transaction_id: number | null
  alert_ref: string | null
  category: Category | null
  customer_ref: string | null
  txn_ref: string | null
  evidence_restricted: boolean
  eligibility: Eligibility
  latest_execution: { id: number; status: ExecutionStatus; outcome: Outcome | null; current_step: string | null; finished_at: string | null } | null
}

export interface CasePage extends Page<FraudCase> {
  total: number
  eligibility_counts: Partial<Record<EligibilityLabel, number>>
  masked_evidence_fields: string[]
}

export interface TimelineEvent { id: number; occurred_at: string; actor_user_id: number | null; actor_name: string | null; kind: string; from_status: string | null; to_status: string | null; execution_id: number | null; detail: string | null }
export interface Resolution { id: number; kind: 'agent' | 'human'; outcome: string; summary: string; policy_refs: { document_id: number; title: string; version: number; ordinal: number; page: number | null }[]; execution_id: number | null; decided_by_user_id?: number | null; created_at: string }

export interface CaseDetail extends FraudCase {
  alert: Record<string, unknown> | null
  transaction: Record<string, unknown> | null
  timeline: TimelineEvent[]
  executions: { id: number; status: ExecutionStatus; outcome: Outcome | null; workflow_version: string; attempt: number; batch_id: number | null; queued_at: string; started_at: string | null; finished_at: string | null; error_code: string | null }[]
  resolutions: Resolution[]
  masked_evidence_fields: string[]
  can_execute: boolean
  can_decide: boolean
  can_claim: boolean
}

export interface ExecEvent { id: number; seq: number; event_type: string; step: string | null; message: string; data: Record<string, unknown> | null; created_at: string }
export interface CheckRow { check_key: string; name: string; rule_version: string; mandatory: boolean; result: 'pass' | 'flag' | 'not_applicable' | 'evidence_unavailable'; severity: Priority; explanation: string; evidence_refs: string[]; created_at: string }
export interface Citation { chunk_id?: number; document_id: number; title: string; version: number; category?: string; ordinal: number; page: number | null; section: string | null; score: number; flagged?: boolean }
export interface Evaluation {
  outcome: Outcome
  risk_score: number
  risk_score_method: string
  coverage: { determined: number; total: number }
  reasons: string[]
  questions: string[]
  auto_resolution_conditions: Record<string, boolean>
  human_approval_required: boolean
}

export interface Execution {
  id: number
  case_id: number
  batch_id: number | null
  requested_by_user_id: number
  workflow_version: string
  status: ExecutionStatus
  outcome: Outcome | null
  prior_status: string
  current_step: string | null
  attempt: number
  cancel_requested: boolean
  queued_at: string
  started_at: string | null
  heartbeat_at: string | null
  deadline_at: string | null
  finished_at: string | null
  error_code: string | null
  result: { evaluation?: Evaluation; citations?: Citation[]; evidence_refs?: string[]; evidence_missing?: string[]; summary?: string; error?: string } | null
  case_ref: string
  case_title: string
  case_status: CaseStatus
  checks: CheckRow[]
  events: ExecEvent[]
  resolution: Resolution | null
  duration_ms: number | null
  retry_permitted: boolean
  replayed?: boolean
}

export interface BatchPlan {
  selected: number
  eligible: number
  skipped: number
  blocked: number
  human_required: number
  awaiting_evidence: number
  order: { position: number; case_id: number; case_ref: string; priority: Priority }[]
  excluded: { case_id: number; case_ref: string | null; priority?: Priority; label: EligibilityLabel; reason: string; explanation: string }[]
}

export interface BatchItem {
  id: number
  case_id: number
  position: number
  status: 'pending' | 'running' | 'done' | 'skipped' | 'cancelled'
  skip_reason: string | null
  execution_id: number | null
  case_ref: string
  priority: Priority
  case_status: CaseStatus
  execution_status: ExecutionStatus | null
  outcome: Outcome | null
  current_step: string | null
  started_at: string | null
  finished_at: string | null
  duration_ms: number | null
  risk_score: number | null
  coverage: string | null
}

export interface Batch {
  id: number
  status: 'running' | 'paused' | 'completed' | 'cancelled'
  requested_by_user_id: number
  total_selected: number
  eligible_count: number
  skipped_count: number
  pause_requested: boolean
  cancel_requested: boolean
  created_at: string
  updated_at: string
  finished_at: string | null
  items: BatchItem[]
  summary: Record<'selected' | 'executed' | 'agent_resolved' | 'human_review' | 'awaiting_evidence' | 'escalated' | 'failed' | 'blocked' | 'skipped' | 'cancelled', number>
  completed: number
  remaining: number
  current: BatchItem | null
  elapsed_ms?: number
  progress: number
  replayed?: boolean
}

export interface ChartPoint { label: string; value: number | null; suppressed: boolean }
export interface FraudOverview {
  kpis: { open_cases: number; critical_alerts: number; in_progress: number; awaiting_review: number; agent_resolved: number; escalated: number; awaiting_evidence: number; closed: number }
  min_group_size: number
  alert_trend: ChartPoint[]
  by_severity: ChartPoint[]
  by_category: ChartPoint[]
  outcomes: { label: string; value: number }[]
  executions: { date: string; succeeded: number; failed: number; human_review: number }[]
  recent: FraudCase[]
}

export type KbCategory = 'fraud_policy' | 'investigation_sop' | 'card_transaction_policy' | 'escalation_guideline' | 'risk_procedure' | 'other'
export type KbStatus = 'uploaded' | 'validating' | 'processing' | 'indexed' | 'failed' | 'archived'
export interface KbDocument {
  id: number
  doc_key: string
  version: number
  title: string
  category: KbCategory
  status: KbStatus
  filename: string
  extension: string
  mime_type: string
  size_bytes: number
  sha256: string
  page_count: number | null
  chunk_count: number
  pii_redactions: number
  injection_flags: number
  allowed_roles: string[]
  error_code: string | null
  processing_attempts: number
  embedding_model: string | null
  uploaded_by_user_id: number
  indexed_at: string | null
  archived_at: string | null
  created_at: string
  updated_at: string
}
export interface KbPage extends Page<KbDocument> { status_counts: Partial<Record<KbStatus, number>> }
export interface KbDetail {
  document: KbDocument
  chunks: { ordinal: number; page: number | null; section: string | null; text: string; token_count: number; flagged: boolean }[]
  versions: { id: number; version: number; status: KbStatus; created_at: string }[]
  history: { id: number; occurred_at: string; actor_user_id: number | null; actor_role: string | null; operation: string | null; outcome: string; reason: string | null }[]
}
export interface KbHit extends Citation { text: string }
export interface KbSearch { hits: KbHit[]; searched_passages: number; model: string; min_matched_words: number }

export type FraudAssistMode = 'explain_ticket' | 'summarize_evidence' | 'explain_check' | 'policy' | 'human_review' | 'summarize_history' | 'explain_resolution' | 'next_step'
export interface FraudAssistResult extends Omit<AssistResult, 'mode'> {
  // sources: null when the mode does not consult the Knowledge Base
  mode: FraudAssistMode
  sources: { document_id: number; title: string; version: number; ordinal: number; page: number | null; section: string | null; score: number }[] | null; case_id: number | null }

export interface FraudAccessInput extends AccessRequestInput { fraud_case_id?: number | null; purpose?: string | null }

const F = '/fraud'
const K = '/knowledge'

export const fraudApi = {
  overview: (signal?: AbortSignal) => api<FraudOverview>(`${F}/overview`, { signal }),
  cases: (query: Query, signal?: AbortSignal) => api<CasePage>(`${F}/cases`, { query, signal }),
  case: (id: number, signal?: AbortSignal) => api<CaseDetail>(`${F}/cases/${id}`, { signal }),
  claim: (id: number) => api<CaseDetail>(`${F}/cases/${id}/claim`, { method: 'POST' }),
  decide: (id: number, decision: 'confirmed_fraud' | 'false_positive', note: string) => api<CaseDetail>(`${F}/cases/${id}/decision`, { method: 'POST', body: { decision, note } }),
  execute: (id: number, idempotencyKey: string) => api<Execution>(`${F}/cases/${id}/execute`, { method: 'POST', body: { idempotency_key: idempotencyKey } }),
  execution: (id: number, signal?: AbortSignal) => api<Execution>(`${F}/executions/${id}`, { signal }),
  cancel: (id: number) => api<Execution>(`${F}/executions/${id}/cancel`, { method: 'POST' }),
  validateBatch: (caseIds: number[]) => api<BatchPlan>(`${F}/batches/validate`, { method: 'POST', body: { case_ids: caseIds } }),
  startBatch: (caseIds: number[], idempotencyKey: string) => api<Batch>(`${F}/batches`, { method: 'POST', body: { case_ids: caseIds, idempotency_key: idempotencyKey } }),
  batches: (signal?: AbortSignal) => api<Omit<Batch, 'items' | 'summary' | 'current'>[]>(`${F}/batches`, { signal }),
  batch: (id: number, signal?: AbortSignal) => api<Batch>(`${F}/batches/${id}`, { signal }),
  controlBatch: (id: number, action: 'pause' | 'resume' | 'cancel') => api<Batch>(`${F}/batches/${id}/control`, { method: 'POST', body: { action } }),
  sources: (signal?: AbortSignal) => api<Source[]>(`${F}/sources`, { signal }),
  records: (query: Query, signal?: AbortSignal) => api<{ source: string; table: string; columns: string[]; strategies: Record<string, string>; items: Record<string, unknown>[]; limit: number; offset: number; has_more: boolean }>(`${F}/records`, { query, signal }),
  record: (source: string, table: string, id: number, caseId?: number | null, signal?: AbortSignal) =>
    api<RecordDetail & { related: Record<string, { items: Record<string, unknown>[]; strategies?: Record<string, string>; restricted_reason: string | null }> }>(`${F}/records/${source}/${table}/${id}`, { query: { case_id: caseId ?? undefined }, signal }),
  masking: (table: string, signal?: AbortSignal) => api<{ table: string; fields: (import('./support').FieldExplanation & { query_permitted: boolean; filter_permitted: boolean; aggregate_permitted: boolean; export_permitted: boolean; export_strategy: string | null; example: string | null; policy_updated_at: string | null })[]; example_note: string }>(`${F}/masking/${table}`, { signal }),
  requestable: (signal?: AbortSignal) => api<{ resource: string; fields: string[] }[]>(`${F}/access-requests/requestable`, { signal }),
  accessRequests: (query: Query, signal?: AbortSignal) => api<Page<AccessRequest>>(`${F}/access-requests`, { query, signal }),
  requestAccess: (body: FraudAccessInput) => api<AccessRequest>(`${F}/access-requests`, { method: 'POST', body: { source: 'nishjay_business', ...body } }),
  withdraw: (id: number) => api<AccessRequest>(`${F}/access-requests/${id}/revoke`, { method: 'POST' }),
  assistantStatus: (signal?: AbortSignal) => api<AssistantStatus>(`${F}/assistant/status`, { signal }),
  assist: (body: { mode: FraudAssistMode; prompt: string; case_id?: number | null }) => api<FraudAssistResult>(`${F}/assistant`, { method: 'POST', body }),
  activity: (query: Query, signal?: AbortSignal) => api<{ items: ActivityItem[]; next_before_id: number | null }>(`${F}/activity`, { query, signal }),
}

export const knowledgeApi = {
  list: (query: Query, signal?: AbortSignal) => api<KbPage>(K, { query, signal }),
  get: (id: number, signal?: AbortSignal) => api<KbDetail>(`${K}/${id}`, { signal }),
  upload: (file: File, category: KbCategory, title?: string, roles?: string[]) =>
    api<{ filename: string; error: string | null; document: KbDocument }>(K, {
      method: 'POST', raw: file, contentType: 'application/octet-stream',
      query: { filename: file.name, category, title: title || undefined, roles: roles?.length ? roles.join(',') : undefined },
    }),
  reprocess: (id: number) => api<KbDetail>(`${K}/${id}/reprocess`, { method: 'POST' }),
  archive: (id: number) => api<KbDetail>(`${K}/${id}/archive`, { method: 'POST' }),
  search: (query: string, k = 5) => api<KbSearch>(`${K}/search`, { method: 'POST', body: { query, k } }),
}

export const fraudAdminApi = {
  cases: (query: Query, signal?: AbortSignal) => api<CasePage>('/admin/fraud-cases', { query, signal }),
  investigators: (signal?: AbortSignal) => api<{ id: number; full_name: string; email: string }[]>('/admin/fraud-cases/investigators', { signal }),
  create: (confirm: boolean, assign: 'none' | 'round_robin') => api<{ would_create: number; created: number; investigators: number; case_ids: number[] }>('/admin/fraud-cases', { method: 'POST', body: { confirm, assign } }),
  update: (id: number, body: { assigned_to_user_id?: number; unassign?: boolean; priority?: Priority }) => api<CaseDetail>(`/admin/fraud-cases/${id}`, { method: 'PATCH', body }),
}

/** A fresh idempotency key for one user action (retries of the SAME action reuse it). */
export const newKey = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

/**
 * Subscribe to a persisted server event stream (Server-Sent Events). The browser executes nothing: it shows what the
 * backend recorded. EventSource reconnects by itself and resumes with Last-Event-ID; `onEnd` fires on the server's
 * `end` event. Returns an unsubscribe function. Falls back to nothing when EventSource is unavailable (tests poll).
 */
export function subscribe(path: string, handlers: { onEvent?: (type: string, data: unknown, id: string) => void; onEnd?: () => void; onError?: () => void }, types: string[]): () => void {
  if (typeof EventSource === 'undefined') return () => {}
  const es = new EventSource(`${API_BASE}${path}`, { withCredentials: true })
  const listener = (type: string) => (e: MessageEvent) => {
    let data: unknown = null
    try { data = JSON.parse(e.data) } catch { data = null }
    handlers.onEvent?.(type, data, e.lastEventId)
  }
  const bound = types.map((t) => [t, listener(t)] as const)
  bound.forEach(([t, fn]) => es.addEventListener(t, fn as EventListener))
  es.addEventListener('end', () => { handlers.onEnd?.(); es.close() })
  es.addEventListener('error', () => { handlers.onError?.() })
  return () => { bound.forEach(([t, fn]) => es.removeEventListener(t, fn as EventListener)); es.close() }
}

export const EXECUTION_EVENTS = [
  'execution.queued', 'execution.started', 'evidence.loading', 'evidence.loaded', 'knowledge.retrieval.started', 'knowledge.retrieval.completed',
  'check.started', 'check.completed', 'evaluation.started', 'evaluation.completed', 'human_review.required', 'ticket.updated',
  'execution.completed', 'execution.failed', 'execution.cancelled', 'execution.cancel_requested',
]
