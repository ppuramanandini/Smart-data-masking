import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../../test/renderApp'
import { fakeFraud } from '../../test/fakeFraud'
import { fakeAdmin } from '../../test/fakeAdmin'
import type { FakeRoute } from '../../test/fakeApi'
import { FRAUD_NAV, roleById } from '../../data/roles'

// Isolated UI tests for the Fraud Investigator workspace (Task 08) against an in-memory fake of what the server persists.
// The real worker, rules, events, knowledge pipeline, policy and MySQL behaviour are tested by
// backend/tests/mysql/test_mysql_fraud.py and the live e2e check.

const path = () => screen.getByTestId('path').textContent
const SLOW = { timeout: 4000 }
const SECTIONS: [string, string][] = [
  ['Overview', '/fraud/overview'], ['Customer Records', '/fraud/records'], ['Investigation Tickets', '/fraud/tickets'], ['Knowledge Base', '/fraud/knowledge'],
  ['Masking & Access', '/fraud/masking'], ['AI Assistant', '/fraud/assistant'], ['Notifications & Activity', '/fraud/activity'],
]
const both = (a: FakeRoute, b: FakeRoute): FakeRoute => async (req) => (await a(req)) ?? b(req)

describe('Fraud Investigator workspace frame', () => {
  it('has exactly the seven sections in order, each in the shared frame with the floating assistant, and no workflow page', async () => {
    expect(FRAUD_NAV.map((n) => n.label)).toEqual(SECTIONS.map(([l]) => l))
    renderApp('/fraud/overview', 'fraud', { routes: fakeFraud().route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' }, SLOW)
    const nav = screen.getByRole('navigation')
    expect(within(nav).getAllByRole('link').map((a) => a.textContent?.trim())).toEqual(SECTIONS.map(([l]) => l))
    expect(screen.queryByRole('link', { name: /Agent Workflows/ })).toBeNull()
    expect(screen.getByText('Fraud Investigator', { selector: '.role-chip' })).toBeInTheDocument()
    for (const [label, to] of SECTIONS) {
      await userEvent.click(within(nav).getByRole('link', { name: label }))
      expect(await screen.findByRole('heading', { level: 1, name: label }, SLOW)).toBeInTheDocument()
      expect(path()).toBe(to)
      expect(screen.getByRole('button', { name: 'Open AI assistant' })).toBeInTheDocument()
    }
  }, 20_000) // seven page loads in one test

  it.each(['support', 'analyst', 'admin'] as const)('%s cannot open the fraud workspace and no fraud API call is made', async (id) => {
    const ff = fakeFraud()
    for (const p of ['/fraud/overview', '/fraud/tickets']) {
      const view = renderApp(p, id, { routes: both(ff.route, fakeAdmin().route) })
      await waitFor(() => expect(path()).toBe(roleById(id)!.home))
      view.unmount()
    }
    expect(ff.state.calls.filter((c) => c.path.startsWith('/api/v1/fraud/'))).toEqual([])
  })
})

describe('Overview', () => {
  it('shows server KPIs, charts and the small-group notice', async () => {
    renderApp('/fraud/overview', 'fraud', { routes: fakeFraud().route })
    const kpis = await screen.findByLabelText('Fraud KPIs', {}, SLOW)
    for (const label of ['Total Open Cases', 'Critical Alerts', 'Investigations In Progress', 'Awaiting Human Review', 'Agent Resolved', 'Escalated Cases']) {
      expect(within(kpis).getByText(label)).toBeInTheDocument()
    }
    expect(within(kpis).getByText('Agent Resolved').parentElement).toHaveTextContent('2')
    expect(screen.getAllByText(/fewer than 5 cases are hidden/).length).toBeGreaterThan(0)
    await userEvent.click(within(screen.getByLabelText('Recent investigations')).getByRole('button', { name: 'Open FC-00001' }))
    expect(path()).toBe('/fraud/tickets')
  })
})

describe('Investigation Tickets', () => {
  it('offers Agent Execute only on eligible tickets and explains the others', async () => {
    renderApp('/fraud/tickets', 'fraud', { routes: fakeFraud().route })
    const table = await screen.findByRole('table', { name: 'Tickets' }, SLOW)
    expect(within(table).getByRole('button', { name: 'Agent Execute FC-00001' })).toBeInTheDocument()
    expect(within(table).queryByRole('button', { name: 'Agent Execute FC-00003' })).toBeNull() // human required
    expect(within(table).queryByRole('button', { name: 'Agent Execute FC-00004' })).toBeNull() // awaiting evidence
    expect(within(table).getByText('Critical alerts are always investigated by a human.')).toBeInTheDocument()
    expect(within(table).getByText('Human Required')).toBeInTheDocument()
    expect(within(table).getByText('Awaiting Evidence')).toBeInTheDocument()
  })

  it('runs one ticket and shows the persisted events, checks, citations and resolution in the panel', async () => {
    const ff = fakeFraud()
    const { fake } = renderApp('/fraud/tickets', 'fraud', { routes: ff.route })
    await userEvent.click(await screen.findByRole('button', { name: 'Agent Execute FC-00001' }, SLOW))
    const post = ff.state.calls.find((c) => c.method === 'POST' && c.path.endsWith('/cases/1/execute'))!
    expect((post.body as { idempotency_key: string }).idempotency_key).toMatch(/^exec-/)
    expect(fake.state.calls.find((c) => c.path.endsWith('/cases/1/execute'))!.headers['X-CSRF-Token']).toBe(fake.state.csrf)
    const panel = await screen.findByRole('region', { name: 'Execution panel' }, SLOW)
    expect((await within(panel).findAllByText('Loaded 6 evidence record(s).', {}, SLOW)).length).toBeGreaterThan(0)
    expect(within(panel).getByText('Unusual transaction frequency')).toBeInTheDocument()
    expect(within(panel).getByText(/not a probability/)).toBeInTheDocument()
    expect(within(panel).getByText(/Fraud Investigation Policy v1, passage 4, page 4/)).toBeInTheDocument()
    expect(within(panel).getByText(/Review the flagged checks/)).toBeInTheDocument()
    expect(within(panel).getByText('fraud-investigation/1.0 · attempt 1')).toBeInTheDocument()
    expect(path()).toBe('/fraud/tickets') // the panel opens inside the page; no navigation
    expect(screen.getByRole('table', { name: 'Tickets' })).toBeInTheDocument() // the table stays visible
  })

  it('shows the server refusal when a ticket is no longer eligible', async () => {
    const ff = fakeFraud()
    renderApp('/fraud/tickets', 'fraud', { routes: ff.route })
    const btn = await screen.findByRole('button', { name: 'Agent Execute FC-00002' }, SLOW)
    ff.state.cases[1].eligibility = { label: 'blocked', reason: 'already_running', explanation: 'An execution is already queued or running for this case.' }
    await userEvent.click(btn)
    expect(await screen.findByText('An execution is already queued or running for this case.', { selector: '.error *, .error' }, SLOW)).toBeInTheDocument()
  })

  it('validates a mixed selection, explains exclusions, and runs the batch with a summary', async () => {
    const ff = fakeFraud()
    renderApp('/fraud/tickets', 'fraud', { routes: ff.route })
    for (const ref of ['FC-00001', 'FC-00002', 'FC-00003', 'FC-00004']) await userEvent.click(await screen.findByRole('checkbox', { name: `Select ${ref}` }, SLOW))
    await userEvent.click(screen.getByRole('button', { name: /Run Selected Agents \(4\)/ }))
    const dialog = await screen.findByRole('dialog', {}, SLOW)
    const v = within(dialog).getByLabelText('Pre-execution validation')
    expect(v).toHaveTextContent('Total selected4')
    expect(v).toHaveTextContent('Eligible2')
    expect(within(v).getByText(/Critical alerts are always investigated by a human/)).toBeInTheDocument()
    expect(within(v).getByText(/not linked to a transaction/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Run 2 ticket(s)' }))
    const panel = await screen.findByRole('region', { name: 'Batch panel' }, SLOW)
    expect(await within(panel).findByLabelText('Batch summary', {}, SLOW)).toHaveTextContent('selected 4, executed 2, agent resolved 1')
    expect(within(panel).getByRole('table', { name: 'Batch tickets' })).toBeInTheDocument()
    const start = ff.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/fraud/batches')!
    expect((start.body as { case_ids: number[] }).case_ids).toEqual([1, 2, 3, 4])
  })

  it('opens a ticket with its evidence, timeline and investigator actions', async () => {
    renderApp('/fraud/tickets?case=1', 'fraud', { routes: fakeFraud().route })
    const drawer = await screen.findByRole('dialog', { name: /FC-00001/ }, SLOW)
    expect(within(drawer).getByText('Investigation history')).toBeInTheDocument()
    expect(within(drawer).getByRole('button', { name: /Agent Execute/ })).toBeInTheDocument()
    expect(within(drawer).getByText('from alert FRA-D00001')).toBeInTheDocument()
  })
})

describe('Knowledge Base', () => {
  it('uploads files one request each and shows server rejections and retrieval citations', async () => {
    const ff = fakeFraud()
    renderApp('/fraud/knowledge', 'fraud', { routes: ff.route })
    const input = (await screen.findByLabelText('Upload files', {}, SLOW)) as HTMLInputElement
    await userEvent.upload(input, [new File(['velocity policy'], 'policy.txt', { type: 'text/plain' }), new File(['MZ'], 'tool.exe', { type: 'application/octet-stream' })], { applyAccept: false })
    const results = await screen.findByLabelText('Upload results', {}, SLOW)
    expect(results).toHaveTextContent('policy.txt: stored as document')
    expect(results).toHaveTextContent('tool.exe: The file was rejected and nothing was stored. (unsupported type)')
    const posts = ff.state.calls.filter((c) => c.method === 'POST' && c.path === '/api/v1/knowledge')
    expect(posts).toHaveLength(2)
    expect(posts[0].query).toContain('filename=policy.txt')
    expect(posts[0].query).toContain('category=fraud_policy')
    await userEvent.type(screen.getByLabelText('Retrieval question'), 'velocity card testing')
    await userEvent.click(screen.getByRole('button', { name: /Retrieve/ }))
    expect(await screen.findByText(/Fraud Investigation Policy v1/, { selector: 'strong' }, SLOW)).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Retrieval question'))
    await userEvent.type(screen.getByLabelText('Retrieval question'), 'quantum physics')
    await userEvent.click(screen.getByRole('button', { name: /Retrieve/ }))
    expect(await screen.findByText(/No relevant approved knowledge source was retrieved/, {}, SLOW)).toBeInTheDocument()
  })
})

describe('Masking & Access, AI Assistant, Activity', () => {
  it('requests temporary evidence access tied to a ticket with a purpose', async () => {
    const ff = fakeFraud()
    renderApp('/fraud/masking?tab=requests&new=1&table=customers&record=201&case=1', 'fraud', { routes: ff.route })
    const form = await screen.findByRole('form', { name: 'Temporary evidence access request' }, SLOW)
    await userEvent.click(await within(form).findByRole('checkbox', { name: 'phone' }, SLOW))
    await userEvent.type(within(form).getByLabelText('Business reason'), 'Customer disputes the alerted card payment.')
    await userEvent.type(within(form).getByLabelText('Evidence purpose'), 'verify by phone')
    await waitFor(() => expect(within(form).getByLabelText('Ticket')).toHaveValue('1'))
    await userEvent.click(within(form).getByRole('button', { name: /Submit request/ }))
    expect(await screen.findByText(/Request #61 submitted/, {}, SLOW)).toBeInTheDocument()
    const body = ff.state.calls.find((c) => c.method === 'POST' && c.path === '/api/v1/fraud/access-requests')!.body
    expect(body).toMatchObject({ table: 'customers', record_id: 201, fields: ['phone'], fraud_case_id: 1, purpose: 'verify by phone' })
  })

  it('the assistant shows the sources the server retrieved', async () => {
    renderApp('/fraud/assistant', 'fraud', { routes: fakeFraud().route })
    await userEvent.type(await screen.findByLabelText('Prompt', {}, SLOW), 'What does policy say about card 4111 1111 1111 1111?')
    await userEvent.click(screen.getByRole('button', { name: /Run/ }))
    const sources = await screen.findByLabelText('Cited sources', {}, SLOW)
    expect(sources).toHaveTextContent('[1] Fraud Investigation Policy v1 §4 p.4')
  })

  it('shows notifications and the investigator\'s own activity', async () => {
    renderApp('/fraud/activity', 'fraud', { routes: fakeFraud().route })
    expect(await screen.findByText(/FC-00001 needs your review/, {}, SLOW)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'My Activity' }))
    expect(await screen.findByText('Investigation execution', { selector: 'td' }, SLOW)).toBeInTheDocument()
  })
})

describe('Admin fraud oversight', () => {
  it('previews and confirms case creation, and changes priority', async () => {
    const ff = fakeFraud()
    renderApp('/fraud-cases', 'admin', { routes: both(ff.route, fakeAdmin().route) })
    await screen.findByRole('table', { name: 'Fraud cases' }, SLOW)
    await userEvent.click(screen.getByRole('button', { name: /Create cases from alerts/ }))
    const dialog = await screen.findByRole('dialog', {}, SLOW)
    expect(dialog).toHaveTextContent('3 open fraud alert(s) have no case yet')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create 3 case(s)' }))
    expect(await screen.findByText('3 case(s) created and assigned round-robin.', {}, SLOW)).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Priority of FC-00001'), 'critical')
    await waitFor(() => expect(ff.state.calls.some((c) => c.method === 'PATCH' && (c.body as { priority?: string }).priority === 'critical')).toBe(true))
    expect(screen.queryByRole('button', { name: /Agent Execute/ })).toBeNull() // administrators never execute
  })
})
