// Typed client for the Admin API (/api/v1/admin, backend Task 04). Every call goes through `api()`, so it
// is credentialed and carries the in-memory CSRF token on writes. Nothing here decides access: the backend
// checks the session's role and permission on every request. Types mirror app/schemas/admin.py.

import { api, type Query } from './api'

export type RoleCode = 'admin' | 'support' | 'analyst' | 'fraud' | 'loan'
export const ROLE_CODES: RoleCode[] = ['admin', 'support', 'analyst', 'fraud', 'loan']

export interface Page<T> {
  items: T[]
  limit: number
  offset: number
  has_more: boolean
}

// ---------------------------------------------------------------- datasets

export type DatasetStatus = 'validated' | 'rejected' | 'imported' | 'import_failed' | 'discarded'
export const DATASET_STATUSES: DatasetStatus[] = ['validated', 'rejected', 'imported', 'import_failed', 'discarded']

export interface Problem {
  row: number | null
  column: string | null
  code: string
  message: string
}

export interface PiiFinding {
  column: string
  category: string
  match_type: string
  sensitivity: string | null
  rows_affected: number
  occurrences: number
  requires_review: boolean
}

export interface Dataset {
  id: number
  display_name: string
  resource: string
  original_filename: string | null
  content_sha256: string
  size_bytes: number
  row_count: number
  column_count: number
  columns: string[]
  status: DatasetStatus
  validation_status: 'passed' | 'failed'
  error_count: number
  errors: Problem[]
  pii_scan_status: 'completed' | 'failed' | 'not_run'
  pii_scanned_at: string | null
  pii_findings: PiiFinding[]
  created_by_user_id: number | null
  import_attempts: number
  imported_rows: number | null
  imported_at: string | null
  imported_by_user_id: number | null
  discarded_at: string | null
  created_at: string
  updated_at: string
}

export interface Preview {
  columns: string[]
  rows: Record<string, unknown>[]
}

export interface ImportColumn {
  name: string
  type: string
  required: boolean
  max_length: number | null
  choices: string[]
  references: string | null
  unique: boolean
  sensitivity: string | null
  allowed_roles: string[]
}

export interface ImportFormat {
  max_upload_bytes: number
  max_rows: number
  media_types: string[]
  resources: { resource: string; columns: ImportColumn[] }[]
  /** Task 10: the imported source datasets a file may be stored as (never imported into their tables). */
  sources: { resource: string; table: string; label: string; columns: string[] }[]
}

export const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const isXlsx = (file: Blob, filename?: string) =>
  file.type === XLSX_TYPE || /\.xlsx$/i.test(filename ?? (file instanceof File ? file.name : ''))

export interface PiiFindingRow extends PiiFinding {
  dataset_id: number
  dataset_name: string
  resource: string
  dataset_status: DatasetStatus
  pii_scan_status: string
  pii_scanned_at: string | null
}

// ---------------------------------------------------------------- policies

export interface PolicyRule {
  id: number
  role: RoleCode
  resource: string
  field: string
  operation: 'read' | 'export'
  effect: 'allow' | 'deny'
  strategy: string | null
  reveal_first: number | null
  reveal_last: number | null
  is_active: boolean
  description: string | null
  created_at: string
  updated_at: string
}

export interface PolicyCatalog {
  roles: RoleCode[]
  operations: string[]
  effects: string[]
  strategies: { strategy: string; max_reveal_first: number | null; max_reveal_last: number | null; min_reveal_total: number; max_reveal_total: number }[]
  resources: { resource: string; roles_with_access: RoleCode[]; fields: { field: string; kind: string; sensitivity: string | null; strategies: string[] }[] }[]
}

export interface PolicyInput {
  role: RoleCode
  resource: string
  field: string
  operation: string
  effect: string
  strategy: string | null
  reveal_first: number | null
  reveal_last: number | null
  description: string | null
  is_active?: boolean
}

// ---------------------------------------------------------------- users

export interface AdminUser {
  id: number
  email: string
  full_name: string
  role: RoleCode
  role_label: string
  is_active: boolean
  has_password: boolean
  last_login_at: string | null
  active_sessions: number
  created_at: string
  updated_at: string
}

// ---------------------------------------------------------------- audit and monitoring

export interface AuditEvent {
  id: number
  occurred_at: string
  event_type: string
  outcome: 'success' | 'failure' | 'denied'
  actor_user_id: number | null
  actor_role: string | null
  target_user_id: number | null
  reason: string | null
  permission: string | null
  request_id: string | null
  http_method: string | null
  path: string | null
  resource: string | null
  operation: string | null
  record_id: string | null
}

export type OutcomeCounts = { success: number; failure: number; denied: number; total: number }

export interface Health {
  status: 'ok' | 'degraded'
  checks: Record<string, { status: string; latency_ms?: number | null; revision?: string | null; expected_revision?: string | null }>
}

