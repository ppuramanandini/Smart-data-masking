// Starter synthetic dataset. All people, numbers and events are FICTIONAL.
// Later: replace with the full 100–200 customer generator behind the same exports (or a FastAPI client).

import type { Customer } from '../services/masking'

export const CUSTOMERS: Customer[] = [
  { id: 'CUS-1001', name: 'Ravi Kumar', phone: '+91 98765 43210', email: 'ravi.kumar@example.test', account: '1234567890', card: '4111222233334444', balance: 184250, segment: 'Premium', risk: 'Low' },
  { id: 'CUS-1002', name: 'Meera Iyer', phone: '+91 90000 11122', email: 'meera.iyer@example.test', account: '2234567891', card: '5500123412341234', balance: 62300, segment: 'Retail', risk: 'Medium' },
  { id: 'CUS-1003', name: 'Arjun Reddy', phone: '+91 91234 56780', email: 'arjun.reddy@example.test', account: '3234567892', card: '4000123498761234', balance: 51200, segment: 'Retail', risk: 'High' },
  { id: 'CUS-1004', name: 'Kavya Nair', phone: '+91 99887 76655', email: 'kavya.nair@example.test', account: '4234567893', card: '4111987612345678', balance: 940100, segment: 'Premium', risk: 'Low' },
  { id: 'CUS-1005', name: 'Sanjay Patel', phone: '+91 98123 45678', email: 'sanjay.patel@example.test', account: '5234567894', card: '5500987654321098', balance: 27800, segment: 'SME', risk: 'Medium' },
  { id: 'CUS-1006', name: 'Divya Menon', phone: '+91 97000 88999', email: 'divya.menon@example.test', account: '6234567895', card: '4000555566667777', balance: 73900, segment: 'Retail', risk: 'Low' },
  { id: 'CUS-1007', name: 'Imran Sheikh', phone: '+91 96543 21098', email: 'imran.sheikh@example.test', account: '7234567896', card: '4111000011112222', balance: 305600, segment: 'SME', risk: 'High' },
  // Intentional duplicate-looking test record — never silently de-duplicated.
  { id: 'CUS-1007-T', name: 'Imran Sheikh', phone: '+91 96543 21098', email: 'imran.sheikh@example.test', account: '7234567896', card: '4111000011112222', balance: 305600, segment: 'SME', risk: 'High' },
]

export const SCHEMA = [
  { table: 'customers', columns: 14, pii: 7, protected: 7 },
  { table: 'transactions', columns: 11, pii: 4, protected: 4 },
  { table: 'support_tickets', columns: 9, pii: 3, protected: 3 },
  { table: 'loans', columns: 13, pii: 5, protected: 4 },
  { table: 'kyc_documents', columns: 10, pii: 6, protected: 5 },
  { table: 'crm_notes', columns: 6, pii: 2, protected: 2 },
]

export const ACTIVITY = [
  { day: '14 Oct', queries: 212, blocked: 3 },
  { day: '15 Oct', queries: 238, blocked: 4 },
  { day: '16 Oct', queries: 224, blocked: 2 },
  { day: '17 Oct', queries: 261, blocked: 5 },
  { day: '18 Oct', queries: 198, blocked: 2 },
  { day: '19 Oct', queries: 121, blocked: 1 },
  { day: '20 Oct', queries: 104, blocked: 1 },
  { day: '21 Oct', queries: 247, blocked: 4 },
  { day: '22 Oct', queries: 272, blocked: 6 },
  { day: '23 Oct', queries: 255, blocked: 5 },
  { day: '24 Oct', queries: 283, blocked: 9 },
  { day: '25 Oct', queries: 244, blocked: 4 },
  { day: '26 Oct', queries: 132, blocked: 2 },
  { day: '27 Oct', queries: 176, blocked: 5 },
]

export type Severity = 'Critical' | 'High' | 'Medium' | 'Low'

export interface Incident {
  id: string
  title: string
  severity: Severity
  source: string
  when: string
  status: 'Open' | 'Investigating' | 'Contained'
}

export const INCIDENTS: Incident[] = [
  { id: 'SEC-0412', title: 'Repeated narrow queries on customers (inference pattern)', severity: 'High', source: 'Inference firewall', when: '09:42', status: 'Investigating' },
  { id: 'SEC-0411', title: 'Large export requested outside business hours', severity: 'Medium', source: 'Export monitor', when: '08:15', status: 'Open' },
  { id: 'SEC-0409', title: 'Unmasked card number detected in CRM note', severity: 'Critical', source: 'PII scanner', when: 'Yesterday', status: 'Contained' },
  { id: 'SEC-0407', title: 'Prompt containing account number blocked at LLM proxy', severity: 'Medium', source: 'LLM proxy', when: 'Yesterday', status: 'Contained' },
  { id: 'SEC-0403', title: 'Emergency unmask request awaiting second approver', severity: 'High', source: 'Approval inbox', when: '25 Oct', status: 'Open' },
]

export const PENDING_APPROVALS = [
  { id: 'EMR-0031', requester: 'Support Agent · S. Rao', scope: 'CUS-1003 · phone, email', reason: 'Customer identity dispute (ticket TKT-2207)', approvals: 1 },
  { id: 'EMR-0032', requester: 'Fraud Investigator · P. Das', scope: 'CUS-1007 · account no.', reason: 'Chargeback evidence for case INV-0148', approvals: 0 },
]

export const ACTIVE_POLICIES = 14
