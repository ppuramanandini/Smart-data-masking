import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { roleById, type Permission, type RoleDef } from '../data/roles'
import { api, ApiError, onSessionEnded, setCsrfToken } from './api'

// Real authentication against the backend (Task 01C).
//
// * The session lives in an HttpOnly cookie set by the server. Nothing about it is stored in
//   localStorage or sessionStorage, and nothing here can grant access: the server derives the user and
//   role from the session on every request. Route guards that use this context are for UX only.
// * On load, GET /auth/session restores the signed-in state after a page reload.
// * Session expiry is surfaced as `notice` ('expired' | 'ended') so the login page can explain it.

export interface SessionUser {
  id: number
  email: string
  fullName: string
  roleLabel: string
}

interface SessionPayload {
  user: { id: number; email: string; full_name: string; role: string; role_label: string }
  permissions: string[]
  csrf_token: string
  idle_expires_at: string
  absolute_expires_at: string
}

/** Result of a successful sign-in that has not been applied to the UI yet (lets the login page finish its animation). */
export interface PendingSession {
  role: RoleDef
  payload: SessionPayload
}

export type AuthStatus = 'loading' | 'authenticated' | 'anonymous'
export type SessionNotice = 'expired' | 'ended' | 'unavailable' | null

interface AuthCtx {
  status: AuthStatus
  user: SessionUser | null
  role: RoleDef | null
  can: (permission: Permission) => boolean
  notice: SessionNotice
  clearNotice: () => void
  /** Verifies credentials with the server. Throws ApiError. Does not change UI state until `activate`. */
  signIn: (email: string, password: string) => Promise<PendingSession>
  activate: (pending: PendingSession) => void
  logout: () => Promise<void>
}

const Ctx = createContext<AuthCtx | null>(null)

const ACTIVITY_REFRESH_MS = 5 * 60 * 1000 // at most one keep-alive per 5 min, and only after real user input
const MAX_TIMER_MS = 2_147_483_647

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [session, setSession] = useState<{ role: RoleDef; user: SessionUser; permissions: Set<string>; expiresAt: number } | null>(null)
  const [notice, setNotice] = useState<SessionNotice>(null)
  const lastRefresh = useRef(0)

  const apply = useCallback((payload: SessionPayload): RoleDef | null => {
    const role = roleById(payload.user.role)
    if (!role) return null // unknown/retired role from the server: fail closed
    setCsrfToken(payload.csrf_token)
    const expiresAt = Math.min(Date.parse(payload.idle_expires_at), Date.parse(payload.absolute_expires_at))
    setSession({
      role,
      user: { id: payload.user.id, email: payload.user.email, fullName: payload.user.full_name, roleLabel: payload.user.role_label },
      permissions: new Set(payload.permissions),
      expiresAt,
    })
    lastRefresh.current = Date.now()
    setStatus('authenticated')
    return role
  }, [])

  const end = useCallback((why: SessionNotice) => {
    setCsrfToken(null)
    setSession(null)
    setStatus('anonymous')
    setNotice(why)
  }, [])

  const refresh = useCallback(async () => {
    try {
      const payload = await api<SessionPayload>('/auth/session')
      if (!apply(payload)) end('ended')
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        end(e.code === 'session_expired' ? 'expired' : e.code === 'session_invalid' ? 'ended' : null)
      } else {
        end('unavailable')
      }
    }
  }, [apply, end])

  // Restore the session after a page reload. Also discard the prototype's old client-side "session" key,
  // which never meant anything to the server.
  useEffect(() => {
    try {
      sessionStorage.removeItem('nishjay.session')
    } catch {
      /* storage unavailable */
    }
    void refresh()
  }, [refresh])

  // Any API call reporting an ended session signs the UI out with an explanation.
  useEffect(() => onSessionEnded((code) => end(code === 'session_expired' ? 'expired' : 'ended')), [end])

  // When the server-side expiry time passes, confirm with the server (it is the authority).
  useEffect(() => {
    if (!session) return
    const delay = Math.min(Math.max(session.expiresAt - Date.now() + 1000, 1000), MAX_TIMER_MS)
    const id = window.setTimeout(() => void refresh(), delay)
    return () => window.clearTimeout(id)
  }, [session, refresh])

  // Real user activity (not passive polling) keeps an active session alive.
  useEffect(() => {
    if (status !== 'authenticated') return
    const onActivity = () => {
      if (Date.now() - lastRefresh.current > ACTIVITY_REFRESH_MS) {
        lastRefresh.current = Date.now()
        void refresh()
      }
    }
    window.addEventListener('pointerdown', onActivity)
    window.addEventListener('keydown', onActivity)
    return () => {
      window.removeEventListener('pointerdown', onActivity)
      window.removeEventListener('keydown', onActivity)
    }
  }, [status, refresh])

  const signIn = useCallback(async (email: string, password: string): Promise<PendingSession> => {
    const payload = await api<SessionPayload>('/auth/login', { method: 'POST', body: { email: email.trim(), password } })
    const role = roleById(payload.user.role)
    if (!role) throw new ApiError(403, 'role_not_supported', 'This account has a role this application does not support.')
    setCsrfToken(payload.csrf_token)
    return { role, payload }
  }, [])

  const activate = useCallback(
    (pending: PendingSession) => {
      setNotice(null)
      apply(pending.payload)
    },
    [apply],
  )

  const logout = useCallback(async () => {
    try {
      await api<void>('/auth/logout', { method: 'POST' })
    } catch {
      /* the local sign-out below happens regardless; the server session also expires on its own */
    }
    end(null)
  }, [end])

  const value = useMemo<AuthCtx>(
    () => ({
      status,
      user: session?.user ?? null,
      role: session?.role ?? null,
      can: (p) => !!session?.permissions.has(p),
      notice,
      clearNotice: () => setNotice(null),
      signIn,
      activate,
      logout,
    }),
    [status, session, notice, signIn, activate, logout],
  )

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth(): AuthCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}