export interface Overview {
  generated_at: string
  datasets: { total: number; by_status: Record<DatasetStatus, number>; imported_rows: number; last_upload_at: string | null }
  uploads: { all_time: OutcomeCounts; last_7_days: OutcomeCounts }
  imports: { all_time: OutcomeCounts; last_7_days: OutcomeCounts }
  pii: { datasets_scanned: number; by_category: { category: string; datasets: number; rows_affected: number; requires_review: number }[]; detector: string }
  access_requests: { all_time: OutcomeCounts; last_24_hours: OutcomeCounts; last_7_days: OutcomeCounts }
  policies: { total: number; active: number; inactive: number; active_by_role: Record<string, number> }
  users: { total: number; active: number; without_password: number; active_by_role: Record<string, number> }
  business_tables: { resource: string; rows: number; fields: number; pii_fields: number; fields_with_active_rules: number }[]
  recent_events: AuditEvent[]
  health: Health
  unavailable: { metric: string; reason: string; detail: string }[]
}

export interface ActivityDay {
  date: string
  access_requests: number
  allowed: number
  denied: number
  failed: number
  uploads: number
  imports: number
  policy_changes: number
}

// ---------------------------------------------------------------- calls

const A = '/admin'

export const adminApi = {
  overview: (signal?: AbortSignal) => api<Overview>(`${A}/overview`, { signal }),
  activity: (days: number, signal?: AbortSignal) => api<{ days: ActivityDay[] }>(`${A}/activity`, { query: { days }, signal }),
  health: (signal?: AbortSignal) => api<Health>(`${A}/health`, { signal }),

  datasets: (query: Query, signal?: AbortSignal) => api<Page<Dataset>>(`${A}/datasets`, { query, signal }),
  dataset: (id: number, signal?: AbortSignal) => api<Dataset>(`${A}/datasets/${id}`, { signal }),
  preview: (id: number, signal?: AbortSignal) => api<Preview>(`${A}/datasets/${id}/preview`, { signal }),
  importFormat: (signal?: AbortSignal) => api<ImportFormat>(`${A}/datasets/import-format`, { signal }),
  /** `resource`: a target, or 'auto' (the server picks one from the header row). CSV is sent as text/csv, .xlsx as a workbook. */
  upload: (resource: string, displayName: string, file: Blob, filename?: string) =>
    api<{ dataset: Dataset; preview: Preview }>(`${A}/datasets`, {
      method: 'POST', raw: file, contentType: isXlsx(file, filename) ? XLSX_TYPE : 'text/csv', query: { resource, display_name: displayName, filename },
    }),
  importDataset: (id: number) => api<{ dataset: Dataset; replayed: boolean }>(`${A}/datasets/${id}/import`, { method: 'POST' }),
  discardDataset: (id: number) => api<Dataset>(`${A}/datasets/${id}/discard`, { method: 'POST' }),
  piiFindings: (query: Query, signal?: AbortSignal) => api<Page<PiiFindingRow>>(`${A}/pii-findings`, { query, signal }),

  policyCatalog: (signal?: AbortSignal) => api<PolicyCatalog>(`${A}/policies/catalog`, { signal }),
  policies: (query: Query, signal?: AbortSignal) => api<Page<PolicyRule>>(`${A}/policies`, { query, signal }),
  createPolicy: (body: PolicyInput) => api<PolicyRule>(`${A}/policies`, { method: 'POST', body }),
  updatePolicy: (id: number, body: Partial<PolicyInput>) => api<PolicyRule>(`${A}/policies/${id}`, { method: 'PATCH', body }),
  setPolicyActive: (id: number, active: boolean) =>
    api<PolicyRule>(`${A}/policies/${id}/${active ? 'activate' : 'deactivate'}`, { method: 'POST' }),

  users: (query: Query, signal?: AbortSignal) => api<Page<AdminUser>>(`${A}/users`, { query, signal }),
  user: (id: number, signal?: AbortSignal) => api<AdminUser>(`${A}/users/${id}`, { signal }),
  createUser: (body: { email: string; full_name: string; role: RoleCode; password?: string }) =>
    api<AdminUser>(`${A}/users`, { method: 'POST', body }),
  updateUser: (id: number, body: { role?: RoleCode; is_active?: boolean; full_name?: string }) =>
    api<AdminUser>(`${A}/users/${id}`, { method: 'PATCH', body }),
  revokeSessions: (id: number) => api<{ user_id: number; revoked: number }>(`${A}/users/${id}/revoke-sessions`, { method: 'POST' }),

  auditEvents: (query: Query, signal?: AbortSignal) => api<AuditEvent[]>(`${A}/audit-events`, { query, signal }),
  accessRequests: (query: Query, signal?: AbortSignal) => api<AuditEvent[]>(`${A}/access-requests`, { query, signal }),
}
