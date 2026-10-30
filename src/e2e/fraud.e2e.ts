// @vitest-environment node
//
// LIVE end-to-end check of the Fraud Investigator workspace (Task 08): the frontend's own API clients
// (src/services/fraud.ts, admin.ts, api.ts) against the real FastAPI backend, its in-process investigation worker and
// the MySQL *_test database, through the Vite dev-server proxy. No fakes: the worker really executes the workflow,
// the Knowledge Base really extracts and indexes the document, and the event stream is read over the proxy.
//
//   (backend)  E2E_PASSWORD=... python scripts/e2e_server.py prepare && python scripts/e2e_server.py serve
//   (vite)     NISHJAY_API_URL=http://127.0.0.1:8010 npm run dev -- --host 127.0.0.1 --port 5199 --strictPort
//   (test)     E2E_BASE_URL=http://127.0.0.1:5199 E2E_BACKEND_URL=http://127.0.0.1:8010 E2E_PASSWORD=... npm run test:e2e

import { beforeAll, describe, expect, it } from 'vitest'
import { api, ApiError, setCsrfToken } from '../services/api'
import { adminApi, type PolicyInput, type RoleCode } from '../services/admin'
import { fraudAdminApi, fraudApi, knowledgeApi, newKey, type Batch, type Execution } from '../services/fraud'

const ENV = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const BASE = ENV.E2E_BASE_URL ?? ''
const BACKEND = ENV.E2E_BACKEND_URL ?? ''
const PASSWORD = ENV.E2E_PASSWORD ?? ''
const run = BASE && BACKEND && PASSWORD ? describe : describe.skip
const realFetch = globalThis.fetch
const RUN = Date.now().toString(36).toUpperCase().slice(-6)
const ref = (p: string, n: number) => `${p}-F${RUN}${n}`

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
  try { await p } catch (e) { if (e instanceof ApiError) return e; throw e }
  throw new Error('expected the request to fail')
}
const csv = (...lines: string[]) => new Blob([lines.join('\r\n') + '\r\n'], { type: 'text/csv' })
/** Upload + import one CSV; a rejection reports the server's problem list (codes and locations only). */
async function importCsv(resource: string, name: string, body: Blob, filename: string) {
  try {
    await adminApi.importDataset((await adminApi.upload(resource, name, body, filename)).dataset.id)
  } catch (e) {
    if (e instanceof ApiError) throw new Error(`${resource} import rejected: ${JSON.stringify(e.details.errors?.slice(0, 5))}`)
    throw e
  }
}
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
async function until<T>(load: () => Promise<T>, done: (v: T) => boolean, ms = 45_000): Promise<T> {
  const end = Date.now() + ms
  for (;;) {
    const v = await load()
    if (done(v)) return v
    if (Date.now() > end) throw new Error('timed out waiting for the backend worker')
    await sleep(500)
  }
}
async function ensureRule(input: Omit<PolicyInput, 'operation' | 'effect' | 'description'>) {
  const existing = (await adminApi.policies({ role: input.role, resource: input.resource, field: input.field, operation: 'read' })).items[0]
  const rule = existing
    ? await adminApi.updatePolicy(existing.id, { effect: 'allow', strategy: input.strategy, reveal_first: input.reveal_first, reveal_last: input.reveal_last })
    : await adminApi.createPolicy({ ...input, operation: 'read', effect: 'allow', description: 'E2E Task 08' })
  if (!rule.is_active) await adminApi.setPolicyActive(rule.id, true)
}
const none = (role: RoleCode, resource: string, fields: string[]) => Promise.all(fields.map((field) => ensureRule({ role, resource, field, strategy: 'none', reveal_first: null, reveal_last: null })))

