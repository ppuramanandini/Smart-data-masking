import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../../test/renderApp'
import { fakeAnalyst } from '../../test/fakeAnalyst'
import { fakeSupport } from '../../test/fakeSupport'
import { fakeAdmin } from '../../test/fakeAdmin'
import type { FakeRoute } from '../../test/fakeApi'

// Isolated UI tests for the Data Analyst workspace (Task 06) against an in-memory API fake. The real parser, policy,
// masking, small-group protection, exports and history are tested against MySQL in backend/tests/mysql/test_mysql_analyst.py.

const path = () => screen.getByTestId('path').textContent
const SECTIONS: [string, string][] = [
  ['Overview', '/analyst/overview'], ['Customer Records', '/analyst/records'], ['Masking & Access', '/analyst/masking'],
  ['AI Assistant', '/analyst/assistant'], ['Notifications & Activity', '/analyst/activity'],
]
const both = (a: FakeRoute, b: FakeRoute): FakeRoute => async (req) => (await a(req)) ?? b(req)

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:x') as typeof URL.createObjectURL
  URL.revokeObjectURL = vi.fn() as typeof URL.revokeObjectURL
})
afterEach(() => vi.restoreAllMocks())

async function typeSql(text: string) {
  const editor = await screen.findByLabelText('SQL query')
  await userEvent.clear(editor)
  await userEvent.type(editor, text)
}

describe('Analyst workspace frame', () => {
  it('has exactly the five sections in order, the same frame, the floating assistant and no Assigned Customers page', async () => {
    renderApp('/analyst/overview', 'analyst', { routes: fakeAnalyst().route })
    await screen.findByRole('heading', { level: 1, name: 'Overview' })
    const nav = screen.getByRole('navigation')
    expect(within(nav).getAllByRole('link').map((l) => l.textContent)).toEqual(SECTIONS.map(([l]) => l))
    for (const [label, to] of SECTIONS) {
      await userEvent.click(within(nav).getByRole('link', { name: label }))
      expect(await screen.findByRole('heading', { level: 1, name: label })).toBeInTheDocument()
      expect(path()).toBe(to)
      expect(screen.getByRole('button', { name: 'Open AI assistant' })).toBeInTheDocument()
      expect(screen.getAllByText('Data Analyst').length).toBeGreaterThan(0)
    }
    expect(screen.queryByRole('link', { name: 'Assigned Customers' })).toBeNull()
    expect(document.querySelector('.shell')!.className).toContain('theme-workspace')
  })

  it('the bell shows the unread count from the server', async () => {
    renderApp('/analyst/overview', 'analyst', { routes: fakeAnalyst().route })
    expect(await screen.findByRole('button', { name: 'Notifications (1 unread)' })).toBeInTheDocument()
  })

  it.each(['support', 'admin', 'fraud', 'loan'])('%s cannot open analyst pages and no analyst API call is made', async (role) => {
    const fa = fakeAnalyst()
    renderApp('/analyst/records', role, { routes: both(fa.route, both(fakeSupport().route, fakeAdmin().route)) })
    await waitFor(() => expect(path()).not.toBe('/analyst/records'))
    expect(fa.state.calls.filter((c) => c.path.startsWith('/api/v1/analyst'))).toEqual([])
  })

  it('the analyst cannot open support or admin pages', async () => {
    const fa = fakeAnalyst()
    for (const p of ['/support/overview', '/overview', '/approvals']) {
      const view = renderApp(p, 'analyst', { routes: fa.route })
      await waitFor(() => expect(path()).toBe('/analyst/overview'))
      view.unmount()
    }
  })
})

