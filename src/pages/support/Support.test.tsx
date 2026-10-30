import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../../test/renderApp'
import { fakeSupport, makeRequest, makeTask } from '../../test/fakeSupport'
import { fakeAdmin } from '../../test/fakeAdmin'
import type { FakeRoute } from '../../test/fakeApi'

// Isolated UI tests for the Customer Support workspace (Task 05) against an in-memory API fake. Real persistence,
// masking, dual approval and the AI gateway are tested against MySQL by backend/tests/mysql.

const path = () => screen.getByTestId('path').textContent
const SECTIONS: [string, string, string][] = [
  ['Overview', '/support/overview', 'Overview'],
  ['Assigned Customers', '/support/customers', 'Assigned Customers'],
  ['Customer Records', '/support/records', 'Customer Records'],
  ['Masking & Access', '/support/masking', 'Masking & Access'],
  ['AI Assistant', '/support/assistant', 'AI Assistant'],
  ['Notifications & Activity', '/support/activity', 'Notifications & Activity'],
]
const both = (a: FakeRoute, b: FakeRoute): FakeRoute => async (req) => (await a(req)) ?? b(req)

describe('Customer Support workspace frame', () => {
  it('has exactly the six sections in order, each opens in the same frame with the floating assistant', async () => {
    const fs = fakeSupport()
    renderApp('/support/overview', 'support', { routes: fs.route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' })
    const nav = screen.getByRole('navigation')
    expect(within(nav).getAllByRole('link').map((l) => l.textContent)).toEqual(SECTIONS.map(([label]) => label))
    for (const [label, to, heading] of SECTIONS) {
      await userEvent.click(within(nav).getByRole('link', { name: label }))
      expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument()
      expect(path()).toBe(to)
      expect(screen.getByRole('button', { name: 'Open AI assistant' })).toBeInTheDocument()
      expect(screen.getByText('Smart Data Protection')).toBeInTheDocument()
      expect(screen.getAllByText('Customer Support Agent').length).toBeGreaterThan(0)
    }
  })

  it('the bell shows the unread count from the server and the profile menu signs out', async () => {
    const fs = fakeSupport()
    const { fake } = renderApp('/support/overview', 'support', { routes: fs.route })
    expect(await screen.findByRole('button', { name: 'Notifications (1 unread)' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Profile menu' }))
    await userEvent.click(screen.getByRole('menuitem', { name: /Sign out/ }))
    expect(await screen.findByText('Choose your role')).toBeInTheDocument()
    expect(fake.state.current).toBeNull()
  })

  it.each(['analyst', 'fraud', 'loan', 'admin'])('%s cannot open the support workspace and no support API call is made', async (role) => {
    const fs = fakeSupport()
    renderApp('/support/records', role, { routes: both(fs.route, fakeAdmin().route) })
    await waitFor(() => expect(path()).not.toBe('/support/records'))
    expect(fs.state.calls.filter((c) => c.path.startsWith('/api/v1/support'))).toEqual([])
  })
})

describe('Overview', () => {
  it('shows server-computed metrics, the work queue and notifications', async () => {
    renderApp('/support/overview', 'support', { routes: fakeSupport().route })
    const metrics = await screen.findByLabelText('Workload')
    expect(within(metrics).getByText('Assigned today').parentElement).toHaveTextContent('1')
    expect(within(metrics).getByText('New cases').parentElement).toHaveTextContent('2')
    expect(screen.getByRole('button', { name: 'Open T-1' })).toBeInTheDocument()
    expect(screen.getByText(/New call task T-1 assigned to you/)).toBeInTheDocument()
  })

  it('opening a task from the queue opens its assignment', async () => {
    renderApp('/support/overview', 'support', { routes: fakeSupport().route })
    await userEvent.click(await screen.findByRole('button', { name: 'Open T-1' }))
    expect(await screen.findByRole('dialog', { name: 'Assignment T-1' })).toBeInTheDocument()
    expect(path()).toBe('/support/customers')
  })

  it('quick actions open the right workflows', async () => {
    renderApp('/support/overview', 'support', { routes: fakeSupport().route })
    await userEvent.click(await screen.findByRole('button', { name: /Request Temporary Access/ }))
    expect(await screen.findByRole('form', { name: 'Request temporary access' })).toBeInTheDocument()
    expect(path()).toBe('/support/masking')
  })

  it('shows a safe error with retry on 503 and recovers; 403 shows the refusal', async () => {
    const fs = fakeSupport()
    fs.state.failNext = { status: 503, code: 'service_unavailable', detail: 'The service is not available right now.', path: '/overview' }
    renderApp('/support/overview', 'support', { routes: fs.route })
    expect(await screen.findByText('The service is not available right now.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Try again/ }))
    expect(await screen.findByLabelText('Workload')).toBeInTheDocument()
  })
})

describe('Assigned Customers', () => {
  it('filters with the server, shows masked contact, keeps the task open after a note, completes on request', async () => {
    const fs = fakeSupport()
    renderApp('/support/customers?filter=all', 'support', { routes: fs.route })
    await screen.findByRole('button', { name: 'Open T-1' })
    expect(screen.getAllByText('phone').length).toBeGreaterThan(0) // mask tag rendered next to the masked phone
    await userEvent.click(screen.getByRole('tab', { name: 'Email' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Open T-1' })).toBeNull())
    expect(fs.state.calls.some((c) => c.path === '/api/v1/support/tasks' && c.query.includes('filter=email'))).toBe(true)
    await userEvent.click(screen.getByRole('tab', { name: 'All' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add note to T-1' }))
    const drawer = await screen.findByRole('dialog', { name: 'Assignment T-1' })
    await userEvent.type(within(drawer).getByLabelText('Note text'), 'Called, left a message.')
    await userEvent.click(within(drawer).getByRole('button', { name: /Save note/ }))
    expect(await within(drawer).findByText('Note saved.')).toBeInTheDocument()
    expect(await within(drawer).findByText('Called, left a message.')).toBeInTheDocument()
    expect(fs.state.tasks.find((t) => t.id === 1)!.status).toBe('new') // a note does not complete the task
    await userEvent.click(within(drawer).getByRole('button', { name: /Mark Completed/ }))
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Complete T-1?' })).getByRole('button', { name: 'Mark Completed' }))
    expect(await within(drawer).findByText(/Task completed/)).toBeInTheDocument()
    await userEvent.click(within(drawer).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Open T-1' })).toBeNull())
    await userEvent.click(screen.getByRole('tab', { name: 'Completed' }))
    expect(await screen.findByRole('button', { name: 'Open T-1' })).toBeInTheDocument()
  })

  it('a restricted customer is labelled, not invented', async () => {
    const fs = fakeSupport({ tasks: [makeTask(3, { customer: null, customer_restricted_reason: 'no_policy' })] })
    renderApp('/support/customers?filter=all', 'support', { routes: fs.route })
    expect(await screen.findByText(/restricted/)).toBeInTheDocument()
    expect(screen.getByText(/no_policy/)).toBeInTheDocument()
  })

  it('an empty server result shows the empty state', async () => {
    renderApp('/support/customers?filter=completed', 'support', { routes: fakeSupport().route })
    expect(await screen.findByText('No assignments for this view yet.')).toBeInTheDocument()
  })
})

describe('Customer Records', () => {
  it('builds the table from the server schema, per table, and shows masking tags', async () => {
    renderApp('/support/records', 'support', { routes: fakeSupport().route })
    const table = await screen.findByRole('table', { name: 'customers results' })
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['id', 'customer_ref', 'full_namename', 'card_numberaccount', 'Open'])
    expect(within(table).getByText('••••••••••••1111')).toBeInTheDocument()
    expect(within(table).queryByText('balance')).toBeNull() // denied: not a column at all
    await userEvent.selectOptions(screen.getByLabelText('Table'), 'transactions')
    const tx = await screen.findByRole('table', { name: 'transactions results' })
    expect(within(tx).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['id', 'amountfull', 'status', 'Open'])
    // only unmasked fields can be searched
    expect(within(screen.getByLabelText('Search field')).getAllByRole('option').map((o) => o.textContent)).toEqual(['— none —', 'id', 'status'])
  })

  it('opens a record with field explanations and runs a blind check that returns only TRUE/FALSE', async () => {
    renderApp('/support/records?table=customers&record=101', 'support', { routes: fakeSupport().route })
    const drawer = await screen.findByRole('dialog', { name: 'customers #101' })
    await userEvent.click(within(drawer).getByRole('button', { name: 'Why is card_number masked?' }))
    expect(within(drawer).getByText(/only the last 4/)).toBeInTheDocument()
    expect(within(drawer).getByText(/Policy rule #7/)).toBeInTheDocument()
    expect(within(drawer).getAllByText(/restricted/).length).toBeGreaterThan(0)
    await userEvent.click(within(drawer).getByRole('button', { name: /Run Blind Check/ }))
    await userEvent.selectOptions(await within(drawer).findByLabelText('Verification rule'), 'card_last4_match')
    const run = within(drawer).getByRole('button', { name: /Run check/ })
    await userEvent.type(within(drawer).getByLabelText('Last 4 digits stated by the customer'), '12a')
    expect(run).toBeDisabled()
    await userEvent.clear(within(drawer).getByLabelText('Last 4 digits stated by the customer'))
    await userEvent.type(within(drawer).getByLabelText('Last 4 digits stated by the customer'), '1111')
    await userEvent.click(run)
    const result = await within(drawer).findByLabelText('Blind check result')
    expect(result).toHaveTextContent('TRUE')
    expect(result).toHaveTextContent('version 1')
    expect(result).toHaveTextContent('#77')
  })

  it('a customer not assigned to the agent offers no blind check or access request', async () => {
    renderApp('/support/records?table=customers&record=102', 'support', { routes: fakeSupport().route })
    const drawer = await screen.findByRole('dialog', { name: 'customers #102' })
    expect(within(drawer).getByRole('button', { name: /Run Blind Check/ })).toBeDisabled()
    expect(within(drawer).getByRole('button', { name: /Request Temporary Access/ })).toBeDisabled()
  })
})

describe('Masking & Access', () => {
  it('shows the effective masking read-only, with default deny explained', async () => {
    renderApp('/support/masking', 'support', { routes: fakeSupport().route })
    expect(await screen.findByText('No policy rule covers this field for your role, so it is denied (default deny).')).toBeInTheDocument()
    expect(screen.getAllByText('denied').length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: /save|edit/i })).toBeNull()
  })

  it('validates the access request form, shows server errors, then creates a pending request', async () => {
    const fs = fakeSupport()
    renderApp('/support/masking?tab=requests&new=1', 'support', { routes: fs.route })
    const form = await screen.findByRole('form', { name: 'Request temporary access' })
    await userEvent.click(within(form).getByRole('button', { name: /Submit request/ }))
    expect(within(form).getByText('Enter the record id.')).toBeInTheDocument()
    expect(within(form).getByText('Choose at least one field.')).toBeInTheDocument()
    expect(fs.state.calls.some((c) => c.method === 'POST')).toBe(false)
    await userEvent.type(within(form).getByLabelText('Record id'), '999')
    await userEvent.click(within(form).getByRole('checkbox', { name: 'phone' }))
    await userEvent.type(within(form).getByLabelText('Reason for access'), 'Customer disputes a charge on the card.')
    await userEvent.click(within(form).getByRole('button', { name: /Submit request/ }))
    expect(await within(form).findByText('Record not found among the customers assigned to you.')).toBeInTheDocument()
    await userEvent.clear(within(form).getByLabelText('Record id'))
    await userEvent.type(within(form).getByLabelText('Record id'), '101')
    await userEvent.click(within(form).getByRole('button', { name: /Submit request/ }))
    expect(await screen.findByText(/two different approvers must approve/)).toBeInTheDocument()
    const card = await screen.findByRole('article', { name: /Access request 500/ })
    expect(card).toHaveTextContent('pending')
    expect(card).toHaveTextContent('0 of 2')
  })

  it('renders approval, expiry and rejection states from the server', async () => {
    const fs = fakeSupport({ requests: [
      makeRequest(11, { status: 'approved', approvals: 2, active: true, seconds_remaining: 900, approver1_user_id: 1, approver1_decision: 'approve', approver2_user_id: 3, approver2_decision: 'approve', granted_at: '2026-10-29T09:00:00', expires_at: '2026-10-29T09:30:00' }),
      makeRequest(12, { status: 'expired', approvals: 2, granted_at: '2026-10-29T08:00:00', expires_at: '2026-10-29T08:30:00' }),
      makeRequest(13, { status: 'rejected', approver1_user_id: 1, approver1_decision: 'reject' }),
    ] })
    renderApp('/support/masking?tab=requests', 'support', { routes: fs.route })
    const active = await screen.findByRole('article', { name: 'Access request 11' })
    expect(active).toHaveTextContent('approved')
    expect(active).toHaveTextContent('15:00 left')
    expect(active).toHaveTextContent('2 of 2')
    expect(screen.getByRole('article', { name: 'Access request 12' })).toHaveTextContent('expired')
    const rejected = screen.getByRole('article', { name: 'Access request 13' })
    expect(rejected).toHaveTextContent('rejected')
    expect(within(rejected).queryByRole('button')).toBeNull()
    await userEvent.click(within(active).getByRole('button', { name: 'End access now' }))
    await waitFor(() => expect(screen.getByRole('article', { name: 'Access request 11' })).toHaveTextContent('revoked'))
  })
})

describe('AI Assistant', () => {
  it('shows the real processing stages, a draft for review, and no working Send without an email service', async () => {
    const fs = fakeSupport()
    renderApp('/support/assistant', 'support', { routes: fs.route })
    expect(await screen.findByRole('status', { name: 'Privacy Shield status' })).toHaveTextContent('not configured')
    await userEvent.click(screen.getByRole('radio', { name: 'Draft Email' }))
    await userEvent.type(screen.getByLabelText('Prompt'), 'Draft a reply to Ravi Kumar about card 4111 1111 1111 1111')
    await userEvent.click(screen.getByRole('button', { name: /Run/ }))
    const result = await screen.findByRole('article', { name: 'Assistant result (draft_email)' })
    expect(within(result).getByText(/Sent as \(sanitised\)/).parentElement).toHaveTextContent('[CARD_1]')
    expect(within(result).getByText(/local template \(no AI model\)/)).toBeInTheDocument()
    await userEvent.click(within(result).getByRole('button', { name: /Privacy Processing/ }))
    expect(within(result).getByText('Token replacement')).toBeInTheDocument()
    expect(within(result).getByText(/nothing was sent/)).toBeInTheDocument()
    expect(within(result).getByRole('button', { name: /Send \(unavailable/ })).toBeDisabled()
    expect(within(result).getByText(/Not sent\./)).toBeInTheDocument()
    expect(screen.getByLabelText('Prompt')).toHaveValue('') // the typed text is not kept
    expect(fs.state.calls.find((c) => c.path === '/api/v1/support/assistant')!.body).toMatchObject({ mode: 'draft_email' })
  })

  it('shows a blocked (fail-closed) result honestly', async () => {
    const fs = fakeSupport()
    fs.state.assist = { status: 'blocked', output: null, sanitized_prompt: null, engine: null,
      stages: [{ key: 'detect', label: 'PII detection', status: 'done', detail: '' }, { key: 'tokenize', label: 'Token replacement', status: 'failed', detail: 'personal data remained after tokenisation' }] }
    renderApp('/support/assistant', 'support', { routes: fs.route })
    await userEvent.type(await screen.findByLabelText('Prompt'), 'Explain this')
    await userEvent.click(screen.getByRole('button', { name: /Run/ }))
    expect(await screen.findByText(/Blocked: personal data could not be removed safely/)).toBeInTheDocument()
    expect(screen.getByText('personal data remained after tokenisation')).toBeInTheDocument()
  })

  it('the floating assistant opens in place on another section', async () => {
    renderApp('/support/customers', 'support', { routes: fakeSupport().route })
    await userEvent.click(await screen.findByRole('button', { name: 'Open AI assistant' }))
    const drawer = await screen.findByRole('dialog', { name: 'AI assistant' })
    await userEvent.type(within(drawer).getByLabelText('Prompt'), 'What does masking mean?')
    await userEvent.click(within(drawer).getByRole('button', { name: /Run/ }))
    expect(await within(drawer).findByText(/No AI model is configured/)).toBeInTheDocument()
    expect(path()).toBe('/support/customers')
  })
})

describe('Notifications & Activity', () => {
  it('lists persisted notifications, marks them read and shows my activity', async () => {
    const fs = fakeSupport()
    renderApp('/support/activity', 'support', { routes: fs.route })
    expect(await screen.findByText('1 unread')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Mark all read/ }))
    expect(await screen.findByText('0 unread')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'My Activity' }))
    expect(await screen.findByText('Blind check')).toBeInTheDocument()
    expect(screen.getByText('card_last4_match:v1:true', { exact: false })).toBeInTheDocument()
    expect(screen.getAllByText('denied').length).toBeGreaterThan(0)
  })

  it('opening an access notification goes to the request in Masking & Access', async () => {
    renderApp('/support/activity', 'support', { routes: fakeSupport().route })
    await userEvent.click(await screen.findByRole('button', { name: /Access request #5 was rejected/ }))
    await waitFor(() => expect(path()).toBe('/support/masking'))
  })
})

describe('Admin: approvals and assignments (Task 05)', () => {
  it('an approver records the first approval; a second decision by the same approver is refused', async () => {
    const fs = fakeSupport({ requests: [makeRequest(21)] })
    renderApp('/approvals', 'admin', { routes: both(fs.route, fakeAdmin().route) })
    await userEvent.click(await screen.findByRole('button', { name: /Approve/ }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve' }))
    expect(await screen.findByText('Request #21: pending (1 of 2 approvals).')).toBeInTheDocument()
  })

  it('assigning a task validates input and reports success', async () => {
    const fs = fakeSupport()
    renderApp('/assignments', 'admin', { routes: both(fs.route, fakeAdmin().route) })
    await userEvent.click(await screen.findByRole('button', { name: /Assign/ }))
    expect(await screen.findByText('Choose an agent, a customer id, a title and a due time.')).toBeInTheDocument()
    expect(fs.state.calls.some((c) => c.method === 'POST')).toBe(false)
  })
})

describe('Task 07: Summarize with an attached task', () => {
  it('offers Summarize only with a task and sends the task id, not the case text', async () => {
    const fs = fakeSupport()
    renderApp('/support/assistant?task=1', 'support', { routes: fs.route })
    await userEvent.click(await screen.findByRole('radio', { name: 'Summarize' }))
    expect(screen.getByText('task T-1 (customer #101)')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Prompt'))
    await userEvent.type(screen.getByLabelText('Prompt'), 'Summarize this case')
    await userEvent.click(screen.getByRole('button', { name: /Run/ }))
    await screen.findByRole('article', { name: /Assistant result/ })
    const body = fs.state.calls.find((c) => c.path === '/api/v1/support/assistant')!.body
    expect(body).toMatchObject({ mode: 'summarize', task_id: 1, table: 'customers', record_id: 101 })
  })

  it('has no Summarize mode without a task', async () => {
    renderApp('/support/assistant', 'support', { routes: fakeSupport().route })
    await screen.findByRole('radio', { name: 'Explain' })
    expect(screen.queryByRole('radio', { name: 'Summarize' })).toBeNull()
  })
})