run('Fraud Investigator workspace against the real backend, worker and MySQL test database', () => {
  let admin: Actor
  let fraud: Actor
  let users: Record<string, number>
  const cases: Record<'clean' | 'geo' | 'high', number> = { clean: 0, geo: 0, high: 0 }
  let executionId = 0

  beforeAll(async () => {
    const health = (await (await realFetch(new URL('/health', BACKEND))).json()) as { environment?: string }
    if (health.environment !== 'test') throw new Error(`E2E_BACKEND_URL is not the APP_ENV=test e2e server (got ${health.environment}); refusing.`)
    installJarFetch()
    admin = await signIn('e2e.admin@nishjay.test')
    users = Object.fromEntries((await adminApi.users({ q: 'e2e.', limit: 25 })).items.map((u) => [u.email, u.id]))
    // Synthetic data through the real Task 04 import: customers, then transactions, then fraud alerts (ids by reference).
    await importCsv('customers', `E2E fraud customers ${RUN}`, csv(
      'customer_ref,full_name,phone,email,account_number,card_number,balance,segment,risk_level',
      `${ref('CUS', 1)},Kiran Rao,+91 98111 22233,kiran.${RUN.toLowerCase()}@example.test,123412341234,,500.00,retail,low`,
      `${ref('CUS', 2)},Meena Shah,+91 98222 33344,meena.${RUN.toLowerCase()}@example.test,567856785678,,900.00,premium,medium`,
    ), `fc-${RUN}.csv`)
    await none('admin', 'customers', ['id', 'customer_ref'])
    await none('admin', 'transactions', ['id', 'txn_ref'])
    await none('admin', 'fraud_alerts', ['id', 'alert_ref'])
    const cust = (await api<{ items: { id: number; customer_ref: string }[] }>('/customers', { query: { limit: 100 } })).items
    const c1 = cust.find((c) => c.customer_ref === ref('CUS', 1))!.id
    const c2 = cust.find((c) => c.customer_ref === ref('CUS', 2))!.id
    await importCsv('transactions', `E2E fraud txns ${RUN}`, csv(
      'txn_ref,customer_id,txn_type,channel,amount,currency,counterparty,status,is_flagged,occurred_at',
      `${ref('TXN', 1)},${c1},debit,card,5000.00,INR,Lotus Grocers,completed,1,2026-10-01 14:10:00`,
      `${ref('TXN', 2)},${c2},debit,rtgs,450000.00,INR,SkyHigh Airways,completed,1,2026-10-02 02:15:00`,
    ), `ft-${RUN}.csv`)
    const txns = (await api<{ items: { id: number; txn_ref: string }[] }>('/transactions', { query: { limit: 100 } })).items
    const t1 = txns.find((t) => t.txn_ref === ref('TXN', 1))!.id
    const t2 = txns.find((t) => t.txn_ref === ref('TXN', 2))!.id
    await importCsv('fraud_alerts', `E2E fraud alerts ${RUN}`, csv(
      'alert_ref,transaction_id,customer_id,alert_type,risk_score,severity,status,investigation_status,detected_at',
      `${ref('FRA', 1)},${t1},${c1},merchant_risk,30,low,open,not_started,2026-10-01 15:00:00`,
      `${ref('FRA', 2)},${t2},${c2},geo_anomaly,60,medium,open,not_started,2026-10-02 03:00:00`,
      `${ref('FRA', 3)},${t2},${c2},high_value,70,medium,open,not_started,2026-10-02 03:05:00`,
    ), `fa-${RUN}.csv`)
    const alerts = (await api<{ items: { id: number; alert_ref: string }[] }>('/fraud-alerts', { query: { limit: 100 } })).items
    // The fraud investigator's policy: alerts and transactions unmasked (the checks compute on them), identity masked.
    await none('fraud', 'fraud_alerts', ['id', 'alert_ref', 'transaction_id', 'customer_id', 'alert_type', 'risk_score', 'severity', 'status', 'investigation_status', 'detected_at'])
    await none('fraud', 'transactions', ['id', 'txn_ref', 'customer_id', 'txn_type', 'channel', 'amount', 'currency', 'counterparty', 'status', 'is_flagged', 'occurred_at'])
    await none('fraud', 'customers', ['id', 'customer_ref'])
    await ensureRule({ role: 'fraud', resource: 'customers', field: 'phone', strategy: 'phone', reveal_first: null, reveal_last: 4 })
    const idOf = (n: number) => alerts.find((a) => a.alert_ref === ref('FRA', n))!.id
    const created = await api<{ case_ids: number[] }>('/admin/fraud-cases', { method: 'POST', body: { alert_ids: [idOf(1), idOf(2), idOf(3)], assign: 'none', confirm: true } })
    ;[cases.clean, cases.geo, cases.high] = created.case_ids
    for (const id of created.case_ids) await fraudAdminApi.update(id, { assigned_to_user_id: users['e2e.fraud@nishjay.test'] })
    fraud = await signIn('e2e.fraud@nishjay.test')
  })

  it('1. other roles are refused by the server; the investigator sees the assigned tickets with server eligibility', async () => {
    const support = await signIn('e2e.support@nishjay.test')
    expect((await fails(fraudApi.cases({}))).status).toBe(403)
    expect((await fails(knowledgeApi.list({}))).status).toBe(403)
    use(admin)
    expect((await fails(fraudApi.execute(cases.clean, newKey('admin')))).status).toBe(403) // oversight, never execution
    use(fraud)
    const page = await fraudApi.cases({ limit: 100 })
    const label = Object.fromEntries(page.items.map((c) => [c.id, c.eligibility.label]))
    expect(label[cases.clean]).toBe('agent_executable')
    expect(label[cases.geo]).toBe('human_required')
    expect(label[cases.high]).toBe('agent_executable')
    expect(support.cookie).not.toBe(fraud.cookie)
  })

  it('2. a policy document is uploaded, processed by the worker and retrievable with a citation', async () => {
    use(fraud)
    const text = 'FRAUD INVESTIGATION POLICY\n\nMerchant risk alerts\nA merchant risk fraud alert of low severity may be closed by the automated investigation when every mandatory check passes and no risk indicator is found.\n\nHigh value transactions\nA high value debit requires human review and escalation.\n'
    const r = await knowledgeApi.upload(new File([text], `policy-${RUN}.txt`, { type: 'text/plain' }), 'fraud_policy', `E2E Fraud Policy ${RUN}`)
    expect(r.document.status).toBe('uploaded')
    const d = await until(() => knowledgeApi.get(r.document.id), (x) => x.document.status === 'indexed' || x.document.status === 'failed')
    expect(d.document.status).toBe('indexed')
    expect(d.document.chunk_count).toBeGreaterThan(0)
    const hits = await knowledgeApi.search('merchant risk alert automated investigation')
    expect(hits.hits[0].title).toBe(`E2E Fraud Policy ${RUN}`)
    expect((await fails(knowledgeApi.upload(new File(['MZ'], 'tool.exe'), 'other'))).details.reason).toBe('unsupported_type')
  })

  it('3. Agent Execute runs on the server; the persisted events stream over SSE through the proxy', async () => {
    use(fraud)
    const key = newKey('e2e')
    const queued = await fraudApi.execute(cases.clean, key)
    expect(['queued', 'running', 'completed']).toContain(queued.status)
    expect((await fraudApi.execute(cases.clean, key)).id).toBe(queued.id) // idempotent
    executionId = queued.id
    const ex: Execution = await until(() => fraudApi.execution(queued.id), (x) => ['completed', 'failed', 'cancelled'].includes(x.status))
    expect(ex.status).toBe('completed')
    expect(ex.outcome).toBe('agent_resolved')
    expect(ex.result?.citations?.[0].title).toBe(`E2E Fraud Policy ${RUN}`)
    const types = ex.events.map((e) => e.event_type)
    for (const t of ['execution.started', 'evidence.loaded', 'knowledge.retrieval.completed', 'check.completed', 'evaluation.completed', 'ticket.updated', 'execution.completed']) expect(types).toContain(t)
    const res = await realFetch(new URL(`/api/v1/fraud/executions/${queued.id}/events`, BASE), { headers: { Cookie: fraud.cookie, Accept: 'text/event-stream' } })
    expect(res.status).toBe(200)
    expect(res.headers.get('content-type')).toContain('text/event-stream')
    const body = await res.text()
    expect(body).toContain('event: execution.started')
    expect(body).toContain('event: execution.completed')
    expect(body).toContain('event: end')
    expect(body).not.toMatch(/Kiran|98111/)
    expect((await fraudApi.case(cases.clean)).status).toBe('agent_resolved')
  })

  it('4. a mixed batch excludes the human-required ticket and runs the rest sequentially', async () => {
    use(fraud)
    expect((await fails(fraudApi.execute(cases.geo, newKey('geo')))).status).toBe(409)
    const plan = await fraudApi.validateBatch([cases.geo, cases.high])
    expect(plan.eligible).toBe(1)
    expect(plan.excluded.map((x) => x.reason)).toEqual(['no_location_or_device_data'])
    const started = await fraudApi.startBatch([cases.geo, cases.high], newKey('batch'))
    const b: Batch = await until(() => fraudApi.batch(started.id), (x) => x.status === 'completed' || x.status === 'cancelled')
    expect(b.status).toBe('completed')
    expect(b.summary.executed).toBe(1)
    expect(b.summary.skipped).toBe(1)
    expect(b.summary.escalated + b.summary.human_review).toBe(1) // a 4.5 lakh debit at 02:15 to a travel merchant is not auto-closed
  })

  it('5. the actions are in the audit log and the investigator was notified', async () => {
    use(admin)
    const events = await adminApi.auditEvents({ limit: 200 })
    const types = new Set(events.map((e) => e.event_type))
    for (const t of ['investigation_run', 'batch_run', 'knowledge_document', 'case_updated']) expect(types).toContain(t)
    use(fraud)
    const activity = await fraudApi.activity({ action: 'investigation_run', limit: 50 })
    expect(activity.items.some((i) => i.record_id === String(executionId))).toBe(true)
  })
})
