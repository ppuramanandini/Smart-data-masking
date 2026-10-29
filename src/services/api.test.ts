import { describe, expect, it, vi } from 'vitest'
import { api, ApiError, onSessionEnded, setCsrfToken } from './api'

const respond = (status: number, body?: unknown, headers: Record<string, string> = {}) =>
  vi.fn(async () => new Response(body === undefined ? null : JSON.stringify(body), { status, headers }))

describe('API client', () => {
  it('sends credentialed JSON requests to the same-origin /api/v1 base', async () => {
    const f = respond(200, { ok: true })
    vi.stubGlobal('fetch', f)
    await expect(api('/auth/session')).resolves.toEqual({ ok: true })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/auth/session')
    expect(init.credentials).toBe('include')
    expect((init.headers as Record<string, string>).Accept).toBe('application/json')
  })

  it('adds the in-memory CSRF token to state-changing requests only', async () => {
    const f = respond(204)
    vi.stubGlobal('fetch', f)
    setCsrfToken('tok-123')
    await api('/auth/logout', { method: 'POST' })
    await api('/auth/session')
    const headersOf = (i: number) => (f.mock.calls[i] as unknown as [string, RequestInit])[1].headers as Record<string, string>
    expect(headersOf(0)['X-CSRF-Token']).toBe('tok-123')
    expect(headersOf(1)['X-CSRF-Token']).toBeUndefined()
  })

  it('normalises server errors to ApiError {status, code, message, retryAfter}', async () => {
    vi.stubGlobal('fetch', respond(429, { detail: 'Too many failed sign-in attempts.', code: 'rate_limited' }, { 'Retry-After': '540' }))
    const err = await api('/auth/login', { method: 'POST', body: {} }).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 429, code: 'rate_limited', message: 'Too many failed sign-in attempts.', retryAfter: 540 })
  })

  it('handles validation errors and non-JSON bodies', async () => {
    vi.stubGlobal('fetch', respond(422, { detail: [{ msg: 'bad' }] }))
    expect(await api('/x').catch((e) => e)).toMatchObject({ status: 422, code: 'validation_error' })
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>Bad gateway</html>', { status: 502 })))
    expect(await api('/x').catch((e) => e)).toMatchObject({ status: 502, code: 'http_502' })
  })

  it('turns network failures into a clear network_error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    const err = (await api('/auth/session').catch((e) => e)) as ApiError
    expect(err).toMatchObject({ status: 0, code: 'network_error' })
    expect(err.message).toMatch(/Cannot reach the NISHJAY server/)
  })

  it('notifies listeners when a non-auth request reports an ended session', async () => {
    vi.stubGlobal('fetch', respond(401, { detail: 'expired', code: 'session_expired' }))
    const seen: string[] = []
    const off = onSessionEnded((c) => seen.push(c))
    await api('/admin/audit-events').catch(() => {})
    await api('/auth/session').catch(() => {}) // auth endpoints are handled by the AuthProvider itself
    off()
    expect(seen).toEqual(['session_expired'])
  })

  it('encodes query parameters and skips empty ones', async () => {
    const f = respond(200, [])
    vi.stubGlobal('fetch', f)
    await api('/admin/audit-events', { query: { outcome: 'denied', q: 'a&b=c', role: '', before_id: undefined, limit: 50 } })
    expect((f.mock.calls[0] as unknown as [string])[0]).toBe('/api/v1/admin/audit-events?outcome=denied&q=a%26b%3Dc&limit=50')
  })

  it('sends a raw CSV body with its content type and the CSRF token', async () => {
    const f = respond(201, { ok: true })
    vi.stubGlobal('fetch', f)
    setCsrfToken('tok-9')
    const csv = ['a,b', '1,2', ''].join('\r\n')
    await api('/admin/datasets', { method: 'POST', raw: csv, contentType: 'text/csv' })
    const init = (f.mock.calls[0] as unknown as [string, RequestInit])[1]
    expect(init.body).toBe(csv)
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('text/csv')
    expect((init.headers as Record<string, string>)['X-CSRF-Token']).toBe('tok-9')
  })

  it('keeps the safe error details of Admin API responses', async () => {
    vi.stubGlobal('fetch', respond(422, { detail: 'Rejected.', code: 'validation_failed', ref_id: 7, error_count: 3, errors: [{ row: 2, column: 'segment', code: 'invalid_choice' }] }))
    const err = (await api('/admin/datasets', { method: 'POST', raw: 'x' }).catch((e) => e)) as ApiError
    expect(err.details).toEqual({ refId: 7, errorCount: 3, errors: [{ row: 2, column: 'segment', code: 'invalid_choice' }] })
    vi.stubGlobal('fetch', respond(409, { detail: 'Conflict.', code: 'policy_conflict', ref_id: 'x' }))
    expect(((await api('/x').catch((e) => e)) as ApiError).details.refId).toBeUndefined() // only numbers are trusted
  })
})
