// Role catalogue for the UI: labels, home page, navigation and the planned modules per role.
//
// SECURITY: nothing in this file grants access. The signed-in user's identity, role and permissions
// come from the backend session (GET /api/v1/auth/session); route guards here are UX only and the
// server enforces every permission. There are no passwords in the frontend.
//
// Approved roles (Task 01C): admin, support, analyst, fraud, loan.

export type RoleId = 'admin' | 'support' | 'analyst' | 'fraud' | 'loan'

/** Permission strings issued by the backend (app/auth/permissions.py). */
export type Permission =
  | 'session:read' | 'overview:view' | 'agents:view' | 'workspace:view' | 'audit:read' | 'sessions:revoke'
  | 'datasets:manage' | 'policies:manage' | 'users:manage' // Task 04: Admin data management

export interface NavItem {
  to: string
  label: string
  /** Server permission the page needs; used only to hide/redirect in the UI. */
  permission: Permission
}

export interface RoleDef {
  id: RoleId
  label: string
  blurb: string
  /** Example sign-in address shown as a placeholder (seeded accounts have no password until an admin sets one). */
  email: string
  home: string
  nav: NavItem[]
  /** Modules planned for this role's dashboard (drives the Workspace roadmap card). */
  modules: string[]
}

export const ADMIN: RoleDef = {
  id: 'admin',
  label: 'Administrator',
  blurb: 'Privacy controls, policies, scanner, audit and approvals.',
  email: 'admin@nishjay.demo',
  home: '/overview',
  nav: [
    { to: '/overview', label: 'Overview', permission: 'overview:view' },
    { to: '/datasets', label: 'Datasets', permission: 'datasets:manage' },
    { to: '/pii', label: 'PII Discovery', permission: 'datasets:manage' },
    { to: '/policies', label: 'Policy Studio', permission: 'policies:manage' },
    { to: '/users', label: 'Users & Roles', permission: 'users:manage' },
    { to: '/access', label: 'Access Requests', permission: 'audit:read' },
    { to: '/audit', label: 'Audit History', permission: 'audit:read' },
    { to: '/agents', label: 'Agent Activity Center', permission: 'agents:view' },
  ],
  modules: [
    'Masking policy editor',
    'PII scanner & false-positive review',
    'Audit log',
    'User & role management',
    'Emergency approval inbox',
    'Schema explorer',
  ],
}

const ws: NavItem[] = [{ to: '/workspace', label: 'Workspace', permission: 'workspace:view' }]

export const ROLES: RoleDef[] = [
  {
    id: 'support',
    label: 'Customer Support Agent',
    blurb: 'CRM, tickets, masked profiles, free-text PII masking.',
    email: 'support@nishjay.demo',
    home: '/workspace',
    nav: ws,
    modules: ['Customer CRM & search', 'Ticket queue', 'NER note masking demo', 'Emergency-unmask request'],
  },
  {
    id: 'analyst',
    label: 'Data Analyst',
    blurb: 'Natural-language queries on masked data, inference firewall.',
    email: 'analyst@nishjay.demo',
    home: '/workspace',
    nav: ws,
    modules: ['NL query → allowlisted SQL', 'Masked results & CSV export', 'Inference firewall', 'TRUE/FALSE condition checker (simulated)'],
  },
  {
    id: 'fraud',
    label: 'Fraud Investigator',
    blurb: 'Cases, suspicious transactions, timelines, linked customers.',
    email: 'fraud@nishjay.demo',
    home: '/workspace',
    nav: ws,
    modules: ['Assigned investigations', 'Transaction charts', 'Case timeline & evidence', 'AI-assisted case summary'],
  },
  {
    id: 'loan',
    label: 'Loan / Credit Officer',
    blurb: 'Applications, repayment history, masked identifiers.',
    email: 'loan@nishjay.demo',
    home: '/workspace',
    nav: ws,
    modules: ['Application queue', 'Income & repayment records', 'Credit indicators', 'Decision history'],
  },
]

export const ALL_ROLES: RoleDef[] = [ADMIN, ...ROLES]

/** Returns undefined for unknown/retired role ids (callers must fail closed). */
export const roleById = (id: string): RoleDef | undefined => ALL_ROLES.find((r) => r.id === id)
