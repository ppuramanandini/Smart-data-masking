import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Overview from './Overview'
import { ACTIVITY, INCIDENTS, PENDING_APPROVALS, SCHEMA } from '../../data/mock'

const metric = (label: string) => screen.getByText(label).parentElement!.querySelector('.metric-value')!.textContent

describe('Admin Overview (values derived from the mock dataset)', () => {
  it('metric tiles match the shared synthetic data', () => {
    render(<MemoryRouter><Overview /></MemoryRouter>)
    const protectedFields = SCHEMA.reduce((a, t) => a + t.protected, 0)
    const pii = SCHEMA.reduce((a, t) => a + t.pii, 0)
    expect(metric('Protected fields')).toBe(String(protectedFields))
    expect(metric('Detected PII')).toBe(String(pii))
    expect(metric('Queries evaluated')).toBe(ACTIVITY.reduce((a, d) => a + d.queries, 0).toLocaleString('en-IN'))
    expect(metric('Blocked queries')).toBe(String(ACTIVITY.reduce((a, d) => a + d.blocked, 0)))
    expect(metric('Open alerts')).toBe(String(INCIDENTS.filter((i) => i.status !== 'Contained').length))
    expect(metric('Pending approvals')).toBe(String(PENDING_APPROVALS.length))
  })

  it('lists every incident and pending emergency approval', () => {
    render(<MemoryRouter><Overview /></MemoryRouter>)
    for (const i of INCIDENTS) expect(screen.getByText(i.id)).toBeInTheDocument()
    for (const a of PENDING_APPROVALS) expect(screen.getByText(a.id)).toBeInTheDocument()
  })
})
