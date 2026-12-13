// @vitest-environment node
//
// LIVE end-to-end check of the Admin workflows: the frontend's own API client (src/services/admin.ts and
// api.ts) against the real FastAPI backend and the MySQL *_test database, through the Vite dev-server proxy.
// No fakes. Run with the servers up (see backend/scripts/e2e_server.py and README):
//
//   (backend)  E2E_PASSWORD=... python scripts/e2e_server.py prepare && python scripts/e2e_server.py serve
//   (vite)     NISHJAY_API_URL=http://127.0.0.1:8010 npm run dev -- --host 127.0.0.1 --port 5199 --strictPort
//   (test)     E2E_BASE_URL=http://127.0.0.1:5199 E2E_BACKEND_URL=http://127.0.0.1:8010 E2E_PASSWORD=... npm run test:e2e
//
// The browser's cookie jar is replaced by a small per-user jar (Node's fetch has none); everything else is
// the code the SPA runs. Skipped entirely when E2E_BASE_URL is not set, so `npm test` never needs servers.

import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { api, ApiError, setCsrfToken } from '../services/api'
import { adminApi, type Dataset } from '../services/admin'
import { approvalsApi } from '../services/support'

// Node's process.env, read without @types/node (the project has none).
const ENV = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const BASE = ENV.E2E_BASE_URL ?? '' // the Vite dev server, started with NISHJAY_API_URL=<E2E_BACKEND_URL>
const BACKEND = ENV.E2E_BACKEND_URL ?? '' // the e2e FastAPI process (backend/scripts/e2e_server.py serve)
const PASSWORD = ENV.E2E_PASSWORD ?? ''
const ADMIN = 'e2e.admin@nishjay.test'
const SUPPORT = 'e2e.support@nishjay.test'
const ANALYST = 'e2e.analyst@nishjay.test'
const FORMER = 'e2e.support2@nishjay.test'
const run = BASE && BACKEND && PASSWORD ? describe : describe.skip
const realFetch = globalThis.fetch
const RUN = Date.now().toString(36) // unique references per run

/** A signed-in user: its own cookie jar and CSRF token. `use()` makes the API client act as that user. */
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
  const s = await api<{ csrf_token: string; user: { role: string } }>('/auth/login', { method: 'POST', body: { email, password: PASSWORD } })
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
const csv = (...lines: string[]) => new Blob([lines.join('\r\n') + '\r\n'], { type: 'text/csv' })
const rows = async (resource: string) => (await adminApi.overview()).business_tables.find((t) => t.resource === resource)!.rows

