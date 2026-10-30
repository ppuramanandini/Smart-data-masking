// @vitest-environment node
//
// LIVE end-to-end check of the Data Analyst workspace (Task 06): the frontend's own API clients (src/services/analyst.ts,
// admin.ts, api.ts) against the real FastAPI backend and the MySQL *_test database, through the Vite dev-server proxy.
// No fakes. Same harness and safety checks as admin.e2e.ts (see backend/scripts/e2e_server.py).
//
// Not covered here (no fake clock or model on the live server): the query timeout and the "model receives only sanitised
// text" proof - both are tested against MySQL in backend/tests/mysql/test_mysql_analyst.py. The theme is checked by the
// component tests (no browser automation is run).

import { beforeAll, describe, expect, it } from 'vitest'
import { api, ApiError, setCsrfToken } from '../services/api'
import { adminApi, type PolicyInput } from '../services/admin'
import { analystApi } from '../services/analyst'
import { notificationsApi } from '../services/support'

const ENV = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const BASE = ENV.E2E_BASE_URL ?? ''
const BACKEND = ENV.E2E_BACKEND_URL ?? ''
const PASSWORD = ENV.E2E_PASSWORD ?? ''
const run = BASE && BACKEND && PASSWORD ? describe : describe.skip
const realFetch = globalThis.fetch
const RUN = Date.now().toString(36).toUpperCase().slice(-5)
const CARD = '4111111111111111'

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
async function ensureRule(input: Omit<PolicyInput, 'effect' | 'description'>) {
  const existing = (await adminApi.policies({ role: input.role, resource: input.resource, field: input.field, operation: input.operation })).items[0]
  const rule = existing
    ? await adminApi.updatePolicy(existing.id, { effect: 'allow', strategy: input.strategy, reveal_first: input.reveal_first, reveal_last: input.reveal_last })
    : await adminApi.createPolicy({ ...input, effect: 'allow', description: 'E2E Task 06' })
  if (!rule.is_active) await adminApi.setPolicyActive(rule.id, true)
  return rule
}
const csv = (...lines: string[]) => new Blob([lines.join('\r\n') + '\r\n'], { type: 'text/csv' })

