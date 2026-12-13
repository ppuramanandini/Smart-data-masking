import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../../test/renderApp'
import { access, fakeAdmin, makeDataset } from '../../test/fakeAdmin'
import { ROLES, roleById } from '../../data/roles'
import type { PolicyRule } from '../../services/admin'
import type { FakeRoute } from '../../test/fakeApi'

// Isolated UI tests for the Admin pages against the in-memory Admin API fake (src/test/fakeAdmin.ts).
// Real persistence, enforcement and audit are covered by backend/tests/mysql and the live e2e check.

const path = () => screen.getByTestId('path').textContent
const csvFile = (text: string, name = 'customers.csv') => new File([text], name, { type: 'text/csv' })
const GOOD = 'customer_ref,email\r\nCUS-1,a@b.test\r\nCUS-2,c@d.test\r\n'
const BAD = 'customer_ref,segment\r\nCUS-1,retail\r\nCUS-2,BAD\r\n'
const okBox = (text: RegExp) => screen.getByText(text).closest('.ok-box') as HTMLElement
const findOkBox = async (text: RegExp) => (await screen.findByText(text)).closest('.ok-box') as HTMLElement
const B1 ='customer_id,emailid,mob_no,city\r\nC1,a@b.test,9876543210,Pune\r\nC2,c@d.test,9876543211,Agra\r\n'

const rule = (id: number, patch: Partial<PolicyRule> = {}): PolicyRule => ({
  id, role: 'support', resource: 'customers', field: 'email', operation: 'read', effect: 'allow', strategy: 'email', reveal_first: 1,
  reveal_last: null, is_active: true, description: null, created_at: '2026-10-29T09:00:00', updated_at: '2026-10-29T09:00:00', ...patch,
})