run('Admin dashboard against the real backend and MySQL test database', () => {
  let admin: Actor
  let support: Actor
  let userIds: Record<string, number>

  beforeAll(async () => {
    // Safety: refuse unless the backend is the APP_ENV=test e2e server (never a developer's server on nishjay_dev).
    const health = (await (await realFetch(new URL('/health', BACKEND))).json()) as { environment?: string }
    if (health.environment !== 'test') throw new Error(`E2E_BACKEND_URL is not the APP_ENV=test e2e server (got ${health.environment}); refusing.`)
    installJarFetch()
    admin = await signIn(ADMIN) // 1. Admin signs in
    const users = await adminApi.users({ q: 'e2e.', limit: 25 })
    userIds = Object.fromEntries(users.items.map((u) => [u.email, u.id]))
    support = await signIn(SUPPORT)
    use(admin)
  })
  afterAll(() => {
    globalThis.fetch = realFetch
    setCsrfToken(null)
  })

  it('serves the SPA for admin routes through Vite', async () => {
    const res = await realFetch(new URL('/datasets', BASE))
    expect(res.status).toBe(200)
    expect(await res.text()).toContain('<div id="root">')
  })

  it('2. overview metrics come from the database and health is ok', async () => {
    const o = await adminApi.overview()
    expect(o.health.status).toBe('ok')
    expect(o.health.checks.schema).toMatchObject({ status: 'ok', revision: '0011' })
    expect(o.users.total).toBeGreaterThanOrEqual(4)
    expect(o.users.active).toBe(o.users.total - 1) // the deactivated e2e account
    expect(o.unavailable.map((u) => u.metric)).toContain('security_incidents')
  })

  let imported: Dataset
  it('3–5. a valid CSV is validated, scanned, imported on approval and listed as imported', async () => {
    use(admin)
    const before = await adminApi.overview()
    const body = csv(
      'customer_ref,full_name,phone,email,account_number,balance,segment,risk_level',
      `CUS-E${RUN}1,Meera Iyer,+91 99887 76655,meera.${RUN}@example.test,998877665544,1200.50,retail,low`,
      `CUS-E${RUN}2,Arjun Rao,+91 91234 56789,arjun.${RUN}@example.test,112233445566,80.00,premium,medium`,
    )
    const up = await adminApi.upload('customers', `E2E customers ${RUN}`, body, `e2e-${RUN}.csv`)
    expect(up.dataset).toMatchObject({ status: 'validated', pii_scan_status: 'completed', row_count: 2 })
    expect(up.dataset.pii_findings.some((f) => f.column === 'email' && f.rows_affected === 2)).toBe(true)
    expect(JSON.stringify(up.preview)).not.toMatch(/Meera|meera\.|99887|998877665544/) // masked preview
    expect(await rows('customers')).toBe(before.business_tables.find((t) => t.resource === 'customers')!.rows) // staged only
    const done = await adminApi.importDataset(up.dataset.id)
    expect(done).toMatchObject({ replayed: false, dataset: { status: 'imported', imported_rows: 2 } })
    expect((await adminApi.importDataset(up.dataset.id)).replayed).toBe(true) // retry is idempotent
    imported = done.dataset
    const list = await adminApi.datasets({ q: `e2e customers ${RUN}`, limit: 5 })
    expect(list.items.map((d) => [d.id, d.status])).toEqual([[up.dataset.id, 'imported']])
    const after = await adminApi.overview()
    expect(after.datasets.by_status.imported).toBe(before.datasets.by_status.imported + 1)
    expect(after.business_tables.find((t) => t.resource === 'customers')!.rows).toBe(await rows('customers'))
    const findings = await adminApi.piiFindings({ dataset_id: up.dataset.id })
    expect(findings.items.length).toBeGreaterThan(0)
  })

  it('6–7. a policy created in the studio is enforced by the backend on the next request', async () => {
    use(support)
    expect((await fails(api('/customers'))).status).toBe(403) // default deny: no rule yet
    use(admin)
    // A re-run without `prepare` finds the rule from the previous run: reuse it (one rule per key).
    const existing = (await adminApi.policies({ role: 'support', resource: 'customers', field: 'email' })).items[0]
    const rule = existing
      ? await adminApi.updatePolicy(existing.id, { effect: 'allow', strategy: 'email', reveal_first: 1, reveal_last: null })
      : await adminApi.createPolicy({ role: 'support', resource: 'customers', field: 'email', operation: 'read', effect: 'allow', strategy: 'email', reveal_first: 1, reveal_last: null, description: 'E2E: support verifies the domain' })
    if (!rule.is_active) await adminApi.setPolicyActive(rule.id, true)
    // Task 07: support sees assigned customers only. The admin finds the imported customer through its own rules and assigns it.
    for (const field of ['id', 'customer_ref'] as const) {
      const ex = (await adminApi.policies({ role: 'admin', resource: 'customers', field, operation: 'read' })).items[0]
      if (!ex) await adminApi.createPolicy({ role: 'admin', resource: 'customers', field, operation: 'read', effect: 'allow', strategy: 'none', reveal_first: null, reveal_last: null, description: 'E2E: admin finds the customer to assign' })
      else if (!ex.is_active) await adminApi.setPolicyActive(ex.id, true)
    }
    const listed = await api<{ items: { id: number; customer_ref: string }[] }>('/customers', { query: { limit: 100 } })
    const meera = listed.items.find((c) => c.customer_ref === `CUS-E${RUN}1`)!
    await approvalsApi.assign({ assignee_user_id: userIds[SUPPORT], customer_id: meera.id, task_type: 'call', priority: 'low', title: `E2E ${RUN}`, due_at: new Date(Date.now() + 3_600_000).toISOString() })
    use(support)
    const page = await api<{ items: Record<string, unknown>[]; fields: Record<string, string> }>('/customers', { query: { limit: 100 } })
    expect(page.fields).toEqual({ email: 'email' }) // only the allowed field, masked
    expect(page.items.some((i) => i.email === `m••••@example.test`)).toBe(true)
    expect(JSON.stringify(page)).not.toContain(`meera.${RUN}@`)
    use(admin)
    await adminApi.setPolicyActive(rule.id, false)
    use(support)
    expect((await fails(api('/customers'))).status).toBe(403) // deactivated -> denied again
    use(admin)
  })

  it('8. the corresponding audit events are available', async () => {
    use(admin)
    const types = new Set((await adminApi.auditEvents({ limit: 200 })).map((e) => e.event_type))
    for (const t of ['login_succeeded', 'dataset_uploaded', 'dataset_imported', 'policy_changed', 'data_access']) expect(types).toContain(t)
    const access = await adminApi.accessRequests({ actor_user_id: userIds[SUPPORT], limit: 50 })
    expect(access.map((e) => e.outcome)).toEqual(expect.arrayContaining(['success', 'denied']))
    expect(access.every((e) => e.event_type === 'data_access' && e.request_id)).toBe(true)
    expect(JSON.stringify(access)).not.toMatch(/meera|998877665544/)
    const mine = await adminApi.auditEvents({ event_type: 'dataset_imported', limit: 5 })
    expect(mine.some((e) => e.record_id === String(imported.id))).toBe(true)
  })

  it('9. a non-admin user is denied every admin endpoint by the server', async () => {
    use(support)
    const calls = [() => adminApi.overview(), () => adminApi.datasets({}), () => adminApi.policies({}), () => adminApi.users({}), () => adminApi.auditEvents({})]
    for (const call of calls) expect((await fails(call())).status).toBe(403)
    expect((await fails(adminApi.upload('customers', 'x', csv('customer_ref'), 'x.csv'))).status).toBe(403)
    use(admin)
  })

  it('10. staff references accept an eligible active user and reject wrong roles or inactive users', async () => {
    use(admin)
    const customerId = await firstCustomerId()
    const header = 'ticket_ref,customer_id,assigned_to_user_id,subject,description,status,priority'
    const line = (ref: string, uid: number | string) => `${ref},${customerId},${uid},Card blocked,Cannot pay,open,high`
    const wrong = await fails(adminApi.upload('support_tickets', `E2E wrong role ${RUN}`, csv(header, line(`T-${RUN}-W`, userIds[ANALYST])), 'w.csv'))
    expect(wrong.details.errors).toEqual([expect.objectContaining({ row: 1, column: 'assigned_to_user_id', code: 'ineligible_staff_role' })])
    const inactive = await fails(adminApi.upload('support_tickets', `E2E inactive ${RUN}`, csv(header, line(`T-${RUN}-I`, userIds[FORMER])), 'i.csv'))
    expect(inactive.details.errors?.[0]).toMatchObject({ code: 'inactive_staff_user' })
    const ok = await adminApi.upload('support_tickets', `E2E ok ${RUN}`, csv(header, line(`T-${RUN}-O`, userIds[SUPPORT]), line(`T-${RUN}-N`, '')), 'o.csv')
    expect(ok.dataset.status).toBe('validated')
    expect((await adminApi.importDataset(ok.dataset.id)).dataset.imported_rows).toBe(2)
  })

  it('11. a rejected CSV leaves the business tables unchanged', async () => {
    use(admin)
    const before = await rows('customers')
    const bad = csv(
      'customer_ref,full_name,phone,email,account_number,balance,segment,risk_level',
      `CUS-R${RUN}1,Valid Row,+91 90000 00001,v.${RUN}@example.test,111122223333,10.00,retail,low`,
      `CUS-R${RUN}2,Bad Row,+91 90000 00002,b.${RUN}@example.test,111122224444,-5,gold,low`,
    )
    const err = await fails(adminApi.upload('customers', `E2E rejected ${RUN}`, bad, 'bad.csv'))
    expect(err).toMatchObject({ status: 422, code: 'validation_failed' })
    expect(err.details.errors?.map((e) => [e.row, e.column, e.code])).toEqual([[2, 'balance', 'out_of_range'], [2, 'segment', 'invalid_choice']])
    expect(JSON.stringify(err.details)).not.toMatch(/gold|Bad Row|-5/)
    expect(await rows('customers')).toBe(before)
    const ds = await adminApi.dataset(err.details.refId!)
    expect(ds).toMatchObject({ status: 'rejected', validation_status: 'failed' })
  })

  it('12 (Task 10). a mismatched file is rejected by exact column names; as a PII review it is validated, scanned and never imported', async () => {
    use(admin)
    const before = await rows('customers')
    const b1 = csv(
      'customer_id,cust_nm,mob_no,emailid,city',
      `B1-${RUN}-1,Kavya Nair,9876543210,kavya.${RUN}@example.test,Pune`,
      `B1-${RUN}-2,Rohan Das,9876543211,rohan.${RUN}@example.test,Agra`,
    )
    const err = await fails(adminApi.upload('customers', `E2E B1 ${RUN}`, b1, 'b1.csv'))
    expect(err).toMatchObject({ status: 422, code: 'validation_failed' })
    const named = err.details.errors!.map((e) => [e.column, e.code])
    for (const c of ['customer_id', 'cust_nm', 'mob_no', 'emailid', 'city']) expect(named).toContainEqual([c, 'unknown_column'])
    expect(named).toContainEqual(['full_name', 'missing_required_column'])
    const up = await adminApi.upload('pii_review', `E2E B1 review ${RUN}`, b1, 'b1.csv')
    expect(up.dataset).toMatchObject({ resource: 'pii_review', status: 'validated', pii_scan_status: 'completed', row_count: 2, column_count: 5 })
    expect(up.dataset.columns).toEqual(['customer_id', 'cust_nm', 'mob_no', 'emailid', 'city'])
    expect(up.dataset.pii_findings.map((f) => [f.column, f.category])).toEqual(expect.arrayContaining([['emailid', 'email'], ['mob_no', 'phone']]))
    expect(JSON.stringify(up.preview)).not.toMatch(/Kavya|kavya\.|9876543210|Pune/) // every value masked
    const refused = await fails(adminApi.importDataset(up.dataset.id))
    expect(refused).toMatchObject({ status: 409, code: 'not_importable' })
    expect(await rows('customers')).toBe(before)
    expect((await adminApi.discardDataset(up.dataset.id)).status).toBe('discarded')
  })

  it('13 (Task 10). "Detect automatically" stores a B1 customers file as the imported dataset; it is never imported', async () => {
    use(admin)
    const before = await rows('customers')
    const header = 'customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts'
    const line = (i: number) => `CIF-${RUN}-${i},Meera Pillai,F,1991-04-02,+91-98450 0000${i},meera${i}.${RUN}@example.test,"12 MG Road, Flat 3",,Kochi,Kerala,682001,Raman Pillai,,Teacher,Salaried,LOW,BR0101,2019-06-01,ml,2026-10-30 09:15:00`
    const up = await adminApi.upload('auto', `E2E B1 auto ${RUN}`, csv(header, line(1), line(2), line(3)), 'customers.csv')
    expect(up.dataset).toMatchObject({ resource: 'src_customers', status: 'validated', validation_status: 'passed', pii_scan_status: 'completed', row_count: 3, column_count: 20 })
    expect(up.dataset.pii_findings.map((f) => [f.column, f.category])).toEqual(expect.arrayContaining([['emailid', 'email'], ['mob_no', 'phone']]))
    expect(JSON.stringify(up.preview)).not.toMatch(/Meera|meera\d|98450|MG Road|Raman/) // personal data masked
    expect(up.preview.rows[0]).toMatchObject({ segment: 'Salaried', state: 'Kerala' }) // not personal data
    expect(await fails(adminApi.importDataset(up.dataset.id))).toMatchObject({ status: 409, code: 'not_importable' })
    expect(await rows('customers')).toBe(before)
    const listed = await adminApi.datasets({ resource: 'src_customers', limit: 5 })
    expect(listed.items.map((d) => d.id)).toContain(up.dataset.id)
    const format = await adminApi.importFormat()
    expect(format.sources.map((s) => s.resource)).toEqual(expect.arrayContaining(['src_customers', 'src_cards', 'src_transactions']))
  })

  // The operator's own B1 files (not in the repository): E2E_B1_DIR=<folder with customers.csv and customers.xlsx>.
  const B1_DIR = ENV.E2E_B1_DIR ?? ''
  ;(B1_DIR ? it : it.skip)('14 (Task 10). the real B1 customers.csv and an Excel-saved customers.xlsx upload successfully', async () => {
    use(admin)
    const fs = (await import(/* @vite-ignore */ 'node:' + 'fs')) as { readFileSync: (p: string) => Uint8Array<ArrayBuffer> }
    for (const [name, type] of [['customers.csv', 'text/csv'], ['customers.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet']]) {
      const file = new Blob([fs.readFileSync(`${B1_DIR}/${name}`)], { type })
      const up = await adminApi.upload('auto', `E2E real ${name} ${RUN}`, file, name)
      expect(up.dataset).toMatchObject({ resource: 'src_customers', status: 'validated', pii_scan_status: 'completed', row_count: 5000, column_count: 20, error_count: 0 })
      expect(up.preview.rows.every((r) => r.cust_nm === '••••••' && r.mob_no === '••••••')).toBe(true)
      expect((await adminApi.discardDataset(up.dataset.id)).status).toBe('discarded')
    }
  })

  async function firstCustomerId(): Promise<number> {
    // Customer ids are not exposed to the admin without a policy; the e2e import above created them, and the
    // support role (with its email rule deactivated) cannot list them either. Read the id via a temporary
    // admin rule on customers.id, then deactivate it again, so enforcement stays real.
    const existing = (await adminApi.policies({ role: 'admin', resource: 'customers', field: 'id' })).items[0]
    const r = existing ?? (await adminApi.createPolicy({ role: 'admin', resource: 'customers', field: 'id', operation: 'read', effect: 'allow', strategy: 'none', reveal_first: null, reveal_last: null, description: 'E2E: temporary id lookup' }))
    if (!r.is_active || r.effect !== 'allow') await adminApi.updatePolicy(r.id, { effect: 'allow', strategy: 'none', reveal_first: null, reveal_last: null })
    if (!r.is_active) await adminApi.setPolicyActive(r.id, true)
    const page = await api<{ items: { id: number }[] }>('/customers', { query: { limit: 1 } })
    await adminApi.setPolicyActive(r.id, false)
    return page.items[0].id
  }
})
