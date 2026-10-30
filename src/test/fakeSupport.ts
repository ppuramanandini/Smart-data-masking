// In-memory stand-in for the Customer Support API (/api/v1/support, /api/v1/notifications) and the two Admin
// endpoints of Task 05, used ONLY by isolated frontend tests through installFakeApi({ routes }). Values are stored
// already masked, the way the real server returns them. Role checks (support:work, approvers), CSRF on writes and
// the dual-approval rules are mirrored so the pages can be driven through success and failure paths. The real
// enforcement is tested against MySQL by pytest (backend/tests/mysql/test_mysql_support.py and friends).

import type { FakeRoute } from './fakeApi'
import type { AccessRequest, AssistResult, NotificationItem, Task } from '../services/support'

const NOW = '2026-10-29T09:00:00'
const json = (status: number, body: unknown) => new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const err = (status: number, code: string, detail: string, extra: Record<string, unknown> = {}) => json(status, { ...extra, detail, code })

const card = (ref: string, name: string) => ({
  ref, name, phone: '••••••3210', email: 'r••••@example.test',
  strategies: { customer_ref: 'none', full_name: 'name', phone: 'phone', email: 'email' },
})

export function makeTask(id: number, patch: Partial<Task> = {}): Task {
  return {
    id, customer_id: 100 + id, customer: card(`CUS-50${String(id).padStart(2, '0')}`, `R••• K••••`), customer_restricted_reason: null,
    ticket_id: null, parent_task_id: null, task_type: 'call', status: 'new', priority: 'high', title: `Call customer ${id}`,
    due_at: '2026-10-29T11:00:00', completed_at: null, created_at: NOW, updated_at: NOW, note_count: 0, ...patch,
  }
}

export interface FakeSupportState {
  tasks: Task[]
  notes: { id: number; task_id: number; customer_id: number; text: string }[]
  requests: AccessRequest[]
  notifications: NotificationItem[]
  activity: { id: number; occurred_at: string; event_type: string; outcome: 'success' | 'denied' | 'failure'; resource: string | null; operation: string | null; record_id: string | null; reason: string | null; request_id: string | null }[]
  assist: Partial<AssistResult> | null
  failNext: { status: number; code: string; detail: string; path?: string } | null
  calls: { method: string; path: string; query: string; body: unknown }[]
  approverDecided: Record<number, number[]>
}

