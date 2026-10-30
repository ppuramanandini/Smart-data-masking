// In-memory stand-in for the Data Analyst API (/api/v1/analyst, plus /api/v1/notifications), used ONLY by isolated
// frontend tests through installFakeApi({ routes }). Values are stored already masked, the way the server returns them.
// Role checks (analyst only), CSRF on writes and the query outcomes (succeeded / denied with a position) are mirrored.
// The real parser, planner, masking, exports and MySQL behaviour are tested by pytest (backend/tests/mysql/test_mysql_analyst.py).

import type { FakeRoute } from './fakeApi'
import type { AccessRequest, NotificationItem } from '../services/support'
import type { HistoryItem, RunResult, SavedQuery } from '../services/analyst'

const NOW = '2026-10-30T09:00:00'
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const err = (status: number, code: string, detail: string) => json(status, { detail, code })

const SOURCES = [{
  id: 'nishjay_business', label: 'NISHJAY business data (MySQL)', synthetic: true,
  description: "The application's own MySQL business tables, holding synthetic demo data or rows an administrator imported. Not a live banking system.",
  tables: [
    { name: 'transactions', label: 'Transactions', visible_columns: 4, columns: [
      { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'status', kind: 'code', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'amount', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'counterparty', kind: 'text', sensitivity: 'low', allowed: true, strategy: 'full', searchable: false },
      { field: 'channel', kind: 'code', sensitivity: null, allowed: false, strategy: null, searchable: false },
    ] },
    { name: 'customers', label: 'Customers', visible_columns: 2, columns: [
      { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'card_number', kind: 'account', sensitivity: 'high', allowed: true, strategy: 'account', searchable: false },
    ] },
  ],
}]

const OK_RESULT = (id: number, sql: string): RunResult => ({
  run_id: id, status: 'succeeded', sql, row_count: 3, truncated: false, duration_ms: 12, suppressed_groups: 1, tables: ['transactions'],
  warnings: ['1 group(s) with fewer than 5 rows were suppressed to protect individuals.'], errors: [], created_at: NOW,
  columns: [
    { name: 'id', kind: 'column', source: 'transactions.id', strategy: 'none', masked: false, role: 'dimension', numeric: true, func: null },
    { name: 'status', kind: 'column', source: 'transactions.status', strategy: 'none', masked: false, role: 'dimension', numeric: false, func: null },
    { name: 'counterparty', kind: 'column', source: 'transactions.counterparty', strategy: 'full', masked: true, role: 'masked', numeric: false, func: null },
    { name: 'amount', kind: 'column', source: 'transactions.amount', strategy: 'none', masked: false, role: 'measure', numeric: true, func: null },
  ],
  rows: [
    { id: 1, status: 'completed', counterparty: '••••••', amount: '101.00' },
    { id: 2, status: 'failed', counterparty: '••••••', amount: '55.00' },
    { id: 3, status: 'completed', counterparty: '••••••', amount: '72.50' },
  ],
})

export interface FakeAnalystState {
  runs: HistoryItem[]
  saved: SavedQuery[]
  requests: AccessRequest[]
  notifications: NotificationItem[]
  calls: { method: string; path: string; query: string; body: unknown }[]
  failNext: { status: number; code: string; detail: string; path?: string } | null
  denyExport: boolean
  overview: { queries: number; exports: number; tables: number }
}

