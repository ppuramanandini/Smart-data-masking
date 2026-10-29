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

// Task 04 (Stage B Prompt 2): the Admin Overview's mock SCHEMA, ACTIVITY and ACTIVE_POLICIES were removed;
// it now reads /api/v1/admin. INCIDENTS and PENDING_APPROVALS below remain only as decorative samples on
// the login hero (shown before sign-in; the page says "Synthetic data only · Demo environment"). No Admin page uses them.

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
