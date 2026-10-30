import { describe, expect, it } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from './test/renderApp'
import { ROLES, roleById } from './data/roles'

const path = () => screen.getByTestId('path').textContent
const settled = () => waitFor(() => expect(screen.queryByText('Checking your session…')).not.toBeInTheDocument())
// F-18 root cause (Stage B Prompt 2): a guard's <Navigate> runs in an effect AFTER the session check finishes, so
// reading the path synchronously once the check is gone could see the old path for one tick. Assertions on the
// path therefore wait for it (same expected value, no timing assumption).

// Client-side guards are UX only; the server enforces permissions (see backend tests).
describe('role-based routing (client-side guards)', () => {
  it.each(['/overview', '/agents', '/workspace', '/does-not-exist'])('signed-out visit to %s goes to /login', async (p) => {
    renderApp(p)
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
    expect(path()).toBe('/login')
  })

  it('shows a session check (not the login page) while the server is asked', async () => {
    renderApp('/overview', 'admin')
    expect(screen.getByText('Checking your session…')).toBeInTheDocument()
    await settled()
  })

  it('admin reaches /overview and /agents', async () => {
    renderApp('/overview', 'admin')
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument()
    expect(path()).toBe('/overview')
  })

  it('admin visiting /agents sees the Agent Activity Center', async () => {
    renderApp('/agents', 'admin')
    expect(await screen.findByRole('heading', { level: 1, name: 'Agent Activity Center' })).toBeInTheDocument()
    expect(path()).toBe('/agents')
  })

  it('signed-in admin visiting /login is sent to /overview', async () => {
    renderApp('/login', 'admin')
    await settled()
    await waitFor(() => expect(path()).toBe('/overview')) // <Navigate> redirects in an effect after the session check
  })

  it.each(ROLES.map((r) => r.id))('%s is kept out of admin pages and lands on its own home', async (id) => {
    renderApp('/overview', id)
    await settled()
    await waitFor(() => expect(path()).toBe(roleById(id)!.home)) // <Navigate> redirects in an effect after the session check
  })

  it.each(ROLES.map((r) => r.id))('%s cannot open /agents', async (id) => {
    renderApp('/agents', id)
    await settled()
    await waitFor(() => expect(path()).toBe(roleById(id)!.home)) // <Navigate> redirects in an effect after the session check
  })

  it('non-admin workspace shows only that role’s nav', async () => {
    // Task 06: the analyst moved to /analyst/*; Task 08: the fraud investigator moved to /fraud/*. Loan still uses /workspace.
    renderApp('/workspace', 'loan')
    expect(await screen.findByText('Loan / Credit Officer workspace')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Overview/ })).toBeNull()
    expect(screen.queryByRole('link', { name: /Agent Activity Center/ })).toBeNull()
  })

  // Now also verifies the server-side logout call with the CSRF header.
  it('sign out clears the session and returns to /login', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/workspace', 'loan')
    await u.click(await screen.findByRole('button', { name: /Sign out/ }))
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
    expect(path()).toBe('/login')
    expect(fake.state.current).toBeNull()
    expect(fake.state.calls.some((c) => c.path === '/api/v1/auth/logout' && c.headers['X-CSRF-Token'] === 'csrf-1')).toBe(true)
  })

  it('shows the signed-in user from the server in the sidebar', async () => {
    renderApp('/workspace', 'fraud')
    expect(await screen.findByText('Pranav Das')).toBeInTheDocument()
    expect(screen.getByText('fraud@nishjay.demo')).toBeInTheDocument()
  })
})

// Task 01A recorded a KNOWN SECURITY LIMITATION here: a hand-written sessionStorage value granted admin.
// Task 01C removed client-side sessions, so the test is inverted: browser storage grants nothing.
describe('known limitation fixed: browser storage cannot grant access', () => {
  it('a hand-written sessionStorage value does not grant admin', async () => {
    sessionStorage.setItem('nishjay.session', 'admin')
    localStorage.setItem('nishjay.session', 'admin')
    renderApp('/overview')
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
    expect(path()).toBe('/login')
  })

  it('a non-admin session cannot reach admin pages by editing storage', async () => {
    renderApp('/overview', 'support')
    sessionStorage.setItem('nishjay.session', 'admin')
    await settled()
    await waitFor(() => expect(path()).toBe('/support/overview')) // <Navigate> redirects in an effect after the session check
  })
})

describe('session expiry', () => {
  it('an expired session returns to /login with an explanation', async () => {
    renderApp('/workspace', 'support', { sessionError: 'session_expired' })
    expect(await screen.findByText('Your session expired. Please sign in again.')).toBeInTheDocument()
    expect(path()).toBe('/login')
  })

  it('a session revoked elsewhere also explains itself', async () => {
    renderApp('/workspace', 'support', { sessionError: 'session_invalid' })
    expect(await screen.findByText('Your session has ended. Please sign in again.')).toBeInTheDocument()
  })

  it('an unreachable backend is reported on the login page', async () => {
    renderApp('/overview', undefined, { down: true })
    expect(await screen.findByText(/Cannot reach the NISHJAY server right now/)).toBeInTheDocument()
    expect(path()).toBe('/login')
  })
})