describe('Overview', () => {
  it('shows server KPIs, charts, the distribution and Quick Analysis', async () => {
    renderApp('/analyst/overview', 'analyst', { routes: fakeAnalyst().route })
    const kpis = await screen.findByLabelText('Analyst KPIs')
    expect(within(kpis).getByText('Queries Executed').parentElement).toHaveTextContent('4')
    expect(within(kpis).getByText('Exports Completed').parentElement).toHaveTextContent('1')
    expect(within(kpis).getByText('Accessible Tables').parentElement).toHaveTextContent('2')
    expect(screen.getByLabelText('Data Volume Over Time')).toBeInTheDocument()
    expect(screen.getByLabelText('Query Activity')).toBeInTheDocument()
    expect(await screen.findByText(/groups with fewer than 5 rows are hidden \(1 hidden\)/)).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Reopen query 7' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Quick Analysis/ }))
    expect(path()).toBe('/analyst/records')
  })

  it('switching the period asks the server again and errors are shown with retry', async () => {
    const fa = fakeAnalyst()
    fa.state.failNext = { status: 503, code: 'service_unavailable', detail: 'The service is not available right now.', path: '/overview' }
    renderApp('/analyst/overview', 'analyst', { routes: fa.route })
    expect(await screen.findByText('The service is not available right now.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Try again/ }))
    await screen.findByLabelText('Analyst KPIs')
    await userEvent.click(screen.getByRole('radio', { name: '7 days' }))
    await waitFor(() => expect(fa.state.calls.some((c) => c.path === '/api/v1/analyst/overview' && c.query.includes('days=7'))).toBe(true))
  })
})

describe('Customer Records', () => {
  it('lists only permitted schema, runs SQL and shows masked results with status, duration and row count', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    const fields = await screen.findByLabelText('Available fields')
    expect(within(fields).getByRole('button', { name: /channel/ })).toBeDisabled()
    expect(within(fields).getByRole('button', { name: /counterparty/ })).toHaveTextContent('full')
    await typeSql('SELECT id, status, counterparty, amount FROM transactions')
    await userEvent.click(screen.getByRole('button', { name: /Run Query/ }))
    const result = await screen.findByLabelText('Query result')
    expect(result).toHaveTextContent('succeeded')
    expect(result).toHaveTextContent('3 row(s)')
    expect(result).toHaveTextContent('12 ms')
    expect(result).toHaveTextContent('1 small group(s) hidden')
    const grid = within(result).getByRole('table', { name: 'Result rows' })
    expect(within(grid).getAllByText('••••••')).toHaveLength(3)
    expect(within(grid).getAllByText('full').length).toBeGreaterThan(0) // the masking tag
    expect(fa.state.calls.find((c) => c.path === '/api/v1/analyst/queries/run')!.body).toMatchObject({ mode: 'sql' })
  })

  it('shows validation feedback with line and column, formats and clears', async () => {
    renderApp('/analyst/records', 'analyst', { routes: fakeAnalyst().route })
    await typeSql('SELECT id FROM customers WHERE card_number = 1')
    await userEvent.click(screen.getByRole('button', { name: /Validate/ }))
    const fb = await screen.findByLabelText('Validation feedback')
    expect(fb).toHaveTextContent('masked column use')
    expect(fb).toHaveTextContent('line 1, column 32')
    await typeSql('select id   from transactions')
    await userEvent.click(screen.getByRole('button', { name: /Format SQL/ }))
    await waitFor(() => expect(screen.getByLabelText('SQL query')).toHaveValue('SELECT id\nFROM transactions'))
    await userEvent.click(screen.getByRole('button', { name: /Clear Query/ }))
    expect(screen.getByLabelText('SQL query')).toHaveValue('')
  })

  it('a rejected query shows the reason and no rows', async () => {
    renderApp('/analyst/records', 'analyst', { routes: fakeAnalyst().route })
    await typeSql('DELETE FROM transactions')
    await userEvent.click(screen.getByRole('button', { name: /Run Query/ }))
    expect(await screen.findByText(/Only read-only SELECT queries are allowed/)).toBeInTheDocument()
    expect(screen.getByLabelText('Query result')).toHaveTextContent('denied')
    expect(screen.queryByRole('table', { name: 'Result rows' })).toBeNull()
  })

  it('natural language generates SQL for review, labelled as the fallback, and runs only on request', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    await userEvent.click(await screen.findByRole('tab', { name: 'Natural Language' }))
    await userEvent.type(screen.getByLabelText('Natural language request'), 'count transactions by status')
    await userEvent.click(screen.getByRole('button', { name: /Generate SQL/ }))
    const gen = await screen.findByLabelText('Generated SQL')
    expect(gen).toHaveTextContent('deterministic fallback (no AI model)')
    expect(gen).toHaveTextContent('GROUP BY status')
    expect(fa.state.calls.some((c) => c.path === '/api/v1/analyst/queries/run')).toBe(false)
    await userEvent.click(within(gen).getByRole('button', { name: /Run/ }))
    await screen.findByLabelText('Query result')
    expect(fa.state.calls.find((c) => c.path === '/api/v1/analyst/queries/run')!.body).toMatchObject({ mode: 'natural_language' })
    await userEvent.clear(screen.getByLabelText('Natural language request'))
    await userEvent.type(screen.getByLabelText('Natural language request'), 'identify unusual patterns')
    await userEvent.click(screen.getByRole('button', { name: /Generate SQL/ }))
    expect(await screen.findByText(/not understood without an AI model/)).toBeInTheDocument()
  })

  it('visualizes with permitted dimensions only, and downloads CSV and Excel', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    await typeSql('SELECT id, status, counterparty, amount FROM transactions')
    await userEvent.click(screen.getByRole('button', { name: /Run Query/ }))
    await screen.findByLabelText('Query result')
    await userEvent.click(screen.getByRole('button', { name: /Visualize/ }))
    const panel = screen.getByLabelText('Visualize results')
    const dims = within(within(panel).getByLabelText('Dimension')).getAllByRole('option').map((o) => o.textContent)
    expect(dims).toEqual(['id', 'status']) // the masked counterparty is never offered
    await userEvent.selectOptions(within(panel).getByLabelText('Dimension'), 'status')
    await userEvent.click(within(panel).getByRole('button', { name: /Build chart/ }))
    expect(await within(panel).findByText(/computed on the server from query/)).toBeInTheDocument()
    expect(within(panel).getByText(/fewer than 5 rows are hidden/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /CSV/ }))
    await userEvent.click(screen.getByRole('button', { name: /Excel/ }))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(2))
    const exports = fa.state.calls.filter((c) => c.path.endsWith('/export')).map((c) => c.body)
    expect(exports).toEqual([{ format: 'csv' }, { format: 'xlsx' }])
  })

  it('a denied export is reported and nothing is downloaded', async () => {
    const fa = fakeAnalyst()
    fa.state.denyExport = true
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    await typeSql('SELECT id, counterparty FROM transactions')
    await userEvent.click(screen.getByRole('button', { name: /Run Query/ }))
    await screen.findByLabelText('Query result')
    await userEvent.click(screen.getByRole('button', { name: /CSV/ }))
    expect(await screen.findByText(/No export rule allows these columns/)).toBeInTheDocument()
    expect(URL.createObjectURL).not.toHaveBeenCalled()
  })

  it('saves, lists, reruns and reopens queries from history', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    await typeSql('SELECT status FROM transactions')
    await userEvent.click(screen.getByRole('button', { name: /^Save$/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Save query' })
    await userEvent.type(within(dialog).getByLabelText('Query name'), 'Statuses')
    await userEvent.click(within(dialog).getByRole('button', { name: /Save/ }))
    const saved = await screen.findByRole('table', { name: 'Saved queries' })
    expect(within(saved).getByText('Statuses')).toBeInTheDocument()
    expect(within(saved).getByText('runnable')).toBeInTheDocument()
    await userEvent.click(within(saved).getByRole('button', { name: 'Run Statuses' }))
    expect(await screen.findByLabelText('Query result')).toHaveTextContent('succeeded')
    await userEvent.click(screen.getByRole('tab', { name: /Query history/ }))
    const hist = await screen.findByRole('table', { name: 'Query history' })
    await userEvent.click(within(hist).getByRole('button', { name: 'Reopen query 7' }))
    expect(screen.getByLabelText('SQL query')).toHaveValue('SELECT status, COUNT(*) AS n\nFROM transactions\nGROUP BY status')
  })

  it('a saved query that the policy no longer allows is marked blocked', async () => {
    const fa = fakeAnalyst({ saved: [{ id: 5, name: 'Old amounts', description: null, source: 'nishjay_business', sql_text: 'SELECT amount FROM transactions', created_at: '2026-10-30T09:00:00', updated_at: '2026-10-30T09:00:00', last_run_at: null, valid: false, invalid_reason: 'column_not_permitted' }] })
    renderApp('/analyst/records', 'analyst', { routes: fa.route })
    const saved = await screen.findByRole('table', { name: 'Saved queries' })
    expect(within(saved).getByText(/blocked · column_not_permitted/)).toBeInTheDocument()
    await userEvent.click(within(saved).getByRole('button', { name: 'Run Old amounts' }))
    expect(await screen.findByText(/not permitted for your role/)).toBeInTheDocument()
  })
})