export function fakeAnalyst(seed: Partial<Pick<FakeAnalystState, 'runs' | 'saved' | 'notifications'>> = {}) {
  const state: FakeAnalystState = {
    runs: seed.runs ?? [{ id: 7, saved_query_id: null, mode: 'sql', source: 'nishjay_business', tables: ['transactions'], sql_text: 'SELECT status, COUNT(*) AS n\nFROM transactions\nGROUP BY status',
      status: 'succeeded', reason: 'succeeded', row_count: 2, duration_ms: 9, suppressed_groups: 0, created_at: NOW }],
    saved: seed.saved ?? [],
    requests: [],
    notifications: seed.notifications ?? [
      { id: 31, category: 'inference_risk', message: 'Query #7: 1 small group(s) were suppressed (fewer than 5 rows).', link_type: 'query_run', link_id: 7, created_at: NOW, read_at: null },
      { id: 30, category: 'export', message: 'Export of query #7 completed: 2 row(s) as CSV.', link_type: 'query_run', link_id: 7, created_at: NOW, read_at: NOW },
    ],
    calls: [],
    failNext: null,
    denyExport: false,
    overview: { queries: 4, exports: 1, tables: 2 },
  }
  let next = 100

  const route: FakeRoute = ({ method, url, body, csrfOk, role }) => {
    const p = url.pathname
    const mine = p.startsWith('/api/v1/analyst/') || p.startsWith('/api/v1/notifications')
    if (!mine) return undefined
    state.calls.push({ method, path: p, query: url.search, body })
    if (!role) return err(401, 'not_authenticated', 'Please sign in to continue.')
    if (p.startsWith('/api/v1/analyst/') && role !== 'analyst') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (method !== 'GET' && !csrfOk) return err(403, 'csrf_failed', 'Security check failed. Reload the page and try again.')
    if (state.failNext && (!state.failNext.path || p.endsWith(state.failNext.path))) {
      const f = state.failNext
      state.failNext = null
      return err(f.status, f.code, f.detail)
    }
    const A = '/api/v1/analyst'
    const b = (body ?? {}) as Record<string, unknown>
    const sql = String(b.sql ?? '')

    if (p === `${A}/overview`) {
      const days = Number(url.searchParams.get('days') ?? 30)
      return json(200, {
        kpis: { accessible_datasets: 1, accessible_tables: state.overview.tables, queries_executed: state.overview.queries, exports_completed: state.overview.exports },
        tables: [{ name: 'transactions', label: 'Transactions' }, { name: 'customers', label: 'Customers' }],
        activity: Array.from({ length: days }, (_, i) => ({ date: `2026-10-${String((i % 28) + 1).padStart(2, '0')}`, rows: i === days - 1 ? 13 : 0, succeeded: i === days - 1 ? 3 : 0, denied: i === days - 1 ? 1 : 0, failed: 0 })),
        days, recent: [], distribution_options: [{ table: 'transactions', field: 'status' }],
        source: SOURCES[0], as_of: NOW,
      })
    }
    if (p === `${A}/distribution`) return json(200, { table: 'transactions', field: 'status', sql: 'SELECT status, COUNT(*) AS count FROM transactions GROUP BY status', k: 5, hidden_groups: 1, points: [{ label: 'completed', value: 6 }, { label: 'failed', value: 5 }] })
    if (p === `${A}/sources`) return json(200, SOURCES)
    const mm = p.match(/^\/api\/v1\/analyst\/masking\/(\w+)$/)
    if (mm) {
      const t = SOURCES[0].tables.find((x) => x.name === mm[1])
      if (!t) return err(404, 'not_found', 'No such data source or table for your role.')
      return json(200, { table: t.name, example_note: 'Examples apply the policy to a fixed synthetic sample, never to stored data.', fields: t.columns.map((c) => ({
        field: c.field, kind: c.kind, sensitivity: c.sensitivity, allowed: c.allowed, strategy: c.strategy, reveal_first: null, reveal_last: c.strategy === 'account' ? 4 : null,
        reason: c.allowed ? 'allowed' : 'no_field_rule', rule_id: c.allowed ? 11 : null, searchable: c.searchable,
        explanation: c.allowed ? (c.strategy === 'none' ? 'Shown in full: an administrator rule allows this field unmasked for your role.' : 'Fully masked: the value is replaced by a fixed mask before it leaves the server.')
          : 'No policy rule covers this field for your role, so it is denied (default deny).',
        classification: c.sensitivity ? `Classified as ${c.sensitivity}-sensitivity personal data.` : 'Not classified as personal data.',
        query_permitted: c.allowed, filter_permitted: c.searchable, aggregate_permitted: c.searchable, export_permitted: c.field !== 'counterparty' && c.allowed,
        export_strategy: c.field !== 'counterparty' && c.allowed ? c.strategy : null, example: c.allowed ? (c.strategy === 'none' ? 'CUS-1001' : '••••••') : null,
        policy_updated_at: c.allowed ? NOW : null,
      })) })
    }
    if (p === `${A}/queries/validate` || p === `${A}/queries/run`) {
      if (/delete|drop|update/i.test(sql)) {
        const e = { code: 'not_read_only', message: 'Only read-only SELECT queries are allowed (DELETE is not permitted).', pos: 0 }
        if (p.endsWith('validate')) return json(200, { ok: false, errors: [e], sql: null, columns: [], tables: [], warnings: [] })
        const id = next++
        state.runs.unshift({ id, saved_query_id: null, mode: 'sql', source: 'nishjay_business', tables: [], sql_text: sql, status: 'denied', reason: 'not_read_only', row_count: 0, duration_ms: 0, suppressed_groups: 0, created_at: NOW })
        return json(200, { ...OK_RESULT(id, ''), status: 'denied', sql: null, rows: [], columns: [], row_count: 0, warnings: [], suppressed_groups: 0, duration_ms: 0, errors: [e] })
      }
      if (/card_number\s*=/i.test(sql)) {
        const pos = sql.toLowerCase().indexOf('card_number')
        const e = { code: 'masked_column_use', message: 'Column customers.card_number is masked (account); it cannot be used in WHERE because the result would reveal hidden values.', pos }
        if (p.endsWith('validate')) return json(200, { ok: false, errors: [e], sql: null, columns: [], tables: [], warnings: [] })
        return json(200, { ...OK_RESULT(next++, ''), status: 'denied', sql: null, rows: [], columns: [], row_count: 0, warnings: [], suppressed_groups: 0, errors: [e] })
      }
      if (p.endsWith('validate')) return json(200, { ok: true, errors: [], sql, columns: OK_RESULT(0, sql).columns, tables: ['transactions'], warnings: [] })
      const id = next++
      state.runs.unshift({ id, saved_query_id: null, mode: (b.mode as HistoryItem['mode']) ?? 'sql', source: 'nishjay_business', tables: ['transactions'], sql_text: sql, status: 'succeeded', reason: 'succeeded', row_count: 3, duration_ms: 12, suppressed_groups: 1, created_at: NOW })
      return json(200, OK_RESULT(id, sql))
    }
    if (p === `${A}/queries/format`) return json(200, { ok: true, sql: sql.replace(/\s+/g, ' ').replace(/ from /i, '\nFROM ').replace(/^select/i, 'SELECT'), errors: [] })
    if (p === `${A}/queries/nl`) {
      if (/unusual/i.test(String(b.request))) return json(200, { sql: null, engine: 'deterministic_fallback', explanation: "The request was not understood without an AI model. Supported phrasings without an AI model: 'count transactions by status'.", validation: null, stages: null, model_configured: false })
      const gsql = 'SELECT status, COUNT(*) AS count FROM transactions GROUP BY status ORDER BY count DESC'
      return json(200, { sql: gsql, engine: 'deterministic_fallback', explanation: 'Computes COUNT(*) by status on transactions (deterministic fallback, no AI model).',
        validation: { ok: true, errors: [], sql: gsql, columns: [], tables: ['transactions'], warnings: [] }, stages: null, model_configured: false })
    }
    if (p === `${A}/queries/history`) {
      const limit = Number(url.searchParams.get('limit') ?? 20)
      return json(200, { items: state.runs.slice(0, limit), limit, offset: 0, has_more: state.runs.length > limit })
    }
    const hm = p.match(/^\/api\/v1\/analyst\/queries\/history\/(\d+)(?:\/(rerun|visualize|export))?$/)
    if (hm) {
      const r = state.runs.find((x) => x.id === Number(hm[1]))
      if (!r) return err(404, 'not_found', 'Query run not found.')
      if (!hm[2]) return json(200, r)
      if (hm[2] === 'rerun') return json(200, OK_RESULT(next++, r.sql_text))
      if (hm[2] === 'visualize') {
        if (b.dimension === 'counterparty') return err(422, 'invalid_request', 'Choose a dimension the policy lets you group by (unmasked category or date column).')
        return json(200, { run_id: r.id, chart_type: b.chart_type, title: b.title ?? `Rows by ${b.dimension}`, dimension: b.dimension, measure: b.measure,
          points: [{ label: 'completed', value: 2 }], hidden_groups: 1, warnings: ['1 category/categories with fewer than 5 rows are hidden.'] })
      }
      if (state.denyExport) return err(403, 'forbidden', 'No export rule allows these columns: counterparty. Remove them or ask an administrator.')
      state.overview.exports += 1
      const fmt = b.format === 'xlsx' ? 'xlsx' : 'csv'
      return new Response(new Blob(['id,status\r\n1,completed\r\n']), { status: 200, headers: { 'Content-Type': fmt === 'csv' ? 'text/csv' : 'application/octet-stream', 'Content-Disposition': `attachment; filename="nishjay_query_${r.id}.${fmt}"` } })
    }
    if (p === `${A}/exports`) return json(200, [])
    if (p === `${A}/saved-queries` && method === 'GET') return json(200, state.saved)
    if (p === `${A}/saved-queries` && method === 'POST') {
      if (state.saved.some((s) => s.name === b.name)) return err(409, 'conflict', 'You already have a saved query with that name.')
      const q: SavedQuery = { id: next++, name: String(b.name), description: (b.description as string) ?? null, source: 'nishjay_business', sql_text: sql, created_at: NOW, updated_at: NOW, last_run_at: null, valid: true, invalid_reason: null }
      state.saved.push(q)
      return json(201, q)
    }
    const sm = p.match(/^\/api\/v1\/analyst\/saved-queries\/(\d+)(?:\/run)?$/)
    if (sm) {
      const q = state.saved.find((x) => x.id === Number(sm[1]))
      if (!q) return err(404, 'not_found', 'Saved query not found.')
      if (p.endsWith('/run')) return json(200, q.valid ? OK_RESULT(next++, q.sql_text) : { ...OK_RESULT(next++, ''), status: 'denied', rows: [], columns: [], errors: [{ code: q.invalid_reason, message: 'Column transactions.amount is not permitted for your role (no_field_rule).', pos: 7 }] })
      if (method === 'DELETE') { state.saved = state.saved.filter((x) => x !== q); return new Response(null, { status: 204 }) }
      Object.assign(q, { name: b.name, description: b.description ?? null, sql_text: sql })
      return json(200, q)
    }
    const rm = p.match(/^\/api\/v1\/analyst\/records\/nishjay_business\/(\w+)\/(\d+)$/)
    if (rm) {
      return json(200, { source: 'nishjay_business', table: rm[1], record_id: Number(rm[2]), item: { id: Number(rm[2]), status: 'completed', counterparty: '••••••' },
        strategies: { id: 'none', status: 'none', counterparty: 'full' }, granted: {}, grants: [], related: {}, customer_id: 1, assigned_to_me: false,
        fields: [{ field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', reveal_first: null, reveal_last: null, reason: 'allowed', rule_id: 1, explanation: 'Shown in full.', classification: 'Not classified as personal data.', searchable: true },
          { field: 'counterparty', kind: 'text', sensitivity: 'low', allowed: true, strategy: 'full', reveal_first: null, reveal_last: null, reason: 'allowed', rule_id: 2, explanation: 'Fully masked.', classification: 'Classified as low-sensitivity personal data.', searchable: false }] })
    }
    if (p === `${A}/access-requests/requestable`) return json(200, [{ resource: 'transactions', fields: ['counterparty', 'amount'] }, { resource: 'customers', fields: ['card_number'] }])
    if (p === `${A}/access-requests` && method === 'GET') return json(200, { items: state.requests, limit: 20, offset: 0, has_more: false })
    if (p === `${A}/access-requests` && method === 'POST') {
      const r: AccessRequest = { id: next++, requester_user_id: 3, resource: String(b.table), record_id: Number(b.record_id), fields: b.fields as string[], reason: String(b.reason), ticket_id: null,
        requested_minutes: Number(b.minutes), status: 'pending', requested_at: NOW, approver1_user_id: null, approver1_decision: null, approver1_at: null, approver2_user_id: null,
        approver2_decision: null, approver2_at: null, decision_reason: null, granted_at: null, expires_at: null, revoked_at: null, revoked_by_user_id: null, approvals: 0, active: false, seconds_remaining: 0 }
      state.requests.unshift(r)
      return json(201, r)
    }
    if (p === `${A}/blind-checks/rules`) return json(200, [{ id: 'card_on_file', version: 1, name: 'Card on file', description: 'TRUE if a card number is registered.', resource: 'customers', input: null, input_label: null }])
    if (p === `${A}/assistant/status`) return json(200, { model_configured: false, model: null, detector: 'deterministic patterns + pattern-based names (not NER)', email_service: null })
    if (p === `${A}/assistant`) {
      return json(200, { mode: b.mode, status: 'model_unavailable', sanitized_prompt: 'Explain query results for [PERSON_1].', output: null, engine: null, detections: { PERSON: 1 }, warnings: [], created_at: NOW, sent: false,
        stages: [{ key: 'detect', label: 'PII detection', status: 'done', detail: '1 person' }, { key: 'tokenize', label: 'Token replacement', status: 'done', detail: '1 placeholder(s)' },
          { key: 'model', label: 'Sanitised model request', status: 'skipped', detail: 'no AI model is configured (GROQ_API_KEY not set); nothing was sent' }] })
    }
    if (p === `${A}/activity`) {
      const action = url.searchParams.get('action')
      const items = [{ id: 51, occurred_at: NOW, event_type: 'query_run', outcome: 'success', resource: 'transactions', operation: 'sql', record_id: '7', reason: 'succeeded:succeeded', request_id: 'r1' },
        { id: 50, occurred_at: NOW, event_type: 'data_export', outcome: 'denied', resource: 'transactions', operation: 'export', record_id: '3', reason: 'csv:export_not_permitted', request_id: 'r2' }]
      return json(200, { items: items.filter((i) => !action || i.event_type === action), next_before_id: null })
    }
    if (p === '/api/v1/notifications' && method === 'GET') {
      const unread = url.searchParams.get('unread_only') === 'true'
      return json(200, { items: state.notifications.filter((n) => !unread || !n.read_at), unread_count: state.notifications.filter((n) => !n.read_at).length, has_more: false })
    }
    const nm = p.match(/^\/api\/v1\/notifications\/(\d+)\/read$/)
    if (nm) { const n = state.notifications.find((x) => x.id === Number(nm[1])); if (n) n.read_at = NOW; return new Response(null, { status: 204 }) }
    if (p === '/api/v1/notifications/read-all') { state.notifications.forEach((n) => { n.read_at = NOW }); return json(200, { marked: 1 }) }
    return err(404, 'not_found', 'Not Found')
  }
  return { state, route }
}