const SOURCES = [{
  id: 'nishjay_business', label: 'NISHJAY business data (MySQL)', synthetic: true,
  description: "The application's own MySQL business tables, holding synthetic demo data or rows an administrator imported. Not a live banking system.",
  tables: [
    { name: 'customers', label: 'Customers', visible_columns: 4, columns: [
      { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'customer_ref', kind: 'code', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'full_name', kind: 'name', sensitivity: 'medium', allowed: true, strategy: 'name', searchable: false },
      { field: 'card_number', kind: 'account', sensitivity: 'high', allowed: true, strategy: 'account', searchable: false },
      { field: 'balance', kind: 'number', sensitivity: 'low', allowed: false, strategy: null, searchable: false },
    ] },
    { name: 'transactions', label: 'Transactions', visible_columns: 3, columns: [
      { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
      { field: 'amount', kind: 'number', sensitivity: null, allowed: true, strategy: 'full', searchable: false },
      { field: 'status', kind: 'code', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
    ] },
  ],
}]

const ROWS: Record<string, Record<string, unknown>[]> = {
  customers: [
    { id: 101, customer_ref: 'CUS-5001', full_name: 'R••• K••••', card_number: '••••••••••••1111' },
    { id: 102, customer_ref: 'CUS-5002', full_name: 'A•••• D••••', card_number: '••••••••••••5559' },
  ],
  transactions: [{ id: 9001, amount: '••••••', status: 'completed' }],
}
const STRATS: Record<string, Record<string, string>> = {
  customers: { id: 'none', customer_ref: 'none', full_name: 'name', card_number: 'account' },
  transactions: { id: 'none', amount: 'full', status: 'none' },
}

const EXPLAIN = (f: string, allowed: boolean, strategy: string | null) => ({
  field: f, kind: 'code', sensitivity: f === 'card_number' ? 'high' : null, allowed, strategy, reveal_first: null, reveal_last: strategy === 'account' ? 4 : null,
  reason: allowed ? 'allowed' : 'no_field_rule', rule_id: allowed ? 7 : null, searchable: strategy === 'none',
  explanation: allowed ? (strategy === 'account' ? 'Number masked: only the last 4 character(s) are shown.' : 'Shown in full: an administrator rule allows this field unmasked for your role.')
    : 'No policy rule covers this field for your role, so it is denied (default deny).',
  classification: f === 'card_number' ? 'Classified as high-sensitivity personal data.' : 'Not classified as personal data.',
})

export function makeRequest(id: number, patch: Partial<AccessRequest> = {}): AccessRequest {
  return {
    id, requester_user_id: 2, resource: 'customers', record_id: 101, fields: ['phone'], reason: 'Customer disputes a charge.', ticket_id: null,
    requested_minutes: 30, status: 'pending', requested_at: NOW, approver1_user_id: null, approver1_decision: null, approver1_at: null,
    approver2_user_id: null, approver2_decision: null, approver2_at: null, decision_reason: null, granted_at: null, expires_at: null,
    revoked_at: null, revoked_by_user_id: null, approvals: 0, active: false, seconds_remaining: 0,
    requester_email: 'support@nishjay.demo', requester_name: 'Sunita Rao', ...patch,
  }
}

const STAGES = (model: 'done' | 'skipped' | 'failed') => [
  { key: 'detect', label: 'PII detection', status: 'done', detail: '1 card, 1 person' },
  { key: 'tokenize', label: 'Token replacement', status: 'done', detail: '2 placeholder(s); mapping kept in server memory for this request only' },
  { key: 'model', label: 'Sanitised model request', status: model, detail: model === 'skipped' ? 'no AI model is configured; a local template was used, nothing was sent' : 'sanitised text sent to fake' },
  { key: 'validate', label: 'Response validation', status: model === 'failed' ? 'pending' : 'done', detail: '' },
  { key: 'restore', label: 'Approved local restoration', status: model === 'failed' ? 'pending' : 'done', detail: '' },
  { key: 'ready', label: 'Ready for human review', status: model === 'failed' ? 'pending' : 'done', detail: '' },
]

export function fakeSupport(seed: Partial<Pick<FakeSupportState, 'tasks' | 'requests' | 'notifications'>> = {}) {
  const state: FakeSupportState = {
    tasks: seed.tasks ?? [makeTask(1), makeTask(2, { task_type: 'email', priority: 'low', due_at: '2026-10-31T10:00:00' })],
    notes: [],
    requests: seed.requests ?? [],
    notifications: seed.notifications ?? [
      { id: 1, category: 'assignment', message: 'New call task T-1 assigned to you (customer #101, high priority).', link_type: 'task', link_id: 1, created_at: NOW, read_at: null },
      { id: 2, category: 'access_decision', message: 'Access request #5 was rejected. No access was granted.', link_type: 'access_request', link_id: 5, created_at: NOW, read_at: '2026-10-29T09:05:00' },
    ],
    activity: [
      { id: 41, occurred_at: NOW, event_type: 'blind_check', outcome: 'success', resource: 'customers', operation: 'verify', record_id: '101', reason: 'card_last4_match:v1:true', request_id: 'abc' },
      { id: 40, occurred_at: NOW, event_type: 'data_access', outcome: 'denied', resource: 'customers', operation: 'read', record_id: null, reason: 'filter_not_permitted', request_id: 'abd' },
    ],
    assist: null,
    failNext: null,
    calls: [],
    approverDecided: {},
  }
  let nextId = 500

  const route: FakeRoute = ({ method, url, body, csrfOk, role }) => {
    const p = url.pathname
    const isSupport = p.startsWith('/api/v1/support/')
    const isNotes = p.startsWith('/api/v1/notifications')
    const isApprove = p.startsWith('/api/v1/admin/access-approvals') || p.startsWith('/api/v1/admin/support-tasks')
    if (!isSupport && !isNotes && !isApprove) return undefined
    state.calls.push({ method, path: p, query: url.search, body })
    if (!role) return err(401, 'not_authenticated', 'Please sign in to continue.')
    if (isSupport && role !== 'support') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (isApprove && role !== 'admin') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (method !== 'GET' && !csrfOk) return err(403, 'csrf_failed', 'Security check failed. Reload the page and try again.')
    if (state.failNext && (!state.failNext.path || p.endsWith(state.failNext.path))) {
      const f = state.failNext
      state.failNext = null
      return err(f.status, f.code, f.detail)
    }
    const S = '/api/v1/support'
    const b = (body ?? {}) as Record<string, unknown>
    const open = (t: Task) => t.status !== 'completed'

    if (p === `${S}/overview` && method === 'GET') {
      return json(200, {
        metrics: { assigned_today: state.tasks.filter((t) => t.due_at.startsWith('2026-10-29')).length, follow_ups_pending: state.tasks.filter((t) => t.task_type === 'follow_up' && open(t)).length,
          new_cases: state.tasks.filter((t) => t.status === 'new').length, open_tasks: state.tasks.filter(open).length, overdue: 0,
          access_requests: state.requests.filter((r) => r.status === 'pending').length },
        queue: state.tasks.filter(open), notifications: state.notifications.slice(0, 5), unread_count: state.notifications.filter((n) => !n.read_at).length,
        as_of: NOW, day_start: '2026-10-29T00:00:00',
      })
    }
    if (p === `${S}/tasks` && method === 'GET') {
      const f = url.searchParams.get('filter') ?? 'all'
      const day = url.searchParams.get('day')
      let items = state.tasks.filter((t) => (f === 'completed' ? t.status === 'completed' : f === 'new' ? t.status === 'new' : open(t) && (f === 'all' || t.task_type === f)))
      if (day) items = items.filter((t) => t.due_at.startsWith(day))
      return json(200, { items, limit: 25, offset: 0, has_more: false })
    }
    const tm = p.match(/^\/api\/v1\/support\/tasks\/(\d+)(?:\/(notes|complete|status|follow-up))?$/)
    if (tm) {
      const t = state.tasks.find((x) => x.id === Number(tm[1]))
      if (!t) return err(404, 'not_found', 'Task not found.')
      if (!tm[2] && method === 'GET') {
        return json(200, { ...t, ticket: null, ticket_restricted_reason: null,
          notes: state.notes.filter((n) => n.customer_id === t.customer_id).map((n) => ({ id: n.id, created_at: NOW, task_id: n.task_id, by_me: true, author_user_id: 2, text: n.text, text_restricted_reason: null })) })
      }
      if (tm[2] === 'notes') {
        const text = String(b.text ?? '').trim()
        if (!text || text.length > 2000) return err(422, 'invalid_request', 'Invalid request.', { errors: [{ loc: ['text'], code: 'length', message: '1-2000 characters' }] })
        const id = nextId++
        state.notes.push({ id, task_id: t.id, customer_id: t.customer_id, text: text.replace(/\d{6,}/g, '[ACCOUNT]') })
        t.note_count += 1
        return json(201, { id, task_id: t.id, created_at: NOW })
      }
      if (tm[2] === 'complete') {
        if (t.status === 'completed') return err(409, 'conflict', 'This task is already completed.')
        t.status = 'completed'; t.completed_at = NOW
        return new Response(null, { status: 204 })
      }
      if (tm[2] === 'status') { t.status = b.status as Task['status']; return new Response(null, { status: 204 }) }
      if (tm[2] === 'follow-up') {
        const id = nextId++
        state.tasks.push(makeTask(id, { task_type: 'follow_up', customer_id: t.customer_id, due_at: String(b.due_at), parent_task_id: t.id }))
        return json(201, { id, due_at: b.due_at, parent_task_id: t.id })
      }
    }
    if (p === `${S}/sources`) return json(200, SOURCES)
    if (p === `${S}/records` && method === 'GET') {
      const table = url.searchParams.get('table') ?? ''
      if (!ROWS[table]) return err(404, 'not_found', 'No such data source or table for your role.')
      const field = url.searchParams.get('field')
      if (field === 'full_name') return err(403, 'filter_not_permitted', 'You cannot filter on that field.')
      const value = url.searchParams.get('value')
      const items = ROWS[table].filter((r) => !field || String(r[field]) === value)
      return json(200, { source: 'nishjay_business', table, columns: Object.keys(STRATS[table]), strategies: STRATS[table], items, limit: 25, offset: 0, has_more: false })
    }
    const rm = p.match(/^\/api\/v1\/support\/records\/nishjay_business\/(\w+)\/(\d+)$/)
    if (rm) {
      const row = ROWS[rm[1]]?.find((r) => r.id === Number(rm[2]))
      if (!row) return err(404, 'not_found', 'Record not found.')
      const grant = state.requests.find((r) => r.active && r.record_id === row.id)
      return json(200, {
        source: 'nishjay_business', table: rm[1], record_id: row.id, item: row, strategies: STRATS[rm[1]],
        fields: [...Object.keys(STRATS[rm[1]]).map((f) => EXPLAIN(f, true, STRATS[rm[1]][f])), EXPLAIN('balance', false, null)],
        granted: grant ? { phone: '+91 98765 43210' } : {}, grants: grant ? [{ id: grant.id, fields: grant.fields, expires_at: grant.expires_at }] : [],
        related: rm[1] === 'customers' ? { cases: { items: [], restricted_reason: null }, notes: { items: [], restricted_reason: 'no_policy' } } : {},
        customer_id: row.id, assigned_to_me: row.id === 101,
      })
    }
    const mm = p.match(/^\/api\/v1\/support\/masking\/(\w+)$/)
    if (mm) {
      if (!STRATS[mm[1]]) return err(404, 'not_found', 'No such data source or table for your role.')
      return json(200, { table: mm[1], fields: [...Object.keys(STRATS[mm[1]]).map((f) => EXPLAIN(f, true, STRATS[mm[1]][f])), EXPLAIN('balance', false, null)] })
    }
    if (p === `${S}/blind-checks/rules`) {
      return json(200, [
        { id: 'card_last4_match', version: 1, name: 'Card ending matches', description: 'TRUE if the card on file ends with the 4 digits the customer states.', resource: 'customers', input: 'digits4', input_label: 'Last 4 digits stated by the customer' },
        { id: 'kyc_verified', version: 1, name: 'KYC verified', description: 'TRUE if a KYC document is verified.', resource: 'customers', input: null, input_label: null },
      ])
    }
    if (p === `${S}/blind-checks` && method === 'POST') {
      if (b.rule_id === 'card_last4_match' && !/^\d{4}$/.test(String(b.value ?? ''))) return err(422, 'invalid_request', 'Invalid request.')
      const result = b.rule_id === 'card_last4_match' ? b.value === '1111' : false
      return json(200, { rule_id: b.rule_id, rule_name: b.rule_id === 'kyc_verified' ? 'KYC verified' : 'Card ending matches', rule_version: 1, customer_id: b.customer_id,
        result, status: 'completed', reason_code: String(result), executed_at: NOW, audit_event_id: 77 })
    }
    if (p === `${S}/access-requests/requestable`) return json(200, [{ resource: 'customers', fields: ['customer_ref', 'full_name', 'phone', 'email', 'card_number'] }, { resource: 'transactions', fields: ['amount'] }])
    if (p === `${S}/access-requests` && method === 'GET') {
      const st = url.searchParams.get('status')
      return json(200, { items: state.requests.filter((r) => !st || r.status === st), limit: 20, offset: 0, has_more: false })
    }
    if (p === `${S}/access-requests` && method === 'POST') {
      const minutes = Number(b.minutes)
      if (!(minutes >= 1 && minutes <= 30)) return err(422, 'invalid_request', 'Invalid request.', { errors: [{ loc: ['minutes'], code: 'range', message: '1-30 minutes' }] })
      if (b.record_id !== 101) return err(404, 'not_found', 'Record not found among the customers assigned to you.')
      const r = makeRequest(nextId++, { resource: String(b.table), record_id: Number(b.record_id), fields: b.fields as string[], reason: String(b.reason), requested_minutes: minutes })
      state.requests.unshift(r)
      return json(201, r)
    }
    const wm = p.match(/^\/api\/v1\/support\/access-requests\/(\d+)\/revoke$/)
    if (wm) {
      const r = state.requests.find((x) => x.id === Number(wm[1]))
      if (!r) return err(404, 'not_found', 'Access request not found.')
      Object.assign(r, { status: 'revoked', active: false, seconds_remaining: 0, revoked_at: NOW })
      return json(200, r)
    }
    if (p === `${S}/assistant/status`) return json(200, { model_configured: false, model: null, detector: 'deterministic patterns + pattern-based names (not NER)', email_service: null })
    if (p === `${S}/assistant` && method === 'POST') {
      const mode = b.mode as AssistResult['mode']
      const base: AssistResult = mode === 'draft_email'
        ? { mode, status: 'completed', stages: STAGES('skipped') as AssistResult['stages'], sanitized_prompt: 'Draft a reply to [PERSON_1] about card [CARD_1].', output: 'Dear Ravi Kumar,\n\nWe are following up about your card ••••••••••••1111.\n\nKind regards,\nNISHJAY Customer Support',
          engine: 'local_template', detections: { CARD: 1, PERSON: 1 }, warnings: [], created_at: NOW, sent: false }
        : { mode, status: 'model_unavailable', stages: STAGES('skipped').map((s, i) => (i > 2 ? { ...s, status: 'pending', detail: '' } : s)) as AssistResult['stages'],
          sanitized_prompt: 'Explain masking for [PERSON_1].', output: null, engine: null, detections: { PERSON: 1 }, warnings: [], created_at: NOW, sent: false }
      return json(200, { ...base, ...(state.assist ?? {}) })
    }
    if (p === `${S}/activity`) {
      const q = url.searchParams.get('q')
      const o = url.searchParams.get('outcome')
      return json(200, { items: state.activity.filter((a) => (!q || a.event_type.startsWith(q)) && (!o || a.outcome === o)), next_before_id: null })
    }
    if (p === '/api/v1/notifications' && method === 'GET') {
      const unread = url.searchParams.get('unread_only') === 'true'
      const items = state.notifications.filter((n) => !unread || !n.read_at)
      return json(200, { items, unread_count: state.notifications.filter((n) => !n.read_at).length, has_more: false })
    }
    const nm = p.match(/^\/api\/v1\/notifications\/(\d+)\/read$/)
    if (nm) {
      const n = state.notifications.find((x) => x.id === Number(nm[1]))
      if (!n) return err(404, 'not_found', 'Notification not found.')
      n.read_at = NOW
      return new Response(null, { status: 204 })
    }
    if (p === '/api/v1/notifications/read-all') {
      const unread = state.notifications.filter((n) => !n.read_at)
      unread.forEach((n) => { n.read_at = NOW })
      return json(200, { marked: unread.length })
    }
    // ---------------- admin side
    if (p === '/api/v1/admin/access-approvals' && method === 'GET') {
      const st = url.searchParams.get('status')
      return json(200, { items: state.requests.filter((r) => !st || r.status === st), limit: 20, offset: 0, has_more: false })
    }
    const dm = p.match(/^\/api\/v1\/admin\/access-approvals\/(\d+)\/(decision|revoke)$/)
    if (dm) {
      const r = state.requests.find((x) => x.id === Number(dm[1]))
      if (!r) return err(404, 'not_found', 'Access request not found.')
      const me = 1 // the fake admin's user id
      if (dm[2] === 'revoke') { Object.assign(r, { status: 'revoked', active: false }); return json(200, r) }
      if (r.status !== 'pending') return err(409, 'conflict', `This request is already ${r.status}.`)
      if ((state.approverDecided[r.id] ?? []).includes(me)) return err(409, 'conflict', 'You have already decided on this request. A second, different approver is required.')
      state.approverDecided[r.id] = [...(state.approverDecided[r.id] ?? []), me]
      if (b.decision === 'reject') Object.assign(r, { status: 'rejected', approver1_user_id: me, approver1_decision: 'reject' })
      else Object.assign(r, { approver1_user_id: me, approver1_decision: 'approve', approvals: 1 })
      return json(200, r)
    }
    if (p === '/api/v1/admin/support-tasks' && method === 'GET') return json(200, { items: [], limit: 25, offset: 0, has_more: false })
    if (p === '/api/v1/admin/support-tasks' && method === 'POST') {
      if (!b.assignee_user_id) return err(422, 'invalid_request', 'The assignee must be an active Customer Support Agent.')
      return json(201, { id: nextId++ })
    }
    return err(404, 'not_found', 'Not Found')
  }
  return { state, route }
}
