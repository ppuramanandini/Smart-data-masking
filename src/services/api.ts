// Small API client for the NISHJAY backend.
//
// * Every request is credentialed (the HttpOnly session cookie is sent by the browser; JS never sees it).
// * The CSRF token returned by the backend is kept ONLY in this module's memory (never in
//   localStorage/sessionStorage) and sent as X-CSRF-Token on state-changing requests.
// * Errors are normalised to ApiError { status, code, message, retryAfter }.

export const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(/\/$/, '')

const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly retryAfter?: number

  constructor(status: number, code: string, message: string, retryAfter?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
  }
}

let csrfToken: string | null = null
export const setCsrfToken = (token: string | null) => {
  csrfToken = token
}

type SessionEndListener = (code: string) => void
const sessionEndListeners = new Set<SessionEndListener>()
/** Notified when any request reports that the session has expired or ended. */
export function onSessionEnded(listener: SessionEndListener): () => void {
  sessionEndListeners.add(listener)
  return () => sessionEndListeners.delete(listener)
}

const DEFAULT_MESSAGES: Record<number, string> = {
  0: 'Cannot reach the NISHJAY server. Check that the backend is running and try again.',
  401: 'Please sign in to continue.',
  403: 'You do not have permission to do that.',
  429: 'Too many attempts. Please wait and try again.',
  503: 'The service is not available right now. Please try again shortly.',
}

export async function api<T>(path: string, options: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase()
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options.body !== undefined) headers['Content-Type'] = 'application/json'
  if (UNSAFE.has(method) && csrfToken) headers['X-CSRF-Token'] = csrfToken

  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      credentials: 'include',
      signal: options.signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'network_error', DEFAULT_MESSAGES[0])
  }

  if (res.status === 204) return undefined as T
  let data: unknown = null
  const text = await res.text()
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (res.ok) return data as T

  const body = (data ?? {}) as { detail?: unknown; code?: unknown }
  const code = typeof body.code === 'string' ? body.code : res.status === 422 ? 'validation_error' : `http_${res.status}`
  const message =
    typeof body.detail === 'string'
      ? body.detail
      : DEFAULT_MESSAGES[res.status] ?? (res.status >= 500 ? DEFAULT_MESSAGES[503] : 'The request could not be completed.')
  const retry = Number(res.headers.get('Retry-After'))
  const error = new ApiError(res.status, code, message, Number.isFinite(retry) && retry > 0 ? retry : undefined)

  if (res.status === 401 && (code === 'session_expired' || code === 'session_invalid') && !path.startsWith('/auth/')) {
    sessionEndListeners.forEach((l) => l(code))
  }
  throw error
}