describe('Masking & Access', () => {
  it('shows query, aggregate and export permissions from the policy', async () => {
    renderApp('/analyst/masking', 'analyst', { routes: fakeAnalyst().route })
    const table = await screen.findByRole('table', { name: 'Effective masking' })
    const row = within(table).getByText('counterparty').closest('tr')!
    expect(within(row).getAllByText('yes')).toHaveLength(1) // query only: no aggregate, no export
    expect(within(row).getAllByText('no')).toHaveLength(2)
    expect(within(table).getByText('channel').closest('tr')).toHaveTextContent('denied')
  })

  it('submits a temporary access request through the analyst API (no case field)', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/masking?tab=requests&new=1', 'analyst', { routes: fa.route })
    const form = await screen.findByRole('form', { name: 'Request temporary access' })
    expect(within(form).queryByLabelText('Related case id')).toBeNull()
    await userEvent.type(within(form).getByLabelText('Record id'), '12')
    await userEvent.click(within(form).getByRole('checkbox', { name: 'counterparty' }))
    await userEvent.type(within(form).getByLabelText('Reason for access'), 'Investigating merchant naming anomaly.')
    await userEvent.click(within(form).getByRole('button', { name: /Submit request/ }))
    const card = await screen.findByRole('article', { name: /Access request 100/ })
    expect(card).toHaveTextContent('pending')
    expect(card).toHaveTextContent('0 of 2')
    expect(fa.state.calls.find((c) => c.path === '/api/v1/analyst/access-requests' && c.method === 'POST')!.body).toMatchObject({ table: 'transactions', record_id: 12 })
  })
})

