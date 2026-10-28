import { describe, expect, it } from 'vitest'
import { FIELDS, LEVEL_LABEL, POLICY, maskCustomer, maskValue, type Level } from './masking'
import { CUSTOMERS } from '../data/mock'
import { ALL_ROLES } from '../data/roles'

const ravi = CUSTOMERS[0] // CUS-1001 · Ravi Kumar

describe('maskValue — each masking level', () => {
  it('partial masks every field type in its documented shape', () => {
    expect(maskValue('name', ravi.name, 'partial')).toBe('R••• K•••')
    expect(maskValue('phone', ravi.phone, 'partial')).toBe('+91 ••••• ••210')
    expect(maskValue('email', ravi.email, 'partial')).toBe('r•••@example.test')
    expect(maskValue('account', ravi.account, 'partial')).toBe('••••••7890')
    expect(maskValue('card', ravi.card, 'partial')).toBe('•••• •••• •••• 4444')
    expect(maskValue('balance', ravi.balance, 'partial')).toBe('≈ ₹1,80,000')
  })

  it('redacted hides the value completely', () => {
    for (const f of FIELDS) expect(maskValue(f.key, ravi[f.key], 'redacted')).toBe('••••••')
  })

  it('raw returns the value, formatting balance as INR', () => {
    expect(maskValue('name', ravi.name, 'raw')).toBe('Ravi Kumar')
    expect(maskValue('balance', ravi.balance, 'raw')).toBe('₹1,84,250')
  })

  it('hash and token are deterministic and never contain the source value', () => {
    const h = maskValue('account', ravi.account, 'hash')
    const t = maskValue('name', ravi.name, 'token')
    expect(h).toMatch(/^h_[0-9a-f]{8}$/)
    expect(t).toMatch(/^TOK_[0-9A-F]{6}$/)
    expect(maskValue('account', ravi.account, 'hash')).toBe(h)
    expect(maskValue('name', ravi.name, 'token')).toBe(t)
    expect(h).not.toContain(ravi.account)
    expect(maskValue('account', CUSTOMERS[1].account, 'hash')).not.toBe(h)
  })

  it('every level has a display label', () => {
    const levels: Level[] = ['raw', 'partial', 'redacted', 'hash', 'token']
    for (const l of levels) expect(LEVEL_LABEL[l]).toBeTruthy()
  })
})

describe('maskCustomer — central role × field policy', () => {
  it('applies exactly the POLICY level for every role and field', () => {
    for (const role of ALL_ROLES) {
      const out = maskCustomer(ravi, role.id)
      expect(out.id).toBe(ravi.id)
      for (const f of FIELDS) {
        expect(out[f.key]).toBe(maskValue(f.key, ravi[f.key], POLICY[role.id][f.key]))
      }
    }
  })

  it('never mutates the source record', () => {
    const before = structuredClone(CUSTOMERS)
    for (const role of ALL_ROLES) CUSTOMERS.forEach((c) => maskCustomer(c, role.id))
    expect(CUSTOMERS).toEqual(before)
  })

  it('no role sees a High-sensitivity field raw (current policy invariant)', () => {
    const high = FIELDS.filter((f) => f.sensitivity === 'High')
    for (const role of ALL_ROLES) for (const f of high) expect(POLICY[role.id][f.key]).not.toBe('raw')
  })

  it('admin does not receive raw PII', () => {
    for (const f of FIELDS) expect(POLICY.admin[f.key]).not.toBe('raw')
  })

  it('has a policy row for every defined role', () => {
    expect(Object.keys(POLICY).sort()).toEqual(ALL_ROLES.map((r) => r.id).sort())
  })
})

// Known defects recorded in PROJECT_STATUS.md. `it.fails` asserts the CORRECT behaviour and is
// expected to fail today; when the defect is fixed Vitest will flag these so the marker is removed.
describe('known masking defects (expected to fail until fixed)', () => {
  it.fails('partial name masking handles repeated spaces', () => {
    expect(maskValue('name', 'Ravi  Kumar', 'partial')).not.toContain('undefined')
  })
  it.fails('partial email masking handles a value without "@"', () => {
    expect(maskValue('email', 'not-an-email', 'partial')).not.toContain('undefined')
  })
})
