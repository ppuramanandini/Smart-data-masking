import { describe, expect, it } from 'vitest'
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../test/renderApp'
import { TEST_PASSWORD } from '../test/fakeApi'

const path = () => screen.getByTestId('path').textContent
// After a successful sign-in the page shows "Signed in" for 700 ms before navigating.
const SLOW = { timeout: 3000 }
// The role list → form swap uses AnimatePresence mode="wait", so the form mounts only after the
// exit animation finishes. Wait for it instead of querying synchronously.
const formReady = () => screen.findByLabelText('Work email', {}, SLOW)

async function openAdminForm(u: ReturnType<typeof userEvent.setup>) {
  await u.click(await screen.findByRole('tab', { name: 'Admin login' }))
  return formReady()
}

describe('Login page', () => {
  // Was "six non-admin role cards": Compliance Officer and Database Administrator are not approved roles (Task 01C).
  it('shows the four non-admin role cards by default', async () => {
    renderApp('/login')
    for (const label of ['Customer Support Agent', 'Data Analyst', 'Fraud Investigator', 'Loan / Credit Officer']) {
      expect(await screen.findByRole('button', { name: new RegExp(label.replace('/', '\\/')) })).toBeInTheDocument()
    }
    expect(screen.queryByRole('button', { name: /Compliance Officer|Database Administrator/ })).toBeNull()
  })

  it('requires email and password before checking', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    await openAdminForm(u)
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your work email and password')
    expect(fake.state.calls.some((c) => c.path === '/api/v1/auth/login')).toBe(false)
  })

  it('rejects a wrong password and stays on /login', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.type(await openAdminForm(u), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), 'wrong-password')
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('That email and password do not match an active account.')
    expect(path()).toBe('/login')
    expect((screen.getByLabelText('Password') as HTMLInputElement).value).toBe('') // password cleared
    expect(sessionStorage.length + localStorage.length).toBe(0)
  })

  it('admin login with correct credentials opens /overview', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    await u.type(await openAdminForm(u), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' }, SLOW)).toBeInTheDocument()
    expect(path()).toBe('/overview')
    expect(fake.state.current?.role).toBe('admin') // session held by the server
    expect(sessionStorage.length + localStorage.length).toBe(0) // nothing in browser storage
  })

  // Was 'role login via "Fill demo login"': the button filled a hard-coded password and was removed.
  it('role login with the role’s own account opens that role’s workspace', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    await u.click(await screen.findByRole('button', { name: /Fraud Investigator/ }))
    await u.type(await formReady(), 'fraud@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    // Task 08: the fraud investigator's home is its own workspace
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' }, SLOW)).toBeInTheDocument()
    expect(path()).toBe('/fraud/overview')
    expect(screen.queryByRole('button', { name: 'Fill demo login' })).toBeNull()
  })

  // Was "lists all seven accounts" (with passwords, S-1). Now: development-only, emails only, no passwords.
  it('the local accounts panel lists five accounts and no passwords', async () => {
    renderApp('/login')
    const panel = (await screen.findByText('Local development accounts')).closest('details')!
    const rows = within(panel).getAllByRole('row')
    expect(rows).toHaveLength(5)
    expect(panel.textContent).not.toMatch(/Admin@2026|Demo@2026|password:/i)
    expect(panel.textContent).toMatch(/No passwords are built into NISHJAY/)
  })

  it('selecting a local account fills only the email', async () => {
    const u = userEvent.setup()
    renderApp('/login')
    const panel = (await screen.findByText('Local development accounts')).closest('details')!
    await u.click(within(panel).getByText('loan@nishjay.demo'))
    expect(((await formReady()) as HTMLInputElement).value).toBe('loan@nishjay.demo')
    expect((screen.getByLabelText('Password') as HTMLInputElement).value).toBe('')
  })

  it('an account with a different role than the selected card is signed out again', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    await u.click(await screen.findByRole('button', { name: /Data Analyst/ }))
    await u.type(await formReady(), 'loan@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('not registered as Data Analyst')
    expect(path()).toBe('/login')
    expect(fake.state.current).toBeNull() // the server session was ended
  })

  it('explains rate limiting', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    fake.state.rateLimited = true
    await u.type(await openAdminForm(u), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('Too many failed attempts. Try again in about 9 minutes.')
  })

  it('explains an unreachable server', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    await u.type(await openAdminForm(u), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    fake.state.down = true
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('Cannot reach the NISHJAY server')
  })

  it('explains a server error', async () => {
    const u = userEvent.setup()
    const { fake } = renderApp('/login')
    await u.type(await openAdminForm(u), 'admin@nishjay.demo')
    await u.type(screen.getByLabelText('Password'), TEST_PASSWORD)
    fake.state.serverError = true
    await u.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert', {}, SLOW)).toHaveTextContent('The sign-in service is unavailable right now.')
  })
})
