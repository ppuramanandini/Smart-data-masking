// Small API client for the NISHJAY backend.
//
// * Every request is credentialed (the HttpOnly session cookie is sent by the browser; JS never sees it).
// * The CSRF token returned by the backend is kept ONLY in this module's memory (never in
//   localStorage/sessionStorage) and sent as X-CSRF-Token on state-changing requests.
// * Errors are normalised to ApiError { status, code, message, retryAfter, details }. `details` carries the
//   safe extras of Admin API errors (problem locations and codes, a referenced id), never submitted values.

export const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(/\/$/, '')

const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

/** A problem location reported by the Admin API. Never contains the submitted value. */
export interface ProblemDetail {
  row?: number | null
  column?: string | null
  loc?: string[]
  code?: string
  message?: string
  msg?: string
}

/** Safe extras some endpoints add to an error body (Task 04): problem list, referenced object id, total. */
export interface ErrorDetails {
  errors?: ProblemDetail[]
  refId?: number
  errorCount?: number
  /** Task 08: a fixed reason code (e.g. why an uploaded document was rejected). */
  reason?: string
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly retryAfter?: number
  readonly details: ErrorDetails

  constructor(status: number, code: string, message: string, retryAfter?: number, details: ErrorDetails = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
    this.details = details
  }
}

export type Query = Record<string, string | number | boolean | null | undefined>

/** `?a=1&b=x`, skipping empty values. Keys and values are URL-encoded. */
export function queryString(query?: Query): string {
  if (!query) return ''
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  const s = p.toString()
  return s ? `?${s}` : ''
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

export interface ApiOptions {
  method?: string
  /** JSON body. */
  body?: unknown
  /** Raw body (e.g. a CSV file), sent as-is with `contentType`. */
  raw?: Blob | string
  contentType?: string
  query?: Query
  signal?: AbortSignal
  /** Task 06: return the body as a file download ({ blob, filename }) instead of parsing JSON. Errors stay JSON. */
  download?: boolean
}

export interface Download {
  blob: Blob
  filename: string
}

export async function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase()
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options.raw !== undefined) headers['Content-Type'] = options.contentType ?? 'application/octet-stream'
  else if (options.body !== undefined) headers['Content-Type'] = 'application/json'
  if (UNSAFE.has(method) && csrfToken) headers['X-CSRF-Token'] = csrfToken

  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}${queryString(options.query)}`, {
      method,
      headers,
      body: options.raw !== undefined ? options.raw : options.body !== undefined ? JSON.stringify(options.body) : undefined,
      credentials: 'include',
      signal: options.signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'network_error', DEFAULT_MESSAGES[0])
  }

  if (res.status === 204) return undefined as T
  if (options.download && res.ok) {
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const name = /filename="([A-Za-z0-9_.-]+)"/.exec(disposition)?.[1] ?? 'nishjay_export'
    return { blob: await res.blob(), filename: name } as T
  }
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

  const body = (data ?? {}) as { detail?: unknown; code?: unknown; errors?: unknown; ref_id?: unknown; error_count?: unknown }
  const code = typeof body.code === 'string' ? body.code : res.status === 422 ? 'validation_error' : `http_${res.status}`
  const message =
    typeof body.detail === 'string'
      ? body.detail
      : DEFAULT_MESSAGES[res.status] ?? (res.status >= 500 ? DEFAULT_MESSAGES[503] : 'The request could not be completed.')
  const retry = Number(res.headers.get('Retry-After'))
  const details: ErrorDetails = {
    errors: Array.isArray(body.errors) ? (body.errors as ProblemDetail[]) : undefined,
    refId: typeof body.ref_id === 'number' ? body.ref_id : undefined,
    errorCount: typeof body.error_count === 'number' ? body.error_count : undefined,
    reason: typeof (body as { reason?: unknown }).reason === 'string' ? (body as { reason: string }).reason : undefined,
  }
  const error = new ApiError(res.status, code, message, Number.isFinite(retry) && retry > 0 ? retry : undefined, details)

  if (res.status === 401 && (code === 'session_expired' || code === 'session_invalid') && !path.startsWith('/auth/')) {
    sessionEndListeners.forEach((l) => l(code))
  }
  throw error
}
