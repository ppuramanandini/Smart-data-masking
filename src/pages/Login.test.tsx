import { describe, expect, it } from 'vitest'
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../test/renderApp'

const path = () => screen.getByTestId('path').textContent
// Login has a deliberate 750 ms "checking" delay plus 700 ms "signed in" pause.
const SLOW = { timeout: 3000 }
// The role list → form swap uses AnimatePresence mode="wait", so the form mounts only after the
// exit animation finishes. Wait for it instead of querying synchronously.
const formReady = () => screen.findByLabelText('Work email', {}, SLOW)

describe('Login page', () => {
  it('shows the six non-admin role cards by default', () => {
    renderApp('/login')
    for (const label of ['Customer Support Agent', 'Data Analyst', 'Fraud Investigator', 'Loan / Credit Officer', 'Compliance Officer', 'Database Administrator']) {
      expect(screen.getByRole('button', { name: new RegExp(label.replace('/', '\\/')) })).toBeInTheDocument()
    }
  })

  it('requires email and password before checking', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.click(screen.getByRole('tab', { name: 'Admin login' }))
    await formReady()
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your work email and password')
  })

  it('rejects a wrong password and stays on /login', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.click(screen.getByRole('tab', { name: 'Admin login' }))
    await u.type(await formReady(), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), 'wrong-password')
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('do not match')
    expect(path()).toBe('/login')
    expect(sessionStorage.getItem('nishjay.session')).toBeNull()
  })

  it('admin login with correct credentials opens /overview', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.click(screen.getByRole('tab', { name: 'Admin login' }))
    await u.type(await formReady(), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), 'Admin@2026')
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' }, SLOW)).toBeInTheDocument()
    expect(path()).toBe('/overview')
    expect(sessionStorage.getItem('nishjay.session')).toBe('admin')
  })

  it('role login via "Fill demo login" opens that role’s workspace', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.click(screen.getByRole('button', { name: /Fraud Investigator/ }))
    await formReady()
    await u.click(screen.getByRole('button', { name: 'Fill demo login' }))
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByText('Fraud Investigator workspace', {}, SLOW)).toBeInTheDocument()
    expect(path()).toBe('/workspace')
  })

  it('the demo accounts panel lists all seven accounts (known exposure, see PROJECT_STATUS.md S-1)', () => {
    renderApp('/login')
    const panel = screen.getByText('Demo accounts for evaluators').closest('details')!
    expect(within(panel).getAllByRole('row')).toHaveLength(7)
  })
})
