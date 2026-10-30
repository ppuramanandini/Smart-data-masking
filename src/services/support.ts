// Typed client for the Customer Support workspace API (/api/v1/support, /api/v1/notifications, backend Task 05)
// and the two Admin endpoints it depends on (assignments, temporary-access approvals). Every call goes through
// `api()`: credentialed, CSRF header on writes. Nothing here decides access or masks data — the server returns
// values already masked by the privacy engine, and refuses what the session's role may not do.

import { api, type Query } from './api'
import type { Page } from './admin'

// ---------------------------------------------------------------- tasks

export type TaskType = 'call' | 'email' | 'follow_up' | 'case'
export type TaskStatus = 'new' | 'pending' | 'in_progress' | 'completed'
export type Priority = 'low' | 'medium' | 'high' | 'urgent'
export type TaskFilter = 'all' | 'call' | 'email' | 'follow_up' | 'new' | 'completed'
export type TaskSort = 'due' | 'priority' | 'updated'

/** Masked customer values (as returned by the server) and the strategy applied to each. */
export interface CustomerCard {
  ref: string | null
  name: string | null
  phone: string | null
  email: string | null
  strategies: Record<string, string>
}

export interface Task {
  id: number
  customer_id: number
  customer: CustomerCard | null
  customer_restricted_reason: string | null
  ticket_id: number | null
  parent_task_id: number | null
  task_type: TaskType
  status: TaskStatus
  priority: Priority
  title: string
  due_at: string
  completed_at: string | null
  created_at: string
  updated_at: string
  note_count: number
}

export interface Note {
  id: number
  created_at: string
  task_id: number | null
  by_me: boolean
  author_user_id: number | null
  text: string | null
  text_restricted_reason: string | null
}

export interface TaskDetail extends Task {
  ticket: Record<string, unknown> | null
  ticket_restricted_reason: string | null
  notes: Note[]
}

export interface NotificationItem {
  id: number
  category: 'assignment' | 'case_update' | 'access_request' | 'access_decision' | 'access_expired' | 'blind_check' | 'denied'
    | 'query_result' | 'export' | 'inference_risk' | 'saved_query' | 'source_down' // Task 06 (analyst)
    | 'fraud_case' | 'investigation' | 'batch' | 'knowledge' // Task 08 (fraud investigator)
  message: string
  link_type: 'none' | 'task' | 'customer' | 'access_request' | 'query_run' | 'saved_query' | 'fraud_case' | 'execution' | 'batch' | 'document'
  link_id: number | null
  created_at: string
  read_at: string | null
}

export interface SupportOverview {
  metrics: { assigned_today: number; follow_ups_pending: number; new_cases: number; open_tasks: number; overdue: number; access_requests: number }
  queue: Task[]
  notifications: NotificationItem[]
  unread_count: number
  as_of: string
  day_start: string
}

export interface ActivityItem {
  id: number
  occurred_at: string
  event_type: string
  outcome: 'success' | 'denied' | 'failure'
  resource: string | null
  operation: string | null
  record_id: string | null
  reason: string | null
  request_id: string | null
}

// ---------------------------------------------------------------- records

export interface Column {
  field: string
  kind: string
  sensitivity: string | null
  allowed: boolean
  strategy: string | null
  searchable: boolean
}

export interface SourceTable {
  name: string
  label: string
  columns: Column[]
  visible_columns: number
}

export interface Source {
  id: string
  label: string
  description: string
  synthetic: boolean
  tables: SourceTable[]
}

export interface RecordPage {
  source: string
  table: string
  columns: string[]
  strategies: Record<string, string>
  items: Record<string, unknown>[]
  limit: number
  offset: number
  has_more: boolean
}

export interface FieldExplanation {
  field: string
  kind: string
  sensitivity: string | null
  allowed: boolean
  strategy: string | null
  reveal_first: number | null
  reveal_last: number | null
  reason: string
  rule_id: number | null
  explanation: string
  classification: string
  searchable: boolean
}

export interface Related {
  items: Record<string, unknown>[]
  strategies?: Record<string, string>
  restricted_reason: string | null
}