run('Data Analyst workspace against the real backend and MySQL test database', () => {
  let admin: Actor
  let analyst: Actor
  let amountRule: number
  const prefix = `T6${RUN}`

  beforeAll(async () => {
    const health = (await (await realFetch(new URL('/health', BACKEND))).json()) as { environment?: string }
    if (health.environment !== 'test') throw new Error(`E2E_BACKEND_URL is not the APP_ENV=test e2e server (got ${health.environment}); refusing.`)
    installJarFetch()
    admin = await signIn('e2e.admin@nishjay.test')
    // Synthetic data through the real Task 04 import (customers first, then their transactions).
    const ref = (n: number) => `CUS-8${String(parseInt(RUN, 36) % 1000).padStart(3, '0')}${n}`
    await adminApi.importDataset((await adminApi.upload('customers', `E2E analyst customers ${RUN}`, csv(
      'customer_ref,full_name,phone,email,account_number,card_number,balance,segment,risk_level',
      `${ref(1)},Ravi Kumar,+91 98765 43210,ravi.${RUN.toLowerCase()}@example.test,123456789012,${CARD},100.00,retail,low`,
      `${ref(2)},Anita Desai,+91 91234 56789,anita.${RUN.toLowerCase()}@example.test,998877665544,5500005555555559,50.00,premium,low`,
    ), `a-${RUN}.csv`)).dataset.id)
    for (const field of ['id', 'customer_ref'] as const) await ensureRule({ role: 'admin', resource: 'customers', field, operation: 'read', strategy: 'none', reveal_first: null, reveal_last: null })
    const ids = (await api<{ items: { id: number; customer_ref: string }[] }>('/customers', { query: { limit: 100 } })).items.filter((c) => c.customer_ref.startsWith(ref(0).slice(0, -1)))
    const lines = []
    for (let i = 0; i < 13; i++) {
      const status = i < 7 ? 'completed' : i < 12 ? 'failed' : 'pending' // 'pending' has 1 row: below the threshold
      lines.push(`${prefix}-${i},${ids[i % ids.length].id},debit,upi,${100 + i}.00,INR,Ravi Kumar Stores,${status},0,2026-10-2${i % 9} 10:00:00`)
    }
    await adminApi.importDataset((await adminApi.upload('transactions', `E2E analyst txns ${RUN}`, csv(
      'txn_ref,customer_id,txn_type,channel,amount,currency,counterparty,status,is_flagged,occurred_at', ...lines), `t-${RUN}.csv`)).dataset.id)
    // The analyst's policy: read rules (masked card, masked counterparty) and export rules for some fields only.
    const read: [string, string, PolicyInput['strategy'], number | null][] = [
      ['transactions', 'id', 'none', null], ['transactions', 'customer_id', 'none', null], ['transactions', 'txn_ref', 'none', null], ['transactions', 'status', 'none', null],
      ['transactions', 'amount', 'none', null], ['transactions', 'counterparty', 'full', null], ['transactions', 'occurred_at', 'none', null],
      ['customers', 'id', 'none', null], ['customers', 'card_number', 'account', 4], ['customers', 'segment', 'none', null],
    ]
    for (const [resource, field, strategy, last] of read) {
      const r = await ensureRule({ role: 'analyst', resource, field, operation: 'read', strategy, reveal_first: null, reveal_last: last })
      if (field === 'amount') amountRule = r.id
    }
    for (const field of ['id', 'status', 'amount', 'txn_ref']) await ensureRule({ role: 'analyst', resource: 'transactions', field, operation: 'export', strategy: 'none', reveal_first: null, reveal_last: null })
    analyst = await signIn('e2e.analyst@nishjay.test')
  })

  it('1-4. the analyst sees permitted tables and an honest overview', async () => {
    use(analyst)
    const src = await analystApi.sources()
    expect(src[0].tables.map((t) => t.name).sort()).toEqual(['accounts', 'customers', 'fraud_alerts', 'loans', 'transactions']) // Task 07: + accounts, fraud_alerts
    const o = await analystApi.overview(30)
    expect(o.kpis.accessible_tables).toBeGreaterThanOrEqual(2)
    expect(o.tables.map((t) => t.name)).toContain('transactions')
  })

  it('5-7. an approved aggregate runs on MySQL, masks nothing it should not and hides small groups', async () => {
    use(analyst)
    const r = await analystApi.run(`SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM transactions WHERE txn_ref LIKE '${prefix}-%' GROUP BY status ORDER BY status`)
    expect(r.status).toBe('succeeded')
    expect(Object.fromEntries(r.rows.map((x) => [x.status, x.n]))).toEqual({ completed: 7, failed: 5 })
    expect(r.suppressed_groups).toBe(1)
    const masked = await analystApi.run(`SELECT t.txn_ref, t.counterparty, c.card_number FROM transactions t JOIN customers c ON t.customer_id = c.id WHERE t.txn_ref LIKE '${prefix}-%'`)
    expect(masked.errors).toEqual([]) // a JOIN needs both ON columns visible unmasked (customer_id has a 'none' rule here)
    expect(masked.status).toBe('succeeded')
    expect(JSON.stringify(masked.rows)).not.toContain(CARD)
    expect(JSON.stringify(masked.rows)).not.toContain('Ravi Kumar Stores')
    expect(masked.columns.find((c) => c.name === 'card_number')!.masked).toBe(true)
  })

  it('8-11. visualise, export, save and rerun, review history', async () => {
    use(analyst)
    const r = await analystApi.run(`SELECT status, COUNT(*) AS n FROM transactions WHERE txn_ref LIKE '${prefix}-%' GROUP BY status`)
    const chart = await analystApi.visualize(r.run_id!, { chart_type: 'bar', dimension: 'status', measure: 'n' })
    expect(chart.points.map((p) => p.label).sort()).toEqual(['completed', 'failed'])
    const file = await analystApi.exportRun(r.run_id!, 'csv')
    const text = await file.blob.text()
    expect(file.filename).toBe(`nishjay_query_${r.run_id}.csv`)
    expect(text).toContain('status,n')
    const xlsx = await analystApi.exportRun(r.run_id!, 'xlsx')
    expect(xlsx.blob.size).toBeGreaterThan(200)
    const saved = await analystApi.save({ name: `E2E amounts ${RUN}`, sql: `SELECT status, SUM(amount) AS total FROM transactions WHERE txn_ref LIKE '${prefix}-%' GROUP BY status` })
    expect(saved.valid).toBe(true)
    expect((await analystApi.runSaved(saved.id)).status).toBe('succeeded')
    const hist = await analystApi.history({ limit: 20 })
    expect(hist.items.some((h) => h.id === r.run_id && h.status === 'succeeded')).toBe(true)
  })

  it('12-13. a temporary access request is pending until two approvers decide', async () => {
    use(analyst)
    const page = await analystApi.run(`SELECT id FROM transactions WHERE txn_ref = '${prefix}-0'`)
    const req = await analystApi.requestAccess({ table: 'transactions', record_id: Number(page.rows[0].id), fields: ['counterparty'], reason: `E2E ${RUN}: merchant naming review.`, minutes: 5 })
    expect(req.status).toBe('pending')
    expect((await analystApi.record('nishjay_business', 'transactions', Number(page.rows[0].id))).granted).toEqual({})
  })

  it('14-15. the AI assistant is honest about the model; notifications and activity are persisted', async () => {
    use(analyst)
    const status = await analystApi.assistantStatus()
    const a = await analystApi.assist({ mode: 'explain_sql', prompt: `Explain this for Ravi Kumar card ${CARD}`, sql: 'SELECT status, COUNT(*) FROM transactions GROUP BY status' })
    expect(a.sanitized_prompt ?? '').not.toContain(CARD)
    if (!status.model_configured) expect(a.status).toBe('model_unavailable')
    const n = await notificationsApi.list({ limit: 50 })
    expect(n.items.some((i) => i.category === 'query_result')).toBe(true)
    expect(n.items.some((i) => i.category === 'inference_risk')).toBe(true)
    const act = await analystApi.activity({ action: 'query_run', limit: 50 })
    expect(act.items.length).toBeGreaterThan(0)
  })

  it('security: unauthorised table, column, unsafe SQL and protected export are refused and audited', async () => {
    use(analyst)
    for (const [sql, code] of [
      ['SELECT id FROM users', 'table_not_permitted'], ['SELECT phone FROM customers', 'column_not_permitted'],
      ['DELETE FROM transactions', 'not_read_only'], [`SELECT id FROM customers WHERE card_number = '${CARD}'`, 'masked_column_use'],
    ] as const) {
      const r = await analystApi.run(sql)
      expect(r.status).toBe('denied')
      expect(r.errors[0].code).toBe(code)
    }
    const prot = await analystApi.run(`SELECT txn_ref, counterparty FROM transactions WHERE txn_ref LIKE '${prefix}-%'`)
    const e = await fails(analystApi.exportRun(prot.run_id!, 'csv'))
    expect(e.status).toBe(403)
    const denied = await analystApi.activity({ outcome: 'denied', limit: 100 })
    expect(denied.items.some((i) => i.event_type === 'query_run')).toBe(true)
    expect(denied.items.some((i) => i.event_type === 'data_export')).toBe(true)
  })

  it('security: a saved query stops working when the policy changes; other roles stay out', async () => {
    use(analyst)
    const saved = (await analystApi.saved()).find((q) => q.name === `E2E amounts ${RUN}`)!
    use(admin)
    await adminApi.setPolicyActive(amountRule, false)
    try {
      use(analyst)
      expect((await analystApi.saved()).find((q) => q.id === saved.id)!.valid).toBe(false)
      const r = await analystApi.runSaved(saved.id)
      expect(r.status).toBe('denied')
      expect((await notificationsApi.list({ limit: 50 })).items.some((i) => i.category === 'saved_query' && i.link_id === saved.id)).toBe(true)
    } finally {
      use(admin)
      await adminApi.setPolicyActive(amountRule, true)
    }
    expect((await fails(analystApi.overview(7))).status).toBe(403) // admin
    const support = await signIn('e2e.support@nishjay.test')
    use(support)
    expect((await fails(analystApi.run('SELECT id FROM transactions'))).status).toBe(403)
  })
})
