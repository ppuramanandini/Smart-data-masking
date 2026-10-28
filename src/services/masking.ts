// Central masking-policy service. Every page and widget must go through this module.
// Source records are never mutated: masking returns new display strings.
// NOTE: hashing/tokenisation here is a deterministic DEMO transform, not cryptography.

import type { RoleId } from '../data/roles'

export type Field = 'name' | 'phone' | 'email' | 'account' | 'card' | 'balance'
export type Level = 'raw' | 'partial' | 'redacted' | 'hash' | 'token'

export interface FieldMeta {
  key: Field
  label: string
  sensitivity: 'High' | 'Medium' | 'Low'
}

export const FIELDS: FieldMeta[] = [
  { key: 'name', label: 'Full name', sensitivity: 'Medium' },
  { key: 'phone', label: 'Phone', sensitivity: 'Medium' },
  { key: 'email', label: 'Email', sensitivity: 'Medium' },
  { key: 'account', label: 'Account no.', sensitivity: 'High' },
  { key: 'card', label: 'Card no.', sensitivity: 'High' },
  { key: 'balance', label: 'Balance', sensitivity: 'Low' },
]

/** Role × field policy. No role receives raw PII by default; raw access needs two-key approval. */
export const POLICY: Record<RoleId, Record<Field, Level>> = {
  admin: { name: 'partial', phone: 'redacted', email: 'partial', account: 'partial', card: 'redacted', balance: 'partial' },
  support: { name: 'partial', phone: 'partial', email: 'partial', account: 'partial', card: 'redacted', balance: 'redacted' },
  analyst: { name: 'token', phone: 'redacted', email: 'redacted', account: 'hash', card: 'redacted', balance: 'raw' },
  fraud: { name: 'partial', phone: 'partial', email: 'partial', account: 'partial', card: 'partial', balance: 'raw' },
  loan: { name: 'partial', phone: 'redacted', email: 'redacted', account: 'partial', card: 'redacted', balance: 'raw' },
  compliance: { name: 'partial', phone: 'partial', email: 'partial', account: 'partial', card: 'redacted', balance: 'partial' },
  dba: { name: 'redacted', phone: 'redacted', email: 'redacted', account: 'hash', card: 'redacted', balance: 'redacted' },
}

export interface Customer {
  id: string
  name: string
  phone: string
  email: string
  account: string
  card: string
  balance: number
  segment: 'Retail' | 'Premium' | 'SME'
  risk: 'Low' | 'Medium' | 'High'
}

const fnv = (s: string): string => {
  let h = 0x811c9dc5
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return (h >>> 0).toString(16).padStart(8, '0')
}

const inr = (n: number) => '₹' + n.toLocaleString('en-IN')

export function maskValue(field: Field, value: string | number, level: Level): string {
  const v = String(value)
  switch (level) {
    case 'raw':
      return field === 'balance' ? inr(Number(value)) : v
    case 'redacted':
      return '••••••'
    case 'hash':
      return 'h_' + fnv(v)
    case 'token':
      return 'TOK_' + fnv(v).toUpperCase().slice(0, 6)
    case 'partial':
      switch (field) {
        case 'name':
          return v
            .split(' ')
            .map((w) => w[0] + '•••')
            .join(' ')
        case 'phone':
          return v.slice(0, 3) + ' ••••• ••' + v.slice(-3)
        case 'email': {
          const [u, d] = v.split('@')
          return u[0] + '•••@' + d
        }
        case 'account':
          return '••••••' + v.slice(-4)
        case 'card':
          return '•••• •••• •••• ' + v.slice(-4)
        case 'balance':
          return '≈ ' + inr(Math.round(Number(value) / 10000) * 10000)
      }
  }
  return '••••••'
}

export function maskCustomer(c: Customer, role: RoleId): Record<Field, string> & { id: string } {
  const p = POLICY[role]
  const out = { id: c.id } as Record<Field, string> & { id: string }
  FIELDS.forEach((f) => {
    out[f.key] = maskValue(f.key, c[f.key], p[f.key])
  })
  return out
}

export const LEVEL_LABEL: Record<Level, string> = {
  raw: 'Visible',
  partial: 'Partial mask',
  redacted: 'Full redaction',
  hash: 'Hashed',
  token: 'Tokenised',
}
