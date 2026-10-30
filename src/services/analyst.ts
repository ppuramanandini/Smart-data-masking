// Typed client for the Data Analyst workspace API (/api/v1/analyst, backend Task 06). Every call goes through `api()`:
// credentialed, CSRF header on writes. SQL text is sent to the server, which parses, authorises and masks; nothing
// here decides access, and every value in a result has already been masked by the server.

import { api, type Download, type Query } from './api'
import type { Page } from './admin'
import type { AccessRequest, AccessRequestInput, AssistResult, AssistantStatus, BlindResult, BlindRule, FieldExplanation, RecordDetail, Source } from './support'

export interface ResultColumn {
  name: string
  kind: 'column' | 'aggregate' | 'bucket'
  source: string | null
  strategy: string | null
  masked: boolean
  role: 'dimension' | 'measure' | 'masked'
  numeric: boolean
  func: string | null
}

export interface Problem {
  code: string
  message: string
  pos: number | null
}

export interface Validation {
  ok: boolean
  errors: Problem[]
  sql: string | null
  columns: ResultColumn[]
  tables: string[]
  warnings: string[]
}

export interface RunResult {
  run_id: number | null
  status: 'succeeded' | 'denied' | 'failed'
  sql: string | null
  columns: ResultColumn[]
  rows: Record<string, unknown>[]
  row_count: number
  truncated: boolean
  duration_ms: number
  suppressed_groups: number
  warnings: string[]
  errors: Problem[]
  tables: string[]
  created_at: string
}

export interface HistoryItem {
  id: number
  saved_query_id: number | null
  mode: 'sql' | 'natural_language' | 'saved'
  source: string
  tables: string[]
  sql_text: string
  status: 'succeeded' | 'denied' | 'failed'
  reason: string | null
  row_count: number
  duration_ms: number
  suppressed_groups: number
  created_at: string
}

export interface NlResult {
  sql: string | null
  engine: string | null
  explanation: string
  validation: Validation | null
  stages: { key: string; label: string; status: string; detail: string }[] | null
  model_configured: boolean
}

export interface SavedQuery {
  id: number
  name: string
  description: string | null
  source: string
  sql_text: string
  created_at: string
  updated_at: string
  last_run_at: string | null
  valid: boolean
  invalid_reason: string | null
}

export interface Chart {
  run_id: number
  chart_type: 'bar' | 'line' | 'pie'
  title: string
  dimension: string
  measure: string
  points: { label: string; value: number }[]
  hidden_groups: number
  warnings: string[]
}

export interface MaskingField extends FieldExplanation {
  query_permitted: boolean
  filter_permitted: boolean
  aggregate_permitted: boolean
  export_permitted: boolean
  export_strategy: string | null
  example: string | null
  policy_updated_at: string | null
}

export interface AnalystOverview {
  kpis: { accessible_datasets: number; accessible_tables: number; queries_executed: number; exports_completed: number }
  tables: { name: string; label: string }[]
  activity: { date: string; rows: number; succeeded: number; denied: number; failed: number }[]
  days: number
  recent: { id: number; mode: string; source: string; tables: string[]; status: string; reason: string | null; row_count: number; created_at: string; saved_query_id: number | null }[]
  distribution_options: { table: string; field: string }[]
  source: { id: string; label: string; description: string; synthetic: boolean }
  as_of: string
}

export interface Distribution {
  table: string
  field: string
  sql: string
  k: number
  hidden_groups: number
  points: { label: string; value: number }[]
}

export interface ExportItem {
  id: number
  run_id: number | null
  format: 'csv' | 'xlsx'
  status: 'completed' | 'denied' | 'failed'
  reason: string | null
  row_count: number
  created_at: string
}

export type AnalystAssistMode = 'explain' | 'analyze' | 'explain_sql' | 'explain_result'

const N = '/analyst'