describe('Admin navigation and role boundaries', () => {
  const PAGES: [string, string][] = [
    ['Datasets', '/datasets'], ['PII Discovery', '/pii'], ['Policy Studio', '/policies'], ['Users & Roles', '/users'],
    ['Access Requests', '/access'], ['Audit History', '/audit'], ['Agent Activity Center', '/agents'], ['Data Viewer', '/data'],
    ['Fraud Oversight', '/fraud-cases'], ['Knowledge Base', '/knowledge'], ['Overview', '/overview'], // Task 08
  ]

  it('every sidebar item opens its page', async () => {
    renderApp('/overview', 'admin', { routes: fakeAdmin().route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' })
    for (const [label, to] of PAGES) {
      await userEvent.click(screen.getByRole('link', { name: label }))
      expect(await screen.findByRole('heading', { level: 1, name: label })).toBeInTheDocument()
      expect(path()).toBe(to)
    }
  })

  it.each(ROLES.map((r) => r.id))('%s cannot open admin pages by URL and no admin API call is made', async (id) => {
    const fa = fakeAdmin()
    for (const p of ['/datasets', '/policies', '/users', '/audit']) {
      const view = renderApp(p, id, { routes: fa.route })
      await waitFor(() => expect(path()).toBe(roleById(id)!.home)) // Task 05: support's home is /support/overview
      view.unmount()
    }
    expect(fa.state.requests).toEqual([])
    expect(screen.queryByRole('link', { name: 'Datasets' })).toBeNull()
  })

  it('the server refusing access (403) is shown, not hidden behind stale data', async () => {
    const fa = fakeAdmin()
    fa.state.failNext = { status: 403, code: 'forbidden', detail: 'You do not have permission to perform this action.', path: '/datasets' }
    renderApp('/datasets', 'admin', { routes: fa.route })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('You do not have permission to perform this action.')
    expect(within(alert).queryByRole('button', { name: /Try again/ })).toBeNull()
  })

  it('an expired session during an admin request signs the UI out and explains why', async () => {
    const fa = fakeAdmin()
    fa.state.failNext = { status: 401, code: 'session_expired', detail: 'Your session has expired. Please sign in again.', path: '/users' }
    renderApp('/users', 'admin', { routes: fa.route })
    await waitFor(() => expect(path()).toBe('/login'))
    expect(await screen.findByText(/session (has )?expired/i)).toBeInTheDocument()
    expect(screen.queryByText('Sunita Rao')).toBeNull() // no admin data left on screen
  })

  it('admin search covers pages only (no bundled sample customers)', async () => {
    renderApp('/overview', 'admin', { routes: fakeAdmin().route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' })
    await userEvent.type(screen.getByLabelText('Global search'), 'CUS-100')
    expect(screen.getByText('No matches')).toBeInTheDocument()
  })

  it('the notification bell shows real denied and failed events', async () => {
    renderApp('/overview', 'admin', { routes: fakeAdmin({ events: [access(9, 'denied', 'loans')] }).route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' })
    await userEvent.click(screen.getByRole('button', { name: 'Notifications' }))
    expect(await screen.findByText(/data access · denied · loans · support/)).toBeInTheDocument()
    expect(screen.queryByText(/EMR-0031/)).toBeNull()
  })
})

describe('Datasets', () => {
  it('uploads a valid CSV as text/csv with CSRF, shows the server result and refreshes the list', async () => {
    const fa = fakeAdmin()
    const { fake } = renderApp('/datasets', 'admin', { routes: fa.route })
    expect(await screen.findByText(/No datasets uploaded yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Upload CSV/ }))
    expect(screen.getByLabelText('Dataset')).toHaveValue('auto') // Task 10: the server detects the dataset by default
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), csvFile(GOOD))
    expect(screen.getByLabelText('Display name')).toHaveValue('customers') // name prefilled from the file name
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    expect(await screen.findByText(/Dataset #1 stored successfully/)).toBeInTheDocument()
    expect(okBox(/Dataset #1 stored successfully/)).toHaveTextContent('Dataset #1 stored successfully as customers: 2 rows, 9 columns, PII scan completed.')
    expect(screen.getByText(/It is not in the customers table yet/)).toBeInTheDocument()
    const post = fake.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/datasets')!
    expect(post.headers['Content-Type']).toBe('text/csv')
    expect(post.headers['X-CSRF-Token']).toBe(fake.state.csrf)
    expect(post.credentials).toBe('include')
    expect(fa.state.requests.find((r) => r.method === 'POST')!.query).toContain('resource=auto')
    // The drawer for the new dataset opens: PII summary, masked preview, import with confirmation.
    const drawer = await screen.findByRole('dialog', { name: 'customers' })
    expect(within(drawer).getByText('PII scan summary')).toBeInTheDocument()
    expect(await within(drawer).findByText('••••••')).toBeInTheDocument()
    await userEvent.click(within(drawer).getByRole('button', { name: 'Import into table' }))
    const confirm = screen.getByRole('dialog', { name: 'Import this dataset?' })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Import' }))
    expect(await screen.findByText('Imported 2 rows into customers.')).toBeInTheDocument()
    expect(fa.state.datasets[0].status).toBe('imported')
  })

  it('a rejected file shows row/column problems and recovery guidance, never a success', async () => {
    const fa = fakeAdmin()
    renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: /Upload CSV/ }))
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), csvFile(BAD, 'bad.csv'))
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Rejected: the file was registered as dataset #1 but nothing was staged.')
    expect(alert).toHaveTextContent('Row 2, column segment: The value is not one of the allowed values')
    expect(screen.getByText(/Fix the listed rows or columns/)).toBeInTheDocument()
    expect(screen.queryByText(/stored successfully/)).toBeNull()
    expect(await screen.findByText('rejected', { selector: '.badge' })).toBeInTheDocument() // list refreshed
  })

  it('a duplicate upload says the file is already stored and opens the existing dataset', async () => {
    const fa = fakeAdmin()
    renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: /Upload CSV/ }))
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), csvFile(GOOD))
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    await screen.findByText(/Dataset #1 stored successfully/)
    await screen.findByRole('dialog') // the new dataset's drawer opened; close it and send the same file again
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    expect(await screen.findByText(/These rows were already uploaded for this table \(dataset #1\)/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull() // already stored: not an error
    expect(fa.state.datasets).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Open dataset #1' }))
    expect(await screen.findByRole('dialog', { name: 'customers' })).toBeInTheDocument()
  })

  it('a B1 file is detected as its imported dataset and stored successfully, without an import step (Task 10)', async () => {
    const fa = fakeAdmin()
    renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: /Upload CSV/ }))
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), csvFile(B1))
    expect(screen.getByText(/stores it as the matching dataset/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    const ok = await findOkBox(/Dataset #1 stored successfully/)
    expect(ok).toHaveTextContent('Dataset #1 stored successfully as Customers (imported dataset): 2 rows, 4 columns, PII scan completed.')
    expect(ok).toHaveTextContent('the imported table itself is not changed')
    expect(screen.getByText('Stored')).toBeInTheDocument()
    expect(fa.state.requests.filter((r) => r.method === 'POST').map((r) => r.query).pop()).toContain('resource=auto')
    const drawer = await screen.findByRole('dialog', { name: 'customers' })
    expect(within(drawer).getByText(/Stored successfully. The file was validated against the columns of this imported dataset/)).toBeInTheDocument()
    expect(within(drawer).getByText(/Customers \(imported dataset\) · stored only/)).toBeInTheDocument()
    expect(await within(drawer).findAllByText('••••••')).toHaveLength(4)
    expect(within(drawer).queryByRole('button', { name: /Import into table/ })).toBeNull()
    expect(within(drawer).getByRole('button', { name: /Discard/ })).toBeInTheDocument()
    expect(fa.state.datasets[0]).toMatchObject({ resource: 'src_customers', status: 'validated', columns: ['customer_id', 'emailid', 'mob_no', 'city'] })
    await userEvent.keyboard('{Escape}')
    expect(await screen.findByText('Customers (imported dataset)', { selector: 'td' })).toBeInTheDocument() // list label
  })

  it('a file sent to a table it does not match names the columns and offers detection or the PII review (Task 10)', async () => {
    const fa = fakeAdmin()
    renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: /Upload CSV/ }))
    await userEvent.selectOptions(screen.getByLabelText('Dataset'), 'customers')
    expect(screen.getByText(/Columns accepted for/)).toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), csvFile(B1))
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('column customer_id: This column does not exist in the target table.')
    expect(screen.getByText(/The file's columns do not match/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Use Any other file – PII review/ }))
    expect(screen.getByLabelText('Dataset')).toHaveValue('pii_review')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText(/every column and row is kept as written/)).toBeInTheDocument()
    expect(screen.queryByText(/Columns accepted for/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    expect(await findOkBox(/Dataset #2 stored successfully/)).toHaveTextContent('Dataset #2 stored successfully as PII review (any file): 2 rows, 4 columns')
    expect(screen.getByText(/Every column was kept and staged for PII review/)).toBeInTheDocument()
    expect(fa.state.requests.filter((r) => r.method === 'POST').map((r) => r.query).pop()).toContain('resource=pii_review')
    const drawer = await screen.findByRole('dialog', { name: 'customers' })
    expect(within(drawer).getByText(/Validated and scanned for PII review/)).toBeInTheDocument()
    expect(within(drawer).getByText('PII review only (no target table)')).toBeInTheDocument()
    expect(within(drawer).getByText(/every value masked by the server/)).toBeInTheDocument()
    expect(within(drawer).queryByRole('button', { name: /Import into table/ })).toBeNull()
    await userEvent.keyboard('{Escape}')
    await userEvent.selectOptions(screen.getByLabelText('Dataset'), 'customers')
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    await screen.findByRole('alert')
    await userEvent.click(screen.getByRole('button', { name: 'Detect automatically' }))
    expect(screen.getByLabelText('Dataset')).toHaveValue('auto')
  })

  it('an Excel workbook is sent as .xlsx and stored like a CSV (Task 10)', async () => {
    const fa = fakeAdmin()
    const { fake } = renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: /Upload CSV/ }))
    expect(screen.getByLabelText('CSV or Excel file')).toHaveAttribute('accept', expect.stringContaining('.xlsx'))
    await userEvent.upload(screen.getByLabelText('CSV or Excel file'), new File([B1], 'customers.xlsx', { type: '' }))
    expect(screen.getByLabelText('Display name')).toHaveValue('customers')
    await userEvent.click(screen.getByRole('button', { name: /Upload and validate/ }))
    expect(await screen.findByText(/Dataset #1 stored successfully/)).toBeInTheDocument()
    const post = fake.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/datasets')!
    expect(post.headers['Content-Type']).toBe('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    expect(fa.state.requests.find((r) => r.method === 'POST')!.query).toContain('filename=customers.xlsx')
  })

  it('search and filters are sent to the server', async () => {
    const fa = fakeAdmin({ datasets: [makeDataset(1, { display_name: 'October' }), makeDataset(2, { display_name: 'November', status: 'imported' })] })
    renderApp('/datasets', 'admin', { routes: fa.route })
    expect(await screen.findByText('November')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Search datasets'), 'octo')
    await waitFor(() => expect(screen.queryByText('November')).toBeNull())
    expect(screen.getByText('October')).toBeInTheDocument()
    expect(fa.state.requests.some((r) => r.query.includes('q=octo'))).toBe(true)
    await userEvent.selectOptions(screen.getByLabelText('Filter by status'), 'imported')
    expect(await screen.findByText(/No datasets match these filters/)).toBeInTheDocument()
  })

  it('discarding asks for confirmation and shows the persisted state', async () => {
    const fa = fakeAdmin({ datasets: [makeDataset(1, { display_name: 'Staged' })] })
    renderApp('/datasets', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: 'Open' }))
    const drawer = await screen.findByRole('dialog', { name: 'Staged' })
    await userEvent.click(await within(drawer).findByRole('button', { name: 'Discard' }))
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Discard this dataset?' })).getByRole('button', { name: 'Discard' }))
    expect(await screen.findByText(/Dataset discarded/)).toBeInTheDocument()
    expect(fa.state.datasets[0].status).toBe('discarded')
  })
})

