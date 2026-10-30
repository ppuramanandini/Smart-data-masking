// @vitest-environment node
//
// LIVE end-to-end check of the Customer Support workspace (Task 05): the frontend's own API clients
// (src/services/support.ts, admin.ts, api.ts) against the real FastAPI backend and the MySQL *_test database,
// through the Vite dev-server proxy. No fakes. Same harness and safety checks as admin.e2e.ts:
//
//   (backend)  E2E_PASSWORD=... python scripts/e2e_server.py prepare && python scripts/e2e_server.py serve
//   (vite)     NISHJAY_API_URL=http://127.0.0.1:8010 npm run dev -- --host 127.0.0.1 --port 5199 --strictPort
//   (test)     E2E_BASE_URL=http://127.0.0.1:5199 E2E_BACKEND_URL=http://127.0.0.1:8010 E2E_PASSWORD=... npm run test:e2e
//
// Not covered here (the live server cannot be given a fake clock or a fake model): the 30-minute expiry and the
// "model receives only sanitised text" proof. Both are tested against MySQL with a controllable clock / recording
// model in backend/tests/mysql/test_mysql_access_requests.py and test_mysql_ai_gateway.py.

import { beforeAll, describe, expect, it } from 'vitest'
import { api, ApiError, setCsrfToken } from '../services/api'
import { adminApi, type PolicyInput } from '../services/admin'
import { approvalsApi, notificationsApi, supportApi } from '../services/support'

const ENV = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const BASE = ENV.E2E_BASE_URL ?? ''
const BACKEND = ENV.E2E_BACKEND_URL ?? ''
const PASSWORD = ENV.E2E_PASSWORD ?? ''
const run = BASE && BACKEND && PASSWORD ? describe : describe.skip
const realFetch = globalThis.fetch
const RUN = Date.now().toString(36).toUpperCase().slice(-6)
const REF = (n: number) => `CUS-9${String(parseInt(RUN, 36) % 1000).padStart(3, '0')}${n}`
const CARD = '4111111111111111'
const PHONE = '+91 98765 43210'

interface Actor { cookie: string; csrf: string }
let current: Actor = { cookie: '', csrf: '' }
function installJarFetch() {
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), BASE)
    const headers = new Headers(init.headers)
    if (current.cookie) headers.set('Cookie', current.cookie)
    const res = await realFetch(url, { ...init, headers, redirect: 'manual' })
    const set = res.headers.get('set-cookie')
    if (set) current.cookie = set.split(';')[0]
    return res
  }) as typeof fetch
}
async function signIn(email: string): Promise<Actor> {
  current = { cookie: '', csrf: '' }
  const s = await api<{ csrf_token: string }>('/auth/login', { method: 'POST', body: { email, password: PASSWORD } })
  current.csrf = s.csrf_token
  setCsrfToken(s.csrf_token)
  return current
}
function use(a: Actor) {
  current = a
  setCsrfToken(a.csrf)
}
const fails = async (p: Promise<unknown>): Promise<ApiError> => {
  try {
    await p
  } catch (e) {
    if (e instanceof ApiError) return e
    throw e
  }
  throw new Error('expected the request to fail')
}

async function ensureRule(input: Omit<PolicyInput, 'operation' | 'effect' | 'description'>) {
  const existing = (await adminApi.policies({ role: input.role, resource: input.resource, field: input.field, operation: 'read' })).items[0]
  const body = { ...input, operation: 'read' as const, effect: 'allow' as const, description: 'E2E Task 05' }
  const rule = existing ? await adminApi.updatePolicy(existing.id, { effect: 'allow', strategy: input.strategy, reveal_first: input.reveal_first, reveal_last: input.reveal_last }) : await adminApi.createPolicy(body)
  if (!rule.is_active) await adminApi.setPolicyActive(rule.id, true)
}

