// In-memory stand-in for the NISHJAY auth API, installed as `fetch` in tests.
// It mirrors the real backend's contract (paths, status codes, {detail, code} errors, CSRF on logout)
// so the frontend can be tested without a server. The real backend is tested separately with pytest.

import { vi } from 'vitest'
import { roleById, type RoleId } from '../data/roles'

export interface FakeAccount {
  email: string
  password: string
  role: RoleId | string
  name?: string
}

export interface FakeCall {
  method: string
  path: string
  headers: Record<string, string>
  body: unknown
  credentials?: RequestCredentials
}

export const TEST_PASSWORD = 'correct horse battery staple'

export const DEFAULT_ACCOUNTS: FakeAccount[] = [
  { email: 'admin@nishjay.demo', password: TEST_PASSWORD, role: 'admin', name: 'Asha Verma' },
  { email: 'support@nishjay.demo', password: TEST_PASSWORD, role: 'support', name: 'Sunita Rao' },
  { email: 'analyst@nishjay.demo', password: TEST_PASSWORD, role: 'analyst', name: 'Neha Kulkarni' },
  { email: 'fraud@nishjay.demo', password: TEST_PASSWORD, role: 'fraud', name: 'Pranav Das' },
  { email: 'loan@nishjay.demo', password: TEST_PASSWORD, role: 'loan', name: 'Vikram Singh' },
]

const PERMS: Record<string, string[]> = {
  admin: ['access_requests:approve', 'agents:view', 'audit:read', 'datasets:manage', 'overview:view', 'policies:manage', 'session:read', 'sessions:revoke', 'support_tasks:manage', 'users:manage', 'fraud_cases:manage', 'knowledge:view', 'knowledge:manage'],
  support: ['session:read', 'support:work'],
  analyst: ['analyst:export', 'analyst:query', 'analyst:save_queries', 'analyst:work', 'session:read'],
  // Task 08: the fraud investigator's own workspace (mirrors app/auth/permissions.py)
  fraud: ['session:read', 'fraud:work', 'fraud:execute', 'fraud:batch_execute', 'fraud:resolve', 'knowledge:view', 'knowledge:manage'],
  loan: ['session:read', 'workspace:view'],
}

/** Extra endpoints (e.g. the fake Admin API). Return undefined to fall through to 404. */
export type FakeRoute = (req: { method: string; url: URL; body: unknown; rawBody: unknown; headers: Record<string, string>; csrfOk: boolean; role: string | null }) => Response | Promise<Response | undefined> | undefined

export function installFakeApi(
  options: { accounts?: FakeAccount[]; signedInAs?: RoleId | string; down?: boolean; sessionError?: string; routes?: FakeRoute } = {},
) {
  const accounts = options.accounts ?? DEFAULT_ACCOUNTS
  const state = {
    current: null as FakeAccount | null,
    csrf: '',
    serial: 0,
    /** next GET /auth/session returns 401 with this code instead (e.g. 'session_expired') */
    sessionError: (options.sessionError ?? null) as string | null,
    /** next POST /auth/login returns 429 */
    rateLimited: false,
    down: !!options.down,
    serverError: false,
    calls: [] as FakeCall[],
  }

  const payload = (a: FakeAccount) => ({
    user: { id: accounts.indexOf(a) + 1, email: a.email, full_name: a.name ?? 'Test User', role: a.role, role_label: roleById(a.role)?.label ?? a.role },
    permissions: PERMS[a.role] ?? [],
    csrf_token: state.csrf,
    idle_expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
    absolute_expires_at: new Date(Date.now() + 8 * 3600_000).toISOString(),
  })

  const signIn = (a: FakeAccount) => {
    state.current = a
    state.serial += 1
    state.csrf = `csrf-${state.serial}`
  }
  if (options.signedInAs) {
    const a = accounts.find((x) => x.role === options.signedInAs) ?? { email: `${options.signedInAs}@nishjay.demo`, password: '', role: options.signedInAs }
    signIn(a)
  }

  const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
    new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init.method ?? 'GET').toUpperCase()
    const headers = Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>))
    let body: Record<string, unknown> | undefined
    try {
      body = typeof init.body === 'string' && headers['Content-Type'] === 'application/json' ? JSON.parse(init.body) : undefined
    } catch {
      body = undefined
    }
    state.calls.push({ method, path: url.pathname, headers, body, credentials: init.credentials })
    if (state.down) throw new TypeError('Failed to fetch')
    if (state.serverError) return json(503, { detail: 'The service is not available right now.', code: 'service_unavailable' })

    if (url.pathname === '/api/v1/auth/session' && method === 'GET') {
      if (state.sessionError) {
        const code = state.sessionError
        state.sessionError = null
        state.current = null
        return json(401, { detail: 'Session ended.', code })
      }
      return state.current ? json(200, payload(state.current)) : json(401, { detail: 'Please sign in to continue.', code: 'not_authenticated' })
    }
    if (url.pathname === '/api/v1/auth/login' && method === 'POST') {
      if (body && 'role' in body) return json(422, { detail: [{ msg: 'Extra inputs are not permitted' }] })
      if (state.rateLimited) return json(429, { detail: 'Too many failed sign-in attempts.', code: 'rate_limited' }, { 'Retry-After': '540' })
      const a = accounts.find((x) => x.email === String(body?.email).trim().toLowerCase() && x.password === body?.password)
      if (!a) return json(401, { detail: 'Invalid email or password.', code: 'invalid_credentials' })
      signIn(a)
      return json(200, payload(a))
    }
    if (url.pathname === '/api/v1/auth/logout' && method === 'POST') {
      if (state.current && headers['X-CSRF-Token'] !== state.csrf) return json(403, { detail: 'Security check failed.', code: 'csrf_failed' })
      state.current = null
      return new Response(null, { status: 204 })
    }
    if (options.routes) {
      const csrfOk = !['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) || (!!state.current && headers['X-CSRF-Token'] === state.csrf)
      const r = await options.routes({ method, url, body, rawBody: init.body, headers, csrfOk, role: state.current ? String(state.current.role) : null })
      if (r) return r
    }
    return json(404, { detail: 'Not Found' })
  })

  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock }
}
