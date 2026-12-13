// In-memory stand-in for the Admin API (/api/v1/admin), used ONLY by isolated frontend tests through
// installFakeApi({ routes }). It mirrors the real contract (paths, status codes, {detail, code, errors, ref_id}
// errors, admin-only access, CSRF on writes) closely enough to drive every page. The real backend and its
// MySQL persistence are tested by pytest (backend/tests/mysql) and by the live e2e check (src/e2e).

import type { FakeRoute } from './fakeApi'
import type { AdminUser, AuditEvent, Dataset, PolicyRule } from '../services/admin'

const now = '2026-10-29T09:00:00'
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const err = (status: number, code: string, detail: string, extra: Record<string, unknown> = {}) => json(status, { ...extra, detail, code })

export interface FakeAdminState {
  datasets: Dataset[]
  rules: PolicyRule[]
  users: AdminUser[]
  events: AuditEvent[]
  /** Next request to any admin endpoint fails with this status/code (then resets). */
  failNext: { status: number; code: string; detail: string; path?: string } | null
  requests: { method: string; path: string; query: string; contentType?: string }[]
}

const CATALOG = {
  roles: ['admin', 'support', 'analyst', 'fraud', 'loan'],
  operations: ['read', 'export'],
  effects: ['allow', 'deny'],
  strategies: [
    { strategy: 'none', max_reveal_first: null, max_reveal_last: null, min_reveal_total: 0, max_reveal_total: 4 },
    { strategy: 'full', max_reveal_first: null, max_reveal_last: null, min_reveal_total: 0, max_reveal_total: 4 },
    { strategy: 'redact', max_reveal_first: null, max_reveal_last: null, min_reveal_total: 0, max_reveal_total: 4 },
    { strategy: 'email', max_reveal_first: 1, max_reveal_last: null, min_reveal_total: 0, max_reveal_total: 4 },
  ],
  resources: [
    {
      resource: 'customers', roles_with_access: ['admin', 'support', 'analyst', 'fraud', 'loan'],
      fields: [
        { field: 'email', kind: 'email', sensitivity: 'medium', strategies: ['email', 'full', 'none', 'redact'] },
        { field: 'segment', kind: 'code', sensitivity: null, strategies: ['full', 'none', 'redact'] },
      ],
    },
    { resource: 'kyc_documents', roles_with_access: ['admin', 'fraud', 'loan'], fields: [{ field: 'document_number', kind: 'account', sensitivity: 'high', strategies: ['full', 'none', 'redact'] }] },
  ],
}

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

const FORMAT = {
  max_upload_bytes: 2_097_152,
  max_rows: 5000,
  media_types: ['text/csv', 'application/csv', XLSX],
  sources: [
    { resource: 'src_customers', table: 'customers', label: 'Customers', columns: ['customer_id', 'emailid', 'mob_no', 'city'] },
    { resource: 'src_cards', table: 'cards', label: 'Cards', columns: ['card_ref', 'card_no'] },
  ],
  resources: [
    { resource: 'customers', columns: [{ name: 'customer_ref', type: 'str', required: true, max_length: 20, choices: [], references: null, unique: true, sensitivity: null, allowed_roles: [] }] },
    { resource: 'support_tickets', columns: [{ name: 'assigned_to_user_id', type: 'int', required: false, max_length: null, choices: [], references: 'users', unique: false, sensitivity: null, allowed_roles: ['support'] }] },
  ],
}

function dataset(id: number, patch: Partial<Dataset>): Dataset {
  return {
    id, display_name: `Dataset ${id}`, resource: 'customers', original_filename: null, content_sha256: 'a'.repeat(64), size_bytes: 120,
    row_count: 2, column_count: 9, columns: ['customer_ref', 'email'], status: 'validated', validation_status: 'passed', error_count: 0, errors: [],
    pii_scan_status: 'completed', pii_scanned_at: now, pii_findings: [], created_by_user_id: 1, import_attempts: 0, imported_rows: null,
    imported_at: null, imported_by_user_id: null, discarded_at: null, created_at: now, updated_at: now, ...patch,
  }
}