describe('AI Assistant and Notifications & Activity', () => {
  it('reports that no model is configured and shows the real gateway stages', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/assistant', 'analyst', { routes: fa.route })
    expect(await screen.findByRole('status', { name: 'Privacy Shield status' })).toHaveTextContent('not configured')
    expect(screen.getByRole('radio', { name: 'Explain SQL' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Explain result' }))
    await userEvent.type(screen.getByLabelText('Prompt'), 'Explain the results for Ravi Kumar')
    await userEvent.click(screen.getByRole('button', { name: /Run/ }))
    expect(await screen.findByText(/No AI model is configured — nothing was sent/)).toBeInTheDocument()
    expect(fa.state.calls.find((c) => c.path === '/api/v1/analyst/assistant')!.body).toMatchObject({ mode: 'explain_result' })
  })

  it('lists notifications that link to query results, and filters my activity on the server', async () => {
    const fa = fakeAnalyst()
    renderApp('/analyst/activity', 'analyst', { routes: fa.route })
    expect(await screen.findByText('1 unread')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'My Activity' }))
    const table = await screen.findByRole('table', { name: 'My activity' })
    expect(within(table).getByText('Export')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Action'), 'query_run')
    await userEvent.selectOptions(screen.getByLabelText('Outcome'), 'success')
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    await waitFor(() => expect(fa.state.calls.some((c) => c.path === '/api/v1/analyst/activity' && c.query.includes('action=query_run') && c.query.includes('outcome=success'))).toBe(true))
    await userEvent.click(screen.getByRole('tab', { name: 'Notifications' }))
    await userEvent.click(await screen.findByRole('button', { name: /Unread: Query #7: 1 small group/ }))
    await waitFor(() => expect(path()).toBe('/analyst/records'))
  })
})