export interface RecordDetail {
  source: string
  table: string
  record_id: number
  item: Record<string, unknown>
  strategies: Record<string, string>
  fields: FieldExplanation[]
  granted: Record<string, unknown>
  grants: { id: number; fields: string[]; expires_at: string }[]
  related: { cases?: Related; notes?: Related }
  customer_id: number | null
  assigned_to_me: boolean
}

// ---------------------------------------------------------------- blind checks & temporary access

export interface BlindRule {
  id: string
  version: number
  name: string
  description: string
  resource: string
  input: 'digits4' | 'email' | null
  input_label: string | null
}

export interface BlindResult {
  rule_id: string
  rule_name: string
  rule_version: number
  customer_id: number
  result: boolean | null
  status: 'completed' | 'not_evaluable'
  reason_code: string
  executed_at: string
  audit_event_id: number
}

export type AccessStatus = 'pending' | 'approved' | 'rejected' | 'expired' | 'revoked'

export interface AccessRequest {
  id: number
  requester_user_id: number
  resource: string
  record_id: number
  fields: string[]
  reason: string
  ticket_id: number | null
  requested_minutes: number
  status: AccessStatus
  requested_at: string
  approver1_user_id: number | null
  approver1_decision: 'approve' | 'reject' | null
  approver1_at: string | null
  approver2_user_id: number | null
  approver2_decision: 'approve' | 'reject' | null
  approver2_at: string | null
  decision_reason: string | null
  granted_at: string | null
  expires_at: string | null
  revoked_at: string | null
  revoked_by_user_id: number | null
  approvals: number
  active: boolean
  seconds_remaining: number
  requester_email?: string | null
  requester_name?: string | null
}

export interface AccessRequestInput {
  table: string
  record_id: number
  fields: string[]
  reason: string
  minutes: number
  ticket_id?: number | null
}

// ---------------------------------------------------------------- AI assistant

export type AssistMode = 'explain' | 'analyze' | 'draft_email'

export interface AssistStage {
  key: 'detect' | 'tokenize' | 'model' | 'validate' | 'restore' | 'ready'
  label: string
  status: 'done' | 'skipped' | 'failed' | 'pending'
  detail: string
}

export interface AssistResult {
  mode: AssistMode
  status: 'completed' | 'model_unavailable' | 'blocked' | 'failed'
  stages: AssistStage[]
  sanitized_prompt: string | null
  output: string | null
  engine: string | null
  detections: Record<string, number>
  warnings: string[]
  created_at: string
  sent: boolean
}

export interface AssistantStatus {
  model_configured: boolean
  model: string | null
  detector: string
  email_service: string | null
}

// ---------------------------------------------------------------- admin side (assignments, approvals)

export interface AdminTask {
  id: number
  customer_id: number
  assigned_to_user_id: number
  ticket_id: number | null
  task_type: TaskType
  status: TaskStatus
  priority: Priority
  title: string
  due_at: string
  completed_at: string | null
  created_at: string
}

export interface AssignInput {
  assignee_user_id: number
  customer_id: number
  task_type: TaskType
  priority: Priority
  title: string
  due_at: string
  ticket_id?: number | null
}

const S = '/support'

