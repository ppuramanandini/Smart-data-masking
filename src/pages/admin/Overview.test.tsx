import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderApp } from '../../test/renderApp'
import { access, fakeAdmin, makeDataset } from '../../test/fakeAdmin'

// The Overview renders ONLY what the Admin API returns (no bundled mock values). Isolated test: the API is
// the in-memory fake; persistence and the real numbers are tested against MySQL in backend/tests/mysql.

const metric = (label: string) => screen.getByText(label, { selector: '.metric-label' }).parentElement!.querySelector('.metric-value')!.textContent

describe('Admin Overview (backend data)', () => {
  it('shows a loading state, then metrics computed by the API', async () => {
    const fa = fakeAdmin({
      datasets: [makeDataset(1, { status: 'imported', imported_rows: 40 }), makeDataset(2, { status: 'rejected' }), makeDataset(3, {})],
      events: [access(2, 'denied', 'loans'), access(1, 'success')],
    })
    renderApp('/overview', 'admin', { routes: fa.route })
    expect(await screen.findByText(/Loading the overview/)).toBeInTheDocument()
    await screen.findByText('Datasets', { selector: '.metric-label' })
    await waitFor(() => expect(metric('Datasets')).toBe('3')) // the tile settles its value in an effect
    expect(metric('Imported')).toBe('1')
    expect(metric('Awaiting import')).toBe('1')
    expect(metric('Rejected / failed')).toBe('1')
    expect(metric('Access requests')).toBe('2')
    expect(metric('Denied requests')).toBe('1')
    expect(screen.getByText(/1 allowed · 0 failed/)).toBeInTheDocument()
    expect(screen.getByText(/not trained NER/)).toBeInTheDocument()
    expect(fa.state.requests.map((r) => r.path)).toEqual(expect.arrayContaining(['/overview', '/activity', '/policies']))
  })

  it('lists unavailable metrics instead of inventing incidents or approvals', async () => {
    renderApp('/overview', 'admin', { routes: fakeAdmin().route })
    expect(await screen.findByText('Not available yet')).toBeInTheDocument()
    expect(screen.getByText('security incidents')).toBeInTheDocument()
    expect(screen.queryByText('SEC-0412')).toBeNull() // the prototype's mock incident is gone
    expect(screen.queryByText('EMR-0031')).toBeNull()
    expect(await screen.findByText(/No active read rules: every role is denied every field/)).toBeInTheDocument()
  })

  it('shows the database health and recent audit events returned by the backend', async () => {
    renderApp('/overview', 'admin', { routes: fakeAdmin({ events: [access(7, 'denied')] }).route })
    const card = (await screen.findByText('System health')).closest('section')!
    expect(within(card).getByText(/revision 0005/)).toBeInTheDocument()
    const recent = screen.getByText('Recent audit events').closest('section')!
    expect(within(recent).getByText('data_access')).toBeInTheDocument()
  })

  it('shows a safe error with retry when the service is unavailable, then recovers', async () => {
    const fa = fakeAdmin()
    fa.state.failNext = { status: 503, code: 'service_unavailable', detail: 'The service is not available right now.', path: '/overview' }
    renderApp('/overview', 'admin', { routes: fa.route })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The service is not available right now.')
    expect(alert).toHaveTextContent('Nothing was changed')
    await userEvent.click(within(alert).getByRole('button', { name: /Try again/ }))
    await waitFor(() => expect(screen.getByText('Datasets', { selector: '.metric-label' })).toBeInTheDocument())
  })

  it('refresh asks the server again', async () => {
    const fa = fakeAdmin()
    renderApp('/overview', 'admin', { routes: fa.route })
    await screen.findByText('Datasets', { selector: '.metric-label' })
    const before = fa.state.requests.filter((r) => r.path === '/overview').length
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(fa.state.requests.filter((r) => r.path === '/overview').length).toBe(before + 1))
  })
})