export function fakeAdmin(seed: Partial<Pick<FakeAdminState, 'datasets' | 'rules' | 'users' | 'events'>> = {}) {
  const state: FakeAdminState = {
    datasets: seed.datasets ?? [],
    rules: seed.rules ?? [],
    users: seed.users ?? [
      { id: 1, email: 'admin@nishjay.demo', full_name: 'Asha Verma', role: 'admin', role_label: 'Administrator', is_active: true, has_password: true, last_login_at: now, active_sessions: 1, created_at: now, updated_at: now },
      { id: 2, email: 'support@nishjay.demo', full_name: 'Sunita Rao', role: 'support', role_label: 'Customer Support Agent', is_active: true, has_password: true, last_login_at: null, active_sessions: 2, created_at: now, updated_at: now },
    ],
    events: seed.events ?? [],
    failNext: null,
    requests: [],
  }
  let seq = 1000
  const contents = new Map<number, string>()
  const audit = (event_type: string, outcome: AuditEvent['outcome'], extra: Partial<AuditEvent> = {}) =>
    state.events.unshift({
      id: ++seq, occurred_at: now, event_type, outcome, actor_user_id: 1, actor_role: 'admin', target_user_id: null, reason: null,
      permission: null, request_id: `req-${seq}`, http_method: 'POST', path: '/api/v1/admin', resource: null, operation: null, record_id: null, ...extra,
    })
  const page = <T,>(items: T[], q: URLSearchParams, def = 25) => {
    const limit = Number(q.get('limit') ?? def)
    const offset = Number(q.get('offset') ?? 0)
    return { items: items.slice(offset, offset + limit), limit, offset, has_more: items.length > offset + limit }
  }
  const counts = (type: string) => {
    const ev = state.events.filter((e) => e.event_type === type)
    const c = { success: ev.filter((e) => e.outcome === 'success').length, failure: ev.filter((e) => e.outcome === 'failure').length, denied: ev.filter((e) => e.outcome === 'denied').length }
    return { ...c, total: c.success + c.failure + c.denied }
  }
  const events = (q: URLSearchParams, onlyType?: string) => {
    let ev = state.events
    const type = onlyType ?? q.get('event_type')
    if (type) ev = ev.filter((e) => e.event_type === type)
    if (q.get('outcome')) ev = ev.filter((e) => e.outcome === q.get('outcome'))
    if (q.get('user_id')) ev = ev.filter((e) => e.actor_user_id === Number(q.get('user_id')) || e.target_user_id === Number(q.get('user_id')))
    if (q.get('before_id')) ev = ev.filter((e) => e.id < Number(q.get('before_id')))
    return ev.slice(0, Number(q.get('limit') ?? 50))
  }

  const route: FakeRoute = async ({ method, url, body, rawBody, headers, csrfOk, role }) => {
    const path = url.pathname.replace('/api/v1/admin', '')
    if (!url.pathname.startsWith('/api/v1/admin/')) return undefined
    state.requests.push({ method, path, query: url.search, contentType: headers['Content-Type'] })
    if (!role) return err(401, 'not_authenticated', 'Please sign in to continue.')
    if (role !== 'admin') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (!csrfOk) return err(403, 'csrf_failed', 'Security check failed. Reload the page and try again.')
    if (state.failNext && (!state.failNext.path || state.failNext.path === path)) {
      const f = state.failNext
      state.failNext = null
      return err(f.status, f.code, f.detail)
    }
    const q = url.searchParams
    const b = (body ?? {}) as Record<string, unknown>
    let m: RegExpMatchArray | null

    // ---------------- monitoring
    if (method === 'GET' && path === '/overview') {
      const by = Object.fromEntries(['validated', 'rejected', 'imported', 'import_failed', 'discarded'].map((s) => [s, state.datasets.filter((d) => d.status === s).length]))
      const access = counts('data_access')
      return json(200, {
        generated_at: now,
        datasets: { total: state.datasets.length, by_status: by, imported_rows: state.datasets.reduce((a, d) => a + (d.imported_rows ?? 0), 0), last_upload_at: state.datasets[0]?.created_at ?? null },
        uploads: { all_time: counts('dataset_uploaded'), last_7_days: counts('dataset_uploaded') },
        imports: { all_time: counts('dataset_imported'), last_7_days: counts('dataset_imported') },
        pii: { datasets_scanned: state.datasets.filter((d) => d.pii_scan_status === 'completed').length, by_category: [{ category: 'email', datasets: 1, rows_affected: 2, requires_review: 0 }], detector: 'pattern-based (deterministic regular expressions and checksums); not trained NER' },
        access_requests: { all_time: access, last_24_hours: access, last_7_days: access },
        policies: { total: state.rules.length, active: state.rules.filter((r) => r.is_active).length, inactive: state.rules.filter((r) => !r.is_active).length, active_by_role: {} },
        users: { total: state.users.length, active: state.users.filter((u) => u.is_active).length, without_password: 0, active_by_role: {} },
        business_tables: [{ resource: 'customers', rows: 2, fields: 10, pii_fields: 6, fields_with_active_rules: state.rules.filter((r) => r.is_active).length }],
        recent_events: state.events.slice(0, 10),
        health: { status: 'ok', checks: { database: { status: 'ok', latency_ms: 1.2 }, schema: { status: 'ok', revision: '0005', expected_revision: '0005' } } },
        unavailable: [{ metric: 'security_incidents', reason: 'not_implemented', detail: 'No incident detection exists yet.' }],
      })
    }
    if (method === 'GET' && path === '/activity') {
      const days = Number(q.get('days') ?? 14)
      const access = counts('data_access')
      return json(200, { days: Array.from({ length: days }, (_, i) => ({ date: `2026-10-${String(29 - days + 1 + i).padStart(2, '0')}`, access_requests: i === days - 1 ? access.total : 0, allowed: i === days - 1 ? access.success : 0, denied: i === days - 1 ? access.denied : 0, failed: 0, uploads: 0, imports: 0, policy_changes: 0 })) })
    }
    if (method === 'GET' && path === '/health') return json(200, { status: 'ok', checks: { database: { status: 'ok', latency_ms: 1.2 } } })
    if (method === 'GET' && path === '/audit-events') return json(200, events(q))
    if (method === 'GET' && path === '/access-requests') {
      if (q.get('event_type')) return err(422, 'invalid_request', 'Invalid request parameters.', { errors: [{ loc: ['query', 'event_type'], msg: 'Extra inputs are not permitted' }] })
      return json(200, events(q, 'data_access'))
    }

    // ---------------- datasets
    if (method === 'GET' && path === '/datasets/import-format') return json(200, FORMAT)
    if (method === 'GET' && path === '/datasets') {
      let ds = [...state.datasets].sort((a, c) => c.id - a.id)
      const term = q.get('q')?.toLowerCase()
      if (term) ds = ds.filter((d) => d.display_name.toLowerCase().includes(term) || (d.original_filename ?? '').toLowerCase().includes(term))
      if (q.get('status')) ds = ds.filter((d) => d.status === q.get('status'))
      if (q.get('pii_scan_status')) ds = ds.filter((d) => d.pii_scan_status === q.get('pii_scan_status'))
      if (q.get('resource')) ds = ds.filter((d) => d.resource === q.get('resource'))
      return json(200, page(ds, q, 20))
    }
    if (method === 'POST' && path === '/datasets') {
      if (!['text/csv', 'application/csv', XLSX].includes(String(headers['Content-Type']))) return err(415, 'unsupported_media_type', 'Upload the file as CSV (UTF-8) or as an Excel workbook (.xlsx).')
      const text = await readText(rawBody)
      // Task 10: "auto" is resolved from the header row like the server does (B1 layout -> imported dataset).
      const asked = String(q.get('resource'))
      const resolved = asked !== 'auto' ? asked : text.startsWith('customer_id') ? 'src_customers' : text.startsWith('customer_ref') ? 'customers' : 'pii_review'
      const rows = text.trim().split(/\r?\n/).length - 1
      const dup = state.datasets.find((d) => ['validated', 'imported', 'import_failed'].includes(d.status) && d.resource === resolved && contents.get(d.id) === text)
      if (dup) {
        audit('dataset_uploaded', 'failure', { reason: 'duplicate_upload' })
        return err(409, 'duplicate_upload', 'This file was already uploaded for this table. Use the existing dataset or discard it first.', { ref_id: dup.id })
      }
      const id = state.datasets.length + 1
      const base = { display_name: String(q.get('display_name')), resource: resolved, original_filename: q.get('filename'), row_count: rows }
      if ((base.resource === 'pii_review' || base.resource.startsWith('src_')) && !text.includes('BAD')) {
        // Task 10: kept as written (every header column), PII-scanned, previewed masked, stored only (never imported).
        const columns = text.split(/\r?\n/)[0].split(',').map((c) => c.trim())
        const d = dataset(id, { ...base, columns, column_count: columns.length, pii_findings: [{ column: columns[1] ?? columns[0], category: 'email', match_type: 'pattern', sensitivity: null, rows_affected: rows, occurrences: rows, requires_review: false }] })
        state.datasets.push(d)
        contents.set(id, text)
        audit('dataset_uploaded', 'success', { reason: 'validated', record_id: String(id), resource: d.resource })
        return json(201, { dataset: d, preview: { columns, rows: [Object.fromEntries(columns.map((c) => [c, '••••••']))] } })
      }
      if (text.includes('BAD') || (base.resource === 'customers' && text.startsWith('customer_id'))) {
        if (!text.includes('BAD')) {
          const errors = [
            { row: null, column: 'customer_id', code: 'unknown_column', message: 'This column does not exist in the target table.' },
            { row: null, column: 'full_name', code: 'missing_required_column', message: 'A required column of the target table is missing.' },
          ]
          state.datasets.push(dataset(id, { ...base, status: 'rejected', validation_status: 'failed', error_count: 2, errors, pii_scan_status: 'not_run', pii_scanned_at: null }))
          audit('dataset_uploaded', 'failure', { reason: 'validation_failed', record_id: String(id) })
          return err(422, 'validation_failed', 'The file was rejected and nothing was staged. Fix the listed problems and upload it again.', { ref_id: id, error_count: 2, errors })
        }
        const errors = [{ row: 2, column: 'segment', code: 'invalid_choice', message: 'The value is not one of the allowed values for this column.' }]
        state.datasets.push(dataset(id, { ...base, status: 'rejected', validation_status: 'failed', error_count: 1, errors, pii_scan_status: 'not_run', pii_scanned_at: null }))
        audit('dataset_uploaded', 'failure', { reason: 'validation_failed', record_id: String(id) })
        return err(422, 'validation_failed', 'The file was rejected and nothing was staged. Fix the listed problems and upload it again.', { ref_id: id, error_count: 1, errors })
      }
      const d = dataset(id, { ...base, pii_findings: [{ column: 'email', category: 'email', match_type: 'schema', sensitivity: 'medium', rows_affected: rows, occurrences: rows, requires_review: false }] })
      state.datasets.push(d)
      contents.set(id, text)
      audit('dataset_uploaded', 'success', { reason: 'validated', record_id: String(id), resource: d.resource })
      return json(201, { dataset: d, preview: { columns: ['customer_ref', 'email'], rows: [{ customer_ref: 'CUS-1', email: '••••••' }] } })
    }
    if ((m = path.match(/^\/datasets\/(\d+)(\/(preview|import|discard))?$/))) {
      const d = state.datasets.find((x) => x.id === Number(m![1]))
      if (!d) return err(404, 'not_found', 'Dataset not found.')
      const action = m[3]
      if (method === 'GET' && !action) return json(200, d)
      if (method === 'GET' && action === 'preview') {
        if (!['validated', 'import_failed'].includes(d.status)) return err(409, 'invalid_state', 'The dataset is not in a state that allows this action.')
        if (d.resource === 'pii_review' || d.resource.startsWith('src_')) return json(200, { columns: d.columns, rows: [Object.fromEntries(d.columns.map((c) => [c, '••••••']))] })
        return json(200, { columns: d.columns, rows: [{ customer_ref: 'CUS-1', email: '••••••' }] })
      }
      if (method === 'POST' && action === 'import') {
        if (d.status === 'imported') return json(200, { dataset: d, replayed: true })
        if (!['validated', 'import_failed'].includes(d.status)) return err(409, 'invalid_state', 'The dataset is not in a state that allows this action.', { ref_id: d.id })
        if (d.resource === 'pii_review' || d.resource.startsWith('src_')) return err(409, 'not_importable', 'This dataset is stored for review only.', { ref_id: d.id })
        Object.assign(d, { status: 'imported', imported_rows: d.row_count, imported_at: now, imported_by_user_id: 1, import_attempts: d.import_attempts + 1 })
        audit('dataset_imported', 'success', { reason: `imported:${d.row_count}`, record_id: String(d.id), resource: d.resource })
        return json(200, { dataset: d, replayed: false })
      }
      if (method === 'POST' && action === 'discard') {
        if (!['validated', 'import_failed'].includes(d.status)) return err(409, 'invalid_state', 'The dataset is not in a state that allows this action.', { ref_id: d.id })
        Object.assign(d, { status: 'discarded', discarded_at: now })
        contents.delete(d.id)
        audit('dataset_discarded', 'success', { record_id: String(d.id) })
        return json(200, d)
      }
    }
    if (method === 'GET' && path === '/pii-findings') {
      const rows = state.datasets.flatMap((d) => d.pii_findings.map((f) => ({ ...f, dataset_id: d.id, dataset_name: d.display_name, resource: d.resource, dataset_status: d.status, pii_scan_status: d.pii_scan_status, pii_scanned_at: d.pii_scanned_at })))
      return json(200, page(q.get('category') ? rows.filter((r) => r.category === q.get('category')) : rows, q, 50))
    }

    // ---------------- policies
    if (method === 'GET' && path === '/policies/catalog') return json(200, CATALOG)
    if (method === 'GET' && path === '/policies') {
      let rs = state.rules
      for (const [k, key] of [['role', 'role'], ['resource', 'resource'], ['field', 'field'], ['effect', 'effect'], ['operation', 'operation']] as const) if (q.get(k)) rs = rs.filter((r) => r[key] === q.get(k))
      if (q.get('is_active')) rs = rs.filter((r) => String(r.is_active) === q.get('is_active'))
      return json(200, page(rs, q, 100))
    }
    if (method === 'POST' && path === '/policies') {
      if (b.effect === 'allow' && !b.strategy) return err(422, 'invalid_policy', 'The policy rule is invalid.', { errors: [{ loc: ['rule'], msg: 'Value error, an allow rule needs a masking strategy' }] })
      const clash = state.rules.find((r) => r.role === b.role && r.resource === b.resource && r.field === b.field && r.operation === b.operation)
      if (clash) return err(409, 'policy_conflict', 'A rule for this role, dataset, field and operation already exists. Update that rule instead.', { ref_id: clash.id })
      const r = { id: state.rules.length + 1, is_active: true, created_at: now, updated_at: now, ...b } as PolicyRule
      state.rules.push(r)
      audit('policy_changed', 'success', { reason: `created:${r.role}:${r.field}`, resource: r.resource, record_id: String(r.id) })
      return json(201, r)
    }
    if ((m = path.match(/^\/policies\/(\d+)(\/(activate|deactivate))?$/))) {
      const r = state.rules.find((x) => x.id === Number(m![1]))
      if (!r) return err(404, 'not_found', 'Policy rule not found.')
      if (method === 'GET' && !m[3]) return json(200, r)
      if (method === 'PATCH') {
        Object.assign(r, b, { updated_at: now })
        audit('policy_changed', 'success', { reason: `updated:${r.role}:${r.field}`, record_id: String(r.id) })
        return json(200, r)
      }
      if (method === 'POST' && m[3]) {
        r.is_active = m[3] === 'activate'
        audit('policy_changed', 'success', { reason: `${m[3]}d:${r.role}:${r.field}`, record_id: String(r.id) })
        return json(200, r)
      }
    }

    // ---------------- users
    if (method === 'GET' && path === '/users') {
      let us = state.users
      const term = q.get('q')?.toLowerCase()
      if (term) us = us.filter((u) => u.email.includes(term) || u.full_name.toLowerCase().includes(term))
      if (q.get('role')) us = us.filter((u) => u.role === q.get('role'))
      return json(200, page(us, q))
    }
    if (method === 'POST' && path === '/users') {
      if (b.password !== undefined && String(b.password).length < 12) return err(422, 'weak_password', 'Password must be at least 12 characters long.', { errors: [{ loc: ['password'], code: 'weak_password' }] })
      if (state.users.some((u) => u.email === String(b.email).toLowerCase())) return err(409, 'email_taken', 'A user with that email address already exists.')
      const u: AdminUser = { id: state.users.length + 1, email: String(b.email).toLowerCase(), full_name: String(b.full_name), role: b.role as AdminUser['role'], role_label: String(b.role), is_active: true, has_password: b.password !== undefined, last_login_at: null, active_sessions: 0, created_at: now, updated_at: now }
      state.users.push(u)
      audit('user_created', 'success', { target_user_id: u.id, reason: `admin:${u.role}` })
      return json(201, u)
    }
    if ((m = path.match(/^\/users\/(\d+)(\/revoke-sessions)?$/))) {
      const u = state.users.find((x) => x.id === Number(m![1]))
      if (!u) return err(404, 'not_found', 'User not found.')
      if (method === 'GET' && !m[2]) return json(200, u)
      if (method === 'PATCH') {
        if (u.id === 1 && ('role' in b || 'is_active' in b)) return err(409, 'cannot_modify_self', 'You cannot change your own role or deactivate your own account.')
        if ('role' in b) Object.assign(u, { role: b.role, role_label: String(b.role), active_sessions: 0 })
        if ('is_active' in b) Object.assign(u, { is_active: b.is_active, active_sessions: b.is_active ? u.active_sessions : 0 })
        audit('user_updated', 'success', { target_user_id: u.id, reason: 'role' in b ? `role:${b.role}` : b.is_active ? 'activated' : 'deactivated' })
        return json(200, u)
      }
      if (method === 'POST' && m[2]) {
        const revoked = u.active_sessions
        u.active_sessions = 0
        audit('session_revoked', 'success', { target_user_id: u.id, reason: `admin_revoked:${revoked}` })
        return json(200, { user_id: u.id, revoked })
      }
    }
    return undefined
  }
  return { state, route, dataset }
}

export { dataset as makeDataset }

/** A data_access audit event (an "access request") for seeding tests. */
export const access = (id: number, outcome: AuditEvent['outcome'], resource = 'customers'): AuditEvent => ({
  id, occurred_at: '2026-10-29T08:00:00', event_type: 'data_access', outcome, actor_user_id: 2, actor_role: 'support', target_user_id: null,
  reason: outcome === 'success' ? 'allowed' : 'no_policy', permission: null, request_id: `req-${id}`, http_method: 'GET',
  path: `/api/v1/${resource}`, resource, operation: 'read', record_id: null,
})

/** jsdom's File lacks Blob.text(); FileReader works everywhere. */
function readText(body: unknown): Promise<string> {
  if (!(body instanceof Blob)) return Promise.resolve(String(body ?? ''))
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result))
    r.onerror = () => reject(r.error)
    r.readAsText(body)
  })
}