export const supportApi = {
  overview: (signal?: AbortSignal) => api<SupportOverview>(`${S}/overview`, { signal }),
  tasks: (query: Query, signal?: AbortSignal) => api<Page<Task>>(`${S}/tasks`, { query, signal }),
  task: (id: number, signal?: AbortSignal) => api<TaskDetail>(`${S}/tasks/${id}`, { signal }),
  addNote: (id: number, text: string) => api<{ id: number; task_id: number; created_at: string }>(`${S}/tasks/${id}/notes`, { method: 'POST', body: { text } }),
  setStatus: (id: number, status: 'pending' | 'in_progress') => api<void>(`${S}/tasks/${id}/status`, { method: 'POST', body: { status } }),
  complete: (id: number) => api<void>(`${S}/tasks/${id}/complete`, { method: 'POST' }),
  followUp: (id: number, body: { due_at: string; title?: string; priority?: Priority }) =>
    api<{ id: number; due_at: string; parent_task_id: number }>(`${S}/tasks/${id}/follow-up`, { method: 'POST', body }),
  activity: (query: Query, signal?: AbortSignal) => api<{ items: ActivityItem[]; next_before_id: number | null }>(`${S}/activity`, { query, signal }),

  sources: (signal?: AbortSignal) => api<Source[]>(`${S}/sources`, { signal }),
  records: (query: Query, signal?: AbortSignal) => api<RecordPage>(`${S}/records`, { query, signal }),
  record: (source: string, table: string, id: number, signal?: AbortSignal) =>
    api<RecordDetail>(`${S}/records/${encodeURIComponent(source)}/${encodeURIComponent(table)}/${id}`, { signal }),
  masking: (table: string, signal?: AbortSignal) => api<{ table: string; fields: FieldExplanation[] }>(`${S}/masking/${encodeURIComponent(table)}`, { signal }),

  blindRules: (signal?: AbortSignal) => api<BlindRule[]>(`${S}/blind-checks/rules`, { signal }),
  blindCheck: (body: { rule_id: string; customer_id: number; value?: string | null }) => api<BlindResult>(`${S}/blind-checks`, { method: 'POST', body }),

  requestable: (signal?: AbortSignal) => api<{ resource: string; fields: string[] }[]>(`${S}/access-requests/requestable`, { signal }),
  accessRequests: (query: Query, signal?: AbortSignal) => api<Page<AccessRequest>>(`${S}/access-requests`, { query, signal }),
  accessRequest: (id: number, signal?: AbortSignal) => api<AccessRequest>(`${S}/access-requests/${id}`, { signal }),
  requestAccess: (body: AccessRequestInput) => api<AccessRequest>(`${S}/access-requests`, { method: 'POST', body: { source: 'nishjay_business', ...body } }),
  withdraw: (id: number) => api<AccessRequest>(`${S}/access-requests/${id}/revoke`, { method: 'POST' }),

  assistantStatus: (signal?: AbortSignal) => api<AssistantStatus>(`${S}/assistant/status`, { signal }),
  assist: (body: { mode: AssistMode | 'summarize'; prompt: string; table?: string | null; record_id?: number | null; task_id?: number | null }) =>
    api<AssistResult>(`${S}/assistant`, { method: 'POST', body }),
}

export const notificationsApi = {
  list: (query: Query, signal?: AbortSignal) =>
    api<{ items: NotificationItem[]; unread_count: number; has_more: boolean }>('/notifications', { query, signal }),
  read: (id: number) => api<void>(`/notifications/${id}/read`, { method: 'POST' }),
  readAll: () => api<{ marked: number }>('/notifications/read-all', { method: 'POST' }),
}

export const approvalsApi = {
  list: (query: Query, signal?: AbortSignal) => api<Page<AccessRequest>>('/admin/access-approvals', { query, signal }),
  decide: (id: number, decision: 'approve' | 'reject', comment?: string) =>
    api<AccessRequest>(`/admin/access-approvals/${id}/decision`, { method: 'POST', body: { decision, comment: comment || null } }),
  revoke: (id: number) => api<AccessRequest>(`/admin/access-approvals/${id}/revoke`, { method: 'POST' }),
  tasks: (query: Query, signal?: AbortSignal) => api<Page<AdminTask>>('/admin/support-tasks', { query, signal }),
  assign: (body: AssignInput) => api<{ id: number }>('/admin/support-tasks', { method: 'POST', body }),
}

/** Where a notification points (the target page re-checks access on the server). Task 06 adds the analyst links. */
export function notificationTarget(n: NotificationItem, role: string = 'support'): string | null {
  if (role === 'analyst') {
    if (n.link_type === 'query_run' && n.link_id) return `/analyst/records?run=${n.link_id}`
    if (n.link_type === 'saved_query' && n.link_id) return `/analyst/records?saved=${n.link_id}`
    if (n.link_type === 'access_request' && n.link_id) return `/analyst/masking?tab=requests&request=${n.link_id}`
    return null
  }
  if (n.link_type === 'task' && n.link_id) return `/support/customers?task=${n.link_id}`
  if (n.link_type === 'access_request' && n.link_id) return `/support/masking?tab=requests&request=${n.link_id}`
  if (n.link_type === 'customer' && n.link_id) return `/support/records?table=customers&record=${n.link_id}`
  return null
}
