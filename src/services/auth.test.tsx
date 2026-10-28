import { describe, expect, it } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { AuthProvider, useAuth } from './auth'
import { installFakeApi, TEST_PASSWORD } from '../test/fakeApi'

// Task 01C replaced the prototype's client-side `authenticate()` (plain-text passwords in the bundle)
// and its sessionStorage "session" with the real backend API. These tests cover the replacement.

function Probe() {
  const { status, role, user, notice, can, signIn, activate, logout } = useAuth()
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="role">{role?.id ?? 'none'}</span>
      <span data-testid="user">{user?.email ?? ''}</span>
      <span data-testid="notice">{notice ?? ''}</span>
      <span data-testid="can-audit">{String(can('audit:read'))}</span>
      <button onClick={async () => activate(await signIn('fraud@nishjay.demo', TEST_PASSWORD))}>login</button>
      <button onClick={() => void logout()}>logout</button>
    </div>
  )
}

const renderProbe = () =>
  render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  )

describe('sign-in via the API (replaces the client-side demo authenticate)', () => {
  it('signs in with credentials verified by the server, not by the browser', async () => {
    const { state } = installFakeApi()
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('anonymous'))
    await act(async () => screen.getByText('login').click())
    await waitFor(() => expect(screen.getByTestId('role')).toHaveTextContent('fraud'))
    const login = state.calls.find((c) => c.path === '/api/v1/auth/login')!
    expect(login.method).toBe('POST')
    expect(login.body).toEqual({ email: 'fraud@nishjay.demo', password: TEST_PASSWORD })
    expect(login.credentials).toBe('include')
  })

  it('rejects wrong credentials with the server’s generic error', async () => {
    installFakeApi()
    let error: unknown
    function Bad() {
      const { signIn } = useAuth()
      return <button onClick={() => signIn('fraud@nishjay.demo', 'wrong').catch((e) => (error = e))}>go</button>
    }
    render(
      <AuthProvider>
        <Bad />
      </AuthProvider>,
    )
    await act(async () => screen.getByText('go').click())
    await waitFor(() => expect(error).toMatchObject({ status: 401, code: 'invalid_credentials' }))
  })

  it('never writes credentials, tokens or roles to browser storage', async () => {
    installFakeApi()
    renderProbe()
    await act(async () => screen.getByText('login').click())
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('authenticated'))
    expect(sessionStorage.length).toBe(0)
    expect(localStorage.length).toBe(0)
  })

  it('takes permissions from the server response', async () => {
    installFakeApi({ signedInAs: 'admin' })
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('can-audit')).toHaveTextContent('true'))
  })
})

describe('AuthProvider session handling', () => {
  it('starts signed out when no session is stored', async () => {
    installFakeApi()
    renderProbe()
    expect(screen.getByTestId('status')).toHaveTextContent('loading')
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('anonymous'))
    expect(screen.getByTestId('role')).toHaveTextContent('none')
  })

  it('logout ends the server session with the CSRF header, then clears local state', async () => {
    const { state } = installFakeApi({ signedInAs: 'loan' })
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('role')).toHaveTextContent('loan'))
    await act(async () => screen.getByText('logout').click())
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('anonymous'))
    const call = state.calls.find((c) => c.path === '/api/v1/auth/logout')!
    expect(call.headers['X-CSRF-Token']).toBe('csrf-1')
    expect(state.current).toBeNull() // the fake server no longer has a session
  })

  it('restores the session from the server on load (survives reload)', async () => {
    installFakeApi({ signedInAs: 'support' })
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('role')).toHaveTextContent('support'))
    expect(screen.getByTestId('user')).toHaveTextContent('support@nishjay.demo')
  })

  it('treats an unknown role from the server as signed out', async () => {
    installFakeApi({ signedInAs: 'dba' })
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('anonymous'))
    expect(screen.getByTestId('role')).toHaveTextContent('none')
  })

  it('reports an expired session', async () => {
    const { state } = installFakeApi({ signedInAs: 'support' })
    state.sessionError = 'session_expired'
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('notice')).toHaveTextContent('expired'))
    expect(screen.getByTestId('status')).toHaveTextContent('anonymous')
  })

  it('reports an unreachable server without pretending the user is signed in', async () => {
    installFakeApi({ down: true })
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('notice')).toHaveTextContent('unavailable'))
    expect(screen.getByTestId('status')).toHaveTextContent('anonymous')
  })

  it('ignores a prototype-era sessionStorage "session" and removes it', async () => {
    sessionStorage.setItem('nishjay.session', 'admin')
    installFakeApi()
    renderProbe()
    await waitFor(() => expect(screen.getByTestId('status')).toHaveTextContent('anonymous'))
    expect(screen.getByTestId('role')).toHaveTextContent('none')
    expect(sessionStorage.getItem('nishjay.session')).toBeNull()
  })
})