run('Customer Support workspace against the real backend and MySQL test database', () => {
  let admin: Actor
  let admin2: Actor
  let support: Actor
  let users: Record<string, number>
  let customerId: number
  let taskId: number

  beforeAll(async () => {
    const health = (await (await realFetch(new URL('/health', BACKEND))).json()) as { environment?: string }
    if (health.environment !== 'test') throw new Error(`E2E_BACKEND_URL is not the APP_ENV=test e2e server (got ${health.environment}); refusing.`)
    installJarFetch()
    admin = await signIn('e2e.admin@nishjay.test')
    users = Object.fromEntries((await adminApi.users({ q: 'e2e.', limit: 25 })).items.map((u) => [u.email, u.id]))
    // Synthetic customers through the real Task 04 import, then explicit policies (no defaults exist).
    const header = 'customer_ref,full_name,phone,email,account_number,card_number,balance,segment,risk_level'
    const body = new Blob([[header, `${REF(1)},Ravi Kumar,${PHONE},ravi.${RUN.toLowerCase()}@example.test,123456789012,${CARD},52000.50,retail,low`,
      `${REF(2)},Anita Desai,+91 91234 56789,anita.${RUN.toLowerCase()}@example.test,998877665544,5500005555555559,10.00,retail,low`].join('\r\n') + '\r\n'], { type: 'text/csv' })
    const up = await adminApi.upload('customers', `E2E support ${RUN}`, body, `support-${RUN}.csv`)
    await adminApi.importDataset(up.dataset.id)
    for (const [field, strategy, first, last] of [['id', 'none', null, null], ['customer_ref', 'none', null, null], ['full_name', 'name', 1, null],
      ['phone', 'phone', null, 4], ['email', 'email', 1, null], ['card_number', 'account', null, 4]] as const) {
      await ensureRule({ role: 'support', resource: 'customers', field, strategy, reveal_first: first, reveal_last: last })
    }
    for (const field of ['id', 'customer_id', 'note_text'] as const) {
      await ensureRule({ role: 'support', resource: 'crm_notes', field, strategy: field === 'note_text' ? 'sanitize' : 'none', reveal_first: null, reveal_last: null })
    }
    // The administrator learns the new customer's id through the protected data API (admin rule for id/ref only).
    for (const field of ['id', 'customer_ref'] as const) await ensureRule({ role: 'admin', resource: 'customers', field, strategy: 'none', reveal_first: null, reveal_last: null })
    const page = await api<{ items: { id: number; customer_ref: string }[] }>('/customers', { query: { limit: 100 } })
    customerId = page.items.find((c) => c.customer_ref === REF(1))!.id
    const due = new Date(Date.now() + 60 * 60_000).toISOString()
    taskId = (await approvalsApi.assign({ assignee_user_id: users['e2e.support@nishjay.test'], customer_id: customerId, task_type: 'call', priority: 'high',
      title: `E2E call ${RUN} about card ${CARD}`, due_at: due })).id
    admin2 = await signIn('e2e.admin2@nishjay.test')
    support = await signIn('e2e.support@nishjay.test')
  })

  it('1-2. the agent signs in and sees persisted work and the assignment notification', async () => {
    use(support)
    const o = await supportApi.overview()
    expect(o.queue.some((t) => t.id === taskId)).toBe(true)
    expect(o.metrics.open_tasks).toBeGreaterThanOrEqual(1)
    const n = await notificationsApi.list({ limit: 20 })
    expect(n.items.some((i) => i.category === 'assignment' && i.link_id === taskId)).toBe(true)
    const task = (await supportApi.tasks({ filter: 'all' })).items.find((t) => t.id === taskId)!
    expect(task.title).not.toContain(CARD) // sanitised before storage
    expect(task.customer!.ref).toBe(REF(1))
    expect(task.customer!.phone).not.toContain('98765')
  })

  it('3-5. a note is persisted without completing; explicit completion moves the task to Completed', async () => {
    use(support)
    await supportApi.addNote(taskId, `Spoke to customer ${RUN}; new number ${PHONE}.`)
    const detail = await supportApi.task(taskId)
    expect(detail.status).toBe('new')
    const note = detail.notes.find((x) => x.task_id === taskId)!
    expect(note.text).toContain('[PHONE]')
    const rec = await supportApi.record('nishjay_business', 'customers', customerId)
    expect(JSON.stringify(rec.related.notes)).toContain(RUN) // visible in Customer Records
    await supportApi.complete(taskId)
    expect((await supportApi.tasks({ filter: 'all' })).items.some((t) => t.id === taskId)).toBe(false)
    expect((await supportApi.tasks({ filter: 'completed' })).items.some((t) => t.id === taskId)).toBe(true)
  })

  it('6. search returns masked values; searching a masked field is refused', async () => {
    use(support)
    const page = await supportApi.records({ source: 'nishjay_business', table: 'customers', field: 'customer_ref', value: REF(1) })
    expect(page.items).toHaveLength(1)
    expect(JSON.stringify(page)).not.toContain(CARD)
    expect(String(page.items[0].card_number)).toMatch(/1111$/)
    expect((await fails(supportApi.records({ source: 'nishjay_business', table: 'customers', field: 'card_number', value: CARD }))).status).toBe(403)
  })

  it('7. a blind check returns only the Boolean and is audited', async () => {
    use(support)
    const yes = await supportApi.blindCheck({ rule_id: 'card_last4_match', customer_id: customerId, value: '1111' })
    expect(yes.result).toBe(true)
    expect(JSON.stringify(yes)).not.toContain(CARD)
    const act = await supportApi.activity({ q: 'blind' })
    expect(act.items.some((a) => a.id === yes.audit_event_id && a.reason === 'card_last4_match:v1:true')).toBe(true)
  })

  it('8-11. temporary access: one approval is not enough, two distinct approvers grant, revocation ends it', async () => {
    use(support)
    const req = await supportApi.requestAccess({ table: 'customers', record_id: customerId, fields: ['phone'], reason: `E2E ${RUN}: customer disputes a charge.`, minutes: 5 })
    expect(req.status).toBe('pending')
    expect((await fails(approvalsApi.decide(req.id, 'approve'))).status).toBe(403) // the requester is not an approver
    use(admin)
    expect((await approvalsApi.decide(req.id, 'approve')).status).toBe('pending')
    expect((await fails(approvalsApi.decide(req.id, 'approve'))).status).toBe(409) // same approver twice
    use(support)
    expect((await supportApi.record('nishjay_business', 'customers', customerId)).granted).toEqual({})
    use(admin2)
    const granted = await approvalsApi.decide(req.id, 'approve')
    expect(granted.status).toBe('approved')
    expect(granted.seconds_remaining).toBeLessThanOrEqual(5 * 60)
    use(support)
    expect((await supportApi.record('nishjay_business', 'customers', customerId)).granted).toEqual({ phone: PHONE })
    use(admin)
    expect((await approvalsApi.revoke(req.id)).status).toBe('revoked')
    use(support)
    expect((await supportApi.record('nishjay_business', 'customers', customerId)).granted).toEqual({})
    const notes = await notificationsApi.list({ limit: 50 })
    expect(notes.items.some((n) => n.category === 'access_decision' && n.link_id === req.id)).toBe(true)
    expect(notes.items.some((n) => n.category === 'access_expired' && n.link_id === req.id)).toBe(true)
  })

  it('12. the AI gateway sanitises the prompt; without a configured model nothing is sent', async () => {
    use(support)
    const status = await supportApi.assistantStatus()
    const r = await supportApi.assist({ mode: 'draft_email', prompt: `Draft a reply to Ravi Kumar about card ${CARD}, phone ${PHONE}.` })
    expect(r.sanitized_prompt).not.toContain(CARD)
    expect(r.sanitized_prompt).not.toContain('98765')
    expect(r.sanitized_prompt).toContain('[CARD_1]')
    expect(r.output ?? '').not.toContain(CARD)
    if (!status.model_configured) {
      expect(r.engine).toBe('local_template')
      expect(r.stages.find((s) => s.key === 'model')!.status).toBe('skipped')
    }
    expect(r.sent).toBe(false)
  })

  it('13. notifications and activity persist across sessions', async () => {
    const again = await signIn('e2e.support@nishjay.test')
    use(again)
    const n = await notificationsApi.list({ limit: 50 })
    expect(n.items.length).toBeGreaterThan(0)
    const types = new Set((await supportApi.activity({ limit: 100 })).items.map((a) => a.event_type))
    for (const t of ['note_added', 'task_updated', 'blind_check', 'access_requested', 'ai_request']) expect(types.has(t)).toBe(true)
  })

  it('14. admin functionality still works and other roles stay out of the workspace', async () => {
    use(admin)
    expect((await adminApi.overview()).users.total).toBeGreaterThan(0)
    expect((await adminApi.auditEvents({ event_type: 'access_decided', limit: 10 })).length).toBeGreaterThan(0)
    expect((await fails(supportApi.overview())).status).toBe(403)
    const analyst = await signIn('e2e.analyst@nishjay.test')
    use(analyst)
    expect((await fails(supportApi.tasks({}))).status).toBe(403)
    expect((await fails(approvalsApi.list({}))).status).toBe(403)
  })
})
