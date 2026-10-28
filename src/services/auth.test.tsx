import { describe, expect, it } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { AuthProvider, authenticate, useAuth } from './auth'
import { ALL_ROLES } from '../data/roles'

describe('authenticate (demo, frontend-only)', () => {
  it('accepts each role’s own demo credentials', () => {
    for (const r of ALL_ROLES) expect(authenticate(r.id, r.email, r.password)).toBe(true)
  })

  it('normalises email case and surrounding whitespace', () => {
    expect(authenticate('admin', '  ADMIN@nishjay.demo ', 'Admin@2026')).toBe(true)
  })

  it('rejects a wrong password, an empty password and a case-changed password', () => {
    expect(authenticate('admin', 'admin@nishjay.demo', 'wrong')).toBe(false)
    expect(authenticate('admin', 'admin@nishjay.demo', '')).toBe(false)
    expect(authenticate('admin', 'admin@nishjay.demo', 'admin@2026')).toBe(false)
  })

  it('rejects valid credentials used against a different role', () => {
    expect(authenticate('admin', 'support@nishjay.demo', 'Demo@2026')).toBe(false)
    expect(authenticate('analyst', 'support@nishjay.demo', 'Demo@2026')).toBe(false)
  })
})

function Probe() {
  const { role, login, logout } = useAuth()
  return (
    <div>
      <span data-testid="role">{role?.id ?? 'none'}</span>
      <button onClick={() => login('fraud')}>login</button>
      <button onClick={logout}>logout</button>
    </div>
  )
}

describe('AuthProvider session handling', () => {
  it('starts signed out when no session is stored', () => {
    render(<AuthProvider><Probe /></AuthProvider>)
    expect(screen.getByTestId('role')).toHaveTextContent('none')
  })

  it('login stores the role id in sessionStorage; logout clears it', () => {
    render(<AuthProvider><Probe /></AuthProvider>)
    act(() => screen.getByText('login').click())
    expect(screen.getByTestId('role')).toHaveTextContent('fraud')
    expect(sessionStorage.getItem('nishjay.session')).toBe('fraud')
    act(() => screen.getByText('logout').click())
    expect(screen.getByTestId('role')).toHaveTextContent('none')
    expect(sessionStorage.getItem('nishjay.session')).toBeNull()
  })

  it('restores the session from sessionStorage on load (survives reload)', () => {
    sessionStorage.setItem('nishjay.session', 'loan')
    render(<AuthProvider><Probe /></AuthProvider>)
    expect(screen.getByTestId('role')).toHaveTextContent('loan')
  })

  it('treats an unknown stored role id as signed out', () => {
    sessionStorage.setItem('nishjay.session', 'not-a-role')
    render(<AuthProvider><Probe /></AuthProvider>)
    expect(screen.getByTestId('role')).toHaveTextContent('none')
  })
})
