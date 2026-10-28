import { describe, expect, it } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import AgentCenter from './AgentCenter'
import { SCENARIOS } from '../../data/agent'

// With reduced motion (see test/setup.ts) the simulated agent advances one step every 300 ms.
const STEP_MS = 300
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))
const progress = () => screen.getByText(/ of \d+ steps$/).textContent
const statusCard = () => screen.getByText('Agent status').closest('section')!

describe('Agent Activity Center controls (simulated orchestrator)', () => {
  it('starts idle at step 0 with Reset disabled and the simulation label shown', () => {
    render(<AgentCenter />)
    expect(progress()).toBe(`0 of ${SCENARIOS[0].steps.length} steps`)
    expect(within(statusCard()).getByText('Idle')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Reset/ })).toBeDisabled()
    expect(screen.getByText('Simulation — no real tools or models')).toBeInTheDocument()
    expect(screen.getByText('No tool calls yet. Choose a scenario and press Run.')).toBeInTheDocument()
  })

  it('Run advances steps; Pause freezes progress; Resume continues; Reset returns to 0', async () => {
    const u = userEvent.setup()
    render(<AgentCenter />)
    await u.click(screen.getByRole('button', { name: /^Run$/ }))
    expect(within(statusCard()).getByText('Working')).toBeInTheDocument()

    await screen.findByText(/^[2-9] of 10 steps$/, {}, { timeout: STEP_MS * 6 })
    await u.click(screen.getByRole('button', { name: /Pause/ }))
    const frozen = progress()
    expect(within(statusCard()).getByText('Paused')).toBeInTheDocument()
    await wait(STEP_MS * 3)
    expect(progress()).toBe(frozen)

    await u.click(screen.getByRole('button', { name: /Resume/ }))
    await screen.findByText((t) => /^\d+ of 10 steps$/.test(t) && t !== frozen, {}, { timeout: STEP_MS * 4 })

    await u.click(screen.getByRole('button', { name: /Reset/ }))
    expect(progress()).toBe('0 of 10 steps')
    expect(within(statusCard()).getByText('Idle')).toBeInTheDocument()
  })

  it('each completed step adds one row to the tool-call history', async () => {
    const u = userEvent.setup()
    render(<AgentCenter />)
    await u.click(screen.getByRole('button', { name: /^Run$/ }))
    await screen.findByText('2 calls this run', {}, { timeout: STEP_MS * 6 })
    await u.click(screen.getByRole('button', { name: /Pause/ }))
    const n = Number(progress()!.split(' ')[0])
    expect(screen.getByText(`${n} call${n === 1 ? '' : 's'} this run`)).toBeInTheDocument()
  })

  it('switching scenario resets progress', async () => {
    const u = userEvent.setup()
    render(<AgentCenter />)
    await u.click(screen.getByRole('button', { name: /^Run$/ }))
    await screen.findByText(/^[1-9] of 10 steps$/, {}, { timeout: STEP_MS * 4 })
    await u.click(screen.getByRole('tab', { name: 'New PII detected' }))
    const pii = SCENARIOS.find((s) => s.id === 'pii')!
    expect(progress()).toBe(`0 of ${pii.steps.length} steps`)
  })

  it('emergency scenario completes without granting access (two human approvals still required)', async () => {
    const u = userEvent.setup()
    render(<AgentCenter />)
    await u.click(screen.getByRole('tab', { name: 'Emergency access' }))
    await u.click(screen.getByRole('button', { name: /^Run$/ }))
    expect(await screen.findByText(/Request routed to human approvers\. No access granted\./, {}, { timeout: STEP_MS * 10 })).toBeInTheDocument()
    expect(screen.getByText('0 of 2 human approvals')).toBeInTheDocument()
    expect(within(statusCard()).getByText('Complete')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Run again/ })).toBeInTheDocument()
  })
})
