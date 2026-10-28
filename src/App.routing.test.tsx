import { describe, expect, it } from 'vitest'
import { screen } from '@testing-library/react'
import { renderApp } from './test/renderApp'
import { ROLES } from './data/roles'

const path = () => screen.getByTestId('path').textContent

describe('role-based routing (client-side guards)', () => {
  it.each(['/overview', '/agents', '/workspace', '/does-not-exist'])('signed-out visit to %s goes to /login', async (p) => {
    renderApp(p)
    expect(path()).toBe('/login')
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
  })

  it('admin reaches /overview and /agents', async () => {
    renderApp('/overview', 'admin')
    expect(path()).toBe('/overview')
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument()
  })

  it('admin visiting /agents sees the Agent Activity Center', async () => {
    renderApp('/agents', 'admin')
    expect(path()).toBe('/agents')
    expect(await screen.findByRole('heading', { level: 1, name: 'Agent Activity Center' })).toBeInTheDocument()
  })

  it('signed-in admin visiting /login is sent to /overview', () => {
    renderApp('/login', 'admin')
    expect(path()).toBe('/overview')
  })

  it.each(ROLES.map((r) => r.id))('%s is kept out of admin pages and lands on /workspace', (id) => {
    renderApp('/overview', id)
    expect(path()).toBe('/workspace')
  })

  it.each(ROLES.map((r) => r.id))('%s cannot open /agents', (id) => {
    renderApp('/agents', id)
    expect(path()).toBe('/workspace')
  })

  it('non-admin workspace shows only that role’s nav', () => {
    renderApp('/workspace', 'analyst')
    expect(screen.getByText('Data Analyst workspace')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Overview/ })).toBeNull()
    expect(screen.queryByRole('link', { name: /Agent Activity Center/ })).toBeNull()
  })

  it('sign out clears the session and returns to /login', async () => {
    renderApp('/workspace', 'dba')
    screen.getByRole('button', { name: /Sign out/ }).click()
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
    expect(path()).toBe('/login')
    expect(sessionStorage.getItem('nishjay.session')).toBeNull()
  })
})

// Characterisation of a KNOWN SECURITY LIMITATION (see PROJECT_STATUS.md, S-2).
// The session is an unsigned role id in sessionStorage, so anyone can grant themselves admin.
// This test documents current behaviour; it must be inverted when server-side auth lands.
describe('known limitation: client-only session', () => {
  it('a hand-written sessionStorage value grants admin without a password', () => {
    renderApp('/overview', 'admin')
    expect(path()).toBe('/overview')
  })
})