describe('PII Discovery', () => {
  it('lists scan findings with counts and placeholders, and states the detector limits', async () => {
    const fa = fakeAdmin({ datasets: [makeDataset(4, { display_name: 'Scanned', pii_findings: [{ column: 'email', category: 'email', match_type: 'schema', sensitivity: 'medium', rows_affected: 12, occurrences: 12, requires_review: false }] })] })
    renderApp('/pii', 'admin', { routes: fa.route })
    expect(await screen.findByText('[EMAIL]')).toBeInTheDocument()
    expect(screen.getAllByText('12', { selector: 'td' })).toHaveLength(2) // rows affected and occurrences
    expect(screen.getByText('pattern-based, not NER')).toBeInTheDocument()
    expect(screen.getByText(/Personal names, addresses and dates of birth in free text are not detected/)).toBeInTheDocument()
    expect(screen.getByText(/does not store a confidence score/)).toBeInTheDocument()
  })
})

describe('Policy Studio', () => {
  it('explains default deny and creates a rule with only catalog values', async () => {
    const fa = fakeAdmin()
    const { fake } = renderApp('/policies', 'admin', { routes: fa.route })
    expect(await screen.findByText(/No rules yet: every field is denied/)).toBeInTheDocument()
    expect(screen.getByText('Default deny')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /New rule/ }))
    const drawer = screen.getByRole('dialog', { name: 'New rule' })
    const create = within(drawer).getByRole('button', { name: 'Create rule' })
    expect(create).toBeDisabled() // no field yet
    await userEvent.selectOptions(within(drawer).getByLabelText('Field'), 'email')
    expect(within(drawer).getByLabelText('Masking strategy').querySelectorAll('option')).toHaveLength(5) // placeholder + 4 from catalog
    await userEvent.selectOptions(within(drawer).getByLabelText('Masking strategy'), 'email')
    await userEvent.type(within(drawer).getByRole('spinbutton'), '1')
    await userEvent.click(create)
    expect(await screen.findByText(/Rule #1 created and saved/)).toBeInTheDocument()
    const post = fake.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/policies')!
    expect(post.body).toMatchObject({ role: 'support', resource: 'customers', field: 'email', effect: 'allow', strategy: 'email', reveal_first: 1 })
    expect(post.headers['X-CSRF-Token']).toBe(fake.state.csrf)
    expect(await screen.findByText('customers.email')).toBeInTheDocument()
  })

  it('shows the server conflict error with the existing rule id', async () => {
    const fa = fakeAdmin({ rules: [rule(1)] })
    renderApp('/policies', 'admin', { routes: fa.route })
    await screen.findByText('customers.email')
    await userEvent.click(screen.getByRole('button', { name: /New rule/ }))
    const drawer = screen.getByRole('dialog', { name: 'New rule' })
    await userEvent.selectOptions(within(drawer).getByLabelText('Field'), 'email')
    await userEvent.selectOptions(within(drawer).getByLabelText('Masking strategy'), 'full')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Create rule' }))
    expect(await within(drawer).findByText(/A rule with this key already exists \(rule #1\)/)).toBeInTheDocument()
  })

  it('edits only the decision, and deactivation needs confirmation', async () => {
    const fa = fakeAdmin({ rules: [rule(1)] })
    const { fake } = renderApp('/policies', 'admin', { routes: fa.route })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    const drawer = screen.getByRole('dialog', { name: 'Edit rule #1' })
    expect(within(drawer).getByLabelText('Field')).toBeDisabled()
    await userEvent.selectOptions(within(drawer).getByLabelText('Decision'), 'deny')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText(/Rule #1 updated and saved/)).toBeInTheDocument()
    const patch = fake.state.calls.find((c) => c.method === 'PATCH')!
    expect(patch.body).toEqual({ effect: 'deny', strategy: null, reveal_first: null, reveal_last: null, description: null })
    await userEvent.click(screen.getByRole('button', { name: 'Deactivate' }))
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Deactivate this rule?' })).getByRole('button', { name: 'Deactivate' }))
    expect(await screen.findByText(/Rule #1 is now inactive/)).toBeInTheDocument()
    expect(fa.state.rules[0].is_active).toBe(false)
  })
})

describe('Users & Roles', () => {
  it('creates a user without keeping the password anywhere', async () => {
    const fa = fakeAdmin()
    const { fake } = renderApp('/users', 'admin', { routes: fa.route })
    await screen.findByText('Sunita Rao')
    await userEvent.click(screen.getByRole('button', { name: /New user/ }))
    const drawer = screen.getByRole('dialog', { name: 'New user' })
    const [email, name] = within(drawer).getAllByRole('textbox')
    await userEvent.type(email, 'new.agent@nishjay.demo')
    await userEvent.type(name, 'New Agent')
    const [pw, repeat] = drawer.querySelectorAll('input[type="password"]')
    await userEvent.type(pw, 'Another-long-passphrase-42')
    await userEvent.type(repeat, 'Another-long-passphrase-42')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Create user' }))
    expect(await screen.findByText(/Created new.agent@nishjay.demo/)).toBeInTheDocument()
    expect(fake.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/users')!.body).toMatchObject({ role: 'support' })
    expect(document.body.innerHTML).not.toContain('Another-long-passphrase-42')
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain('Another-long-passphrase-42')
  })

  it('shows the server password-policy error', async () => {
    renderApp('/users', 'admin', { routes: fakeAdmin().route })
    await userEvent.click(await screen.findByRole('button', { name: /New user/ }))
    const drawer = screen.getByRole('dialog', { name: 'New user' })
    const [email, name] = within(drawer).getAllByRole('textbox')
    await userEvent.type(email, 'x@nishjay.demo')
    await userEvent.type(name, 'X')
    const [pw, repeat] = drawer.querySelectorAll('input[type="password"]')
    await userEvent.type(pw, 'short')
    await userEvent.type(repeat, 'short')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Create user' }))
    expect(await within(drawer).findByText('Password must be at least 12 characters long.')).toBeInTheDocument()
  })

  it('revokes sessions and changes a role after confirmation, with audit history', async () => {
    const fa = fakeAdmin()
    renderApp('/users', 'admin', { routes: fa.route })
    const row = (await screen.findByText('Sunita Rao')).closest('tr')!
    await userEvent.click(within(row).getByRole('button', { name: 'Manage' }))
    const drawer = await screen.findByRole('dialog', { name: 'Sunita Rao' })
    await userEvent.click(await within(drawer).findByRole('button', { name: 'End sessions' }))
    await userEvent.click(within(screen.getByRole('dialog', { name: 'End all sessions?' })).getByRole('button', { name: 'End sessions' }))
    expect(await within(drawer).findByText('Ended 2 active session(s).')).toBeInTheDocument()
    await userEvent.selectOptions(within(drawer).getByLabelText('New role'), 'fraud')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Change role' }))
    await userEvent.click(within(screen.getByRole('dialog', { name: /Change this user/ })).getByRole('button', { name: 'Change role' }))
    expect(await within(drawer).findByText(/Role changed to/)).toBeInTheDocument()
    expect(fa.state.users[1].role).toBe('fraud')
    expect(await within(drawer).findByText('user_updated')).toBeInTheDocument()
    expect(within(drawer).getByText('session_revoked')).toBeInTheDocument()
  })

  it('the administrator cannot change their own role or status from the UI', async () => {
    renderApp('/users', 'admin', { routes: fakeAdmin().route })
    await screen.findByText('Sunita Rao') // the list has loaded
    const row = screen.getAllByText('Asha Verma').map((e) => e.closest('tr')).find(Boolean)!
    await userEvent.click(within(row).getByRole('button', { name: 'Manage' }))
    const drawer = await screen.findByRole('dialog', { name: 'Asha Verma' })
    expect(await within(drawer).findByText(/This is your own account/)).toBeInTheDocument()
    expect(within(drawer).getByRole('button', { name: 'Deactivate' })).toBeDisabled()
  })
})

describe('Audit History and Access Requests', () => {
  const many = Array.from({ length: 60 }, (_, i) => access(100 - i, i % 3 ? 'success' : 'denied'))

  it('filters are sent to the server and keyset pagination uses before_id', async () => {
    const fa = fakeAdmin({ events: many })
    renderApp('/audit', 'admin', { routes: fa.route })
    expect(await screen.findByText(/Page 1 · 50 event\(s\)/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Older' }))
    expect(await screen.findByText(/Page 2 · 10 event\(s\)/)).toBeInTheDocument()
    expect(fa.state.requests.some((r) => r.path === '/audit-events' && r.query.includes('before_id=51'))).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Newest' }))
    await userEvent.selectOptions(screen.getByLabelText('Filter by result'), 'denied')
    await waitFor(() => expect(fa.state.requests.some((r) => r.query.includes('outcome=denied'))).toBe(true))
    await userEvent.type(screen.getByLabelText('From date'), '2026-10-01')
    await waitFor(() => expect(fa.state.requests.some((r) => r.query.includes('since=2026-10-01T00%3A00%3A00Z'))).toBe(true))
  })

  it('access requests show allowed/denied totals and an explicit unavailable state for alerts', async () => {
    renderApp('/access', 'admin', { routes: fakeAdmin({ events: [access(2, 'denied'), access(1, 'success')] }).route })
    expect(await screen.findByText('Security alerts are not available')).toBeInTheDocument()
    expect(await screen.findByText('Denied, 24 h')).toBeInTheDocument()
    expect(screen.getAllByText(/req-2/).length).toBeGreaterThan(0) // request id shown for correlation
  })
})

describe('Task 07: Data Viewer and role comparison', () => {
  const dataRoute = (fa: ReturnType<typeof fakeAdmin>): FakeRoute => async (req) => {
    const p = req.url.pathname
    if (p === '/api/v1/customers') {
      return new Response(JSON.stringify({ items: [{ id: 7, customer_ref: 'CUS-D0007', email: 'a••••@example.test' }], fields: { id: 'none', customer_ref: 'none', email: 'email' }, limit: 25, offset: 0, has_more: false }), { status: 200 })
    }
    if (p === '/api/v1/customers/7') return new Response(JSON.stringify({ item: { id: 7, customer_ref: 'CUS-D0007', email: 'a••••@example.test' }, fields: { id: 'none', customer_ref: 'none', email: 'email' } }), { status: 200 })
    if (p === '/api/v1/fraud-alerts') return new Response(JSON.stringify({ items: [], fields: {}, limit: 25, offset: 0, has_more: false }), { status: 200 })
    return fa.route(req)
  }

  it('lists records as the admin policy returns them, marks masked fields, and opens a record', async () => {
    const fa = fakeAdmin()
    const { fake } = renderApp('/data', 'admin', { routes: dataRoute(fa) })
    const table = await screen.findByRole('table', { name: 'Customers records' })
    expect(within(table).getByText('CUS-D0007')).toBeInTheDocument()
    expect(within(table).getByRole('columnheader', { name: /email/ })).toHaveTextContent('email') // masking strategy tag
    expect(document.body.textContent).not.toContain('@example.test'.replace('example', 'real'))
    await userEvent.click(within(table).getByRole('button', { name: 'Open record 7' }))
    const drawer = await screen.findByRole('dialog', { name: 'Customers #7' })
    expect(await within(drawer).findByText('customer_ref')).toBeInTheDocument()
    await userEvent.click(within(drawer).getByRole('button', { name: /Close/ }))
    await userEvent.selectOptions(screen.getByLabelText('Dataset'), 'fraud_alerts')
    await waitFor(() => expect(fake.state.calls.some((c) => c.path === '/api/v1/fraud-alerts')).toBe(true))
  })

  it.each(['support', 'analyst'] as const)('%s cannot open the Data Viewer', async (id) => {
    renderApp('/data', id, { routes: fakeAdmin().route })
    await waitFor(() => expect(path()).toBe(roleById(id)!.home))
  })

  it('compares Admin, Support and Analyst rules per field and separates export from read', async () => {
    const fa = fakeAdmin({
      rules: [
        rule(1, { role: 'admin', strategy: 'email' }),
        rule(2, { role: 'support', strategy: 'email' }),
        rule(3, { role: 'analyst', field: 'segment', strategy: 'none' }),
        rule(4, { role: 'analyst', field: 'segment', operation: 'export', strategy: 'none' }),
        rule(5, { role: 'analyst', strategy: 'redact', is_active: false }),
      ],
    })
    renderApp('/policies', 'admin', { routes: fa.route })
    const table = await screen.findByRole('table', { name: 'Role comparison for customers' }, { timeout: 5000 })
    const row = (field: string) => within(table).getAllByRole('row').find((r) => within(r).queryByText(field, { selector: 'td.mono' }))!
    await waitFor(() => expect(within(row('email')).getAllByText('email')).toHaveLength(3), { timeout: 5000 }) // field name + admin and support masked
    expect(within(row('email')).getByText('inactive')).toBeInTheDocument() // analyst rule exists but is off
    expect(within(row('email')).getByText('no export')).toBeInTheDocument()
    expect(within(row('segment')).getAllByText('full')).toHaveLength(2) // analyst read + analyst export
    expect(within(row('segment')).getByText(/filter\/aggregate/)).toBeInTheDocument()
    expect(within(row('segment')).getAllByText('denied · no rule')).toHaveLength(2) // admin, support
    await userEvent.click(within(row('email')).getByText('inactive'))
    expect(screen.getByRole('dialog', { name: 'Edit rule #5' })).toBeInTheDocument()
  })
})

describe('Task 09: imported source datasets in the Data Viewer', () => {
  const col = (column: string, allowed: boolean, extra: Record<string, unknown> = {}) => ({
    column, field: column.toLowerCase(), classified: true, allowed, strategy: allowed ? 'none' : null, sensitivity: null, kind: 'code',
    explanation: allowed ? 'Shown in full.' : 'No policy rule covers this field for your role, so it is denied (default deny).', primary_key: column === 'CARD_REF', ...extra,
  })
  const COLS = [col('CARD_REF', true), col('CARD_NO', true, { strategy: 'account', sensitivity: 'high' }), col('NAME_ON_CARD', false, { sensitivity: 'high' }),
    { ...col('SECRET_EXTRA', false), classified: false, explanation: 'Not classified in the privacy catalog, so it is denied.' }]
  const route = (fa: ReturnType<typeof fakeAdmin>): FakeRoute => async (req) => {
    const p = req.url.pathname
    const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200 })
    if (p === '/api/v1/source-datasets') return json([{ name: 'cards', label: 'Cards', resource: 'src_cards', primary_key: ['CARD_REF'], columns: COLS, visible_columns: 2 }])
    if (p === '/api/v1/source-datasets/cards/records') return json({ dataset: 'cards', label: 'Cards', resource: 'src_cards', primary_key: ['CARD_REF'], columns: COLS,
      strategies: { card_ref: 'none', card_no: 'account' }, items: [{ card_ref: 'CRD0001', card_no: '••••••••••••0001' }], limit: 25, offset: 0, has_more: true, total: 6000 })
    if (p === '/api/v1/source-datasets/cards/records/CRD0001') return json({ dataset: 'cards', label: 'Cards', key: 'CRD0001', columns: COLS,
      strategies: { card_ref: 'none', card_no: 'account' }, item: { card_ref: 'CRD0001', card_no: '••••••••••••0001' } })
    if (p === '/api/v1/customers') return json({ items: [], fields: {}, limit: 25, offset: 0, has_more: false })
    return fa.route(req)
  }

  it('lists the imported datasets, shows real column names, masking, hidden columns and a record', async () => {
    const fa = fakeAdmin()
    renderApp('/data', 'admin', { routes: route(fa) })
    const select = await screen.findByLabelText('Dataset')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Cards (cards)' })).toBeInTheDocument())
    await userEvent.selectOptions(select, 'src:cards')
    const table = await screen.findByRole('table', { name: 'Cards source records' })
    expect(within(table).getByRole('columnheader', { name: /CARD_NO/ })).toHaveTextContent('account')
    expect(within(table).queryByRole('columnheader', { name: /NAME_ON_CARD/ })).toBeNull()
    expect(within(table).getByText('CRD0001')).toBeInTheDocument()
    expect(screen.getByText(/6,000 record\(s\) in/)).toBeInTheDocument()
    expect(screen.getByText(/2 column\(s\) not returned to you/)).toBeInTheDocument()
    await userEvent.click(within(table).getByRole('button', { name: 'Open record CRD0001' }))
    const drawer = await screen.findByRole('dialog', { name: 'cards · CRD0001' })
    expect(within(drawer).getByText('SECRET_EXTRA')).toBeInTheDocument()
    expect(within(drawer).getByText(/Not classified in the privacy catalog/)).toBeInTheDocument()
  })
})