export const analystApi = {
  overview: (days: number, signal?: AbortSignal) => api<AnalystOverview>(`${N}/overview`, { query: { days }, signal }),
  distribution: (table: string, field: string, signal?: AbortSignal) => api<Distribution>(`${N}/distribution`, { query: { table, field }, signal }),
  sources: (signal?: AbortSignal) => api<Source[]>(`${N}/sources`, { signal }),
  masking: (table: string, signal?: AbortSignal) => api<{ table: string; fields: MaskingField[]; example_note: string }>(`${N}/masking/${encodeURIComponent(table)}`, { signal }),

  validate: (sql: string) => api<Validation>(`${N}/queries/validate`, { method: 'POST', body: { sql } }),
  format: (sql: string) => api<{ ok: boolean; sql: string | null; errors: Problem[] }>(`${N}/queries/format`, { method: 'POST', body: { sql } }),
  run: (sql: string, mode: 'sql' | 'natural_language' = 'sql') => api<RunResult>(`${N}/queries/run`, { method: 'POST', body: { sql, mode } }),
  nl: (table: string, request: string) => api<NlResult>(`${N}/queries/nl`, { method: 'POST', body: { source: 'nishjay_business', table, request } }),
  history: (query: Query, signal?: AbortSignal) => api<Page<HistoryItem>>(`${N}/queries/history`, { query, signal }),
  historyItem: (id: number, signal?: AbortSignal) => api<HistoryItem>(`${N}/queries/history/${id}`, { signal }),
  rerun: (id: number) => api<RunResult>(`${N}/queries/history/${id}/rerun`, { method: 'POST' }),
  visualize: (id: number, body: { chart_type: Chart['chart_type']; dimension: string; measure: string; title?: string }) =>
    api<Chart>(`${N}/queries/history/${id}/visualize`, { method: 'POST', body }),
  exportRun: (id: number, format: 'csv' | 'xlsx') => api<Download>(`${N}/queries/history/${id}/export`, { method: 'POST', body: { format }, download: true }),
  exports: (signal?: AbortSignal) => api<ExportItem[]>(`${N}/exports`, { signal }),

  saved: (signal?: AbortSignal) => api<SavedQuery[]>(`${N}/saved-queries`, { signal }),
  save: (body: { name: string; description?: string | null; sql: string }) => api<SavedQuery>(`${N}/saved-queries`, { method: 'POST', body }),
  updateSaved: (id: number, body: { name: string; description?: string | null; sql: string }) => api<SavedQuery>(`${N}/saved-queries/${id}`, { method: 'PUT', body }),
  deleteSaved: (id: number) => api<void>(`${N}/saved-queries/${id}`, { method: 'DELETE' }),
  runSaved: (id: number) => api<RunResult>(`${N}/saved-queries/${id}/run`, { method: 'POST' }),

  record: (source: string, table: string, id: number, signal?: AbortSignal) =>
    api<RecordDetail>(`${N}/records/${encodeURIComponent(source)}/${encodeURIComponent(table)}/${id}`, { signal }),
  requestable: (signal?: AbortSignal) => api<{ resource: string; fields: string[] }[]>(`${N}/access-requests/requestable`, { signal }),
  accessRequests: (query: Query, signal?: AbortSignal) => api<Page<AccessRequest>>(`${N}/access-requests`, { query, signal }),
  requestAccess: (body: AccessRequestInput) => api<AccessRequest>(`${N}/access-requests`, { method: 'POST', body: { source: 'nishjay_business', ...body } }),
  withdraw: (id: number) => api<AccessRequest>(`${N}/access-requests/${id}/revoke`, { method: 'POST' }),
  blindRules: (signal?: AbortSignal) => api<BlindRule[]>(`${N}/blind-checks/rules`, { signal }),
  blindCheck: (body: { rule_id: string; customer_id: number; value?: string | null }) => api<BlindResult>(`${N}/blind-checks`, { method: 'POST', body }),

  assistantStatus: (signal?: AbortSignal) => api<AssistantStatus>(`${N}/assistant/status`, { signal }),
  assist: (body: { mode: AnalystAssistMode; prompt: string; sql?: string | null; run_id?: number | null }) => api<AssistResult>(`${N}/assistant`, { method: 'POST', body }),
  activity: (query: Query, signal?: AbortSignal) =>
    api<{ items: { id: number; occurred_at: string; event_type: string; outcome: 'success' | 'denied' | 'failure'; resource: string | null; operation: string | null; record_id: string | null; reason: string | null; request_id: string | null }[]; next_before_id: number | null }>(`${N}/activity`, { query, signal }),
}

/** Saves a downloaded file through a temporary object URL (revoked right away). */
export function saveDownload(d: Download) {
  const url = URL.createObjectURL(d.blob)
  const a = document.createElement('a')
  a.href = url
  a.download = d.filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
