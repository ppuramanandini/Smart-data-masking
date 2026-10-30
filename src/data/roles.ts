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
  | 'support:work' // Task 05: Customer Support workspace
  | 'support_tasks:manage' | 'access_requests:approve' // Task 05: Admin assignments and dual-approval decisions
  | 'analyst:work' | 'analyst:query' | 'analyst:export' | 'analyst:save_queries' // Task 06: Data Analyst workspace
  | 'fraud:work' | 'fraud:execute' | 'fraud:batch_execute' | 'fraud:resolve' // Task 08: Fraud Investigator workspace
  | 'fraud_cases:manage' | 'knowledge:view' | 'knowledge:manage' // Task 08: fraud oversight (admin) and the Knowledge Base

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
    { to: '/approvals', label: 'Access Approvals', permission: 'access_requests:approve' },
    { to: '/assignments', label: 'Support Assignments', permission: 'support_tasks:manage' },
    { to: '/data', label: 'Data Viewer', permission: 'overview:view' }, // Task 07: records through the admin policy
    { to: '/fraud-cases', label: 'Fraud Oversight', permission: 'fraud_cases:manage' }, // Task 08
    { to: '/knowledge', label: 'Knowledge Base', permission: 'knowledge:manage' }, // Task 08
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

/** Task 06: the Data Analyst workspace — exactly these five sections, in this order. */
export const ANALYST_NAV: NavItem[] = [
  { to: '/analyst/overview', label: 'Overview', permission: 'analyst:work' },
  { to: '/analyst/records', label: 'Customer Records', permission: 'analyst:work' },
  { to: '/analyst/masking', label: 'Masking & Access', permission: 'analyst:work' },
  { to: '/analyst/assistant', label: 'AI Assistant', permission: 'analyst:work' },
  { to: '/analyst/activity', label: 'Notifications & Activity', permission: 'analyst:work' },
]

/** Task 08: the Fraud Investigator workspace — exactly these seven sections, in this order (no separate workflow page:
 *  individual and batch execution, live progress and resolution all live in Investigation Tickets). */
export const FRAUD_NAV: NavItem[] = [
  { to: '/fraud/overview', label: 'Overview', permission: 'fraud:work' },
  { to: '/fraud/records', label: 'Customer Records', permission: 'fraud:work' },
  { to: '/fraud/tickets', label: 'Investigation Tickets', permission: 'fraud:work' },
  { to: '/fraud/knowledge', label: 'Knowledge Base', permission: 'knowledge:view' },
  { to: '/fraud/masking', label: 'Masking & Access', permission: 'fraud:work' },
  { to: '/fraud/assistant', label: 'AI Assistant', permission: 'fraud:work' },
  { to: '/fraud/activity', label: 'Notifications & Activity', permission: 'fraud:work' },
]

/** Task 05: the Customer Support workspace — exactly these six sections, in this order. */
export const SUPPORT_NAV: NavItem[] = [
  { to: '/support/overview', label: 'Overview', permission: 'support:work' },
  { to: '/support/customers', label: 'Assigned Customers', permission: 'support:work' },
  { to: '/support/records', label: 'Customer Records', permission: 'support:work' },
  { to: '/support/masking', label: 'Masking & Access', permission: 'support:work' },
  { to: '/support/assistant', label: 'AI Assistant', permission: 'support:work' },
  { to: '/support/activity', label: 'Notifications & Activity', permission: 'support:work' },
]

export const ROLES: RoleDef[] = [
  {
    id: 'support',
    label: 'Customer Support Agent',
    blurb: 'CRM, tickets, masked profiles, free-text PII masking.',
    email: 'support@nishjay.demo',
    home: '/support/overview',
    nav: SUPPORT_NAV,
    modules: ['Assigned customers & notes', 'Masked customer records', 'Blind checks', 'Dual-approval temporary access', 'Privacy-preserving AI assistant'],
  },
  {
    id: 'analyst',
    label: 'Data Analyst',
    blurb: 'Natural-language queries on masked data, inference firewall.',
    email: 'analyst@nishjay.demo',
    home: '/analyst/overview',
    nav: ANALYST_NAV,
    modules: ['Natural language and SQL queries', 'Masked results, charts and exports', 'Small-group protection', 'Saved queries', 'Privacy-preserving AI assistant'],
  },
  {
    id: 'fraud',
    label: 'Fraud Investigator',
    blurb: 'Cases, suspicious transactions, timelines, linked customers.',
    email: 'fraud@nishjay.demo',
    home: '/fraud/overview',
    nav: FRAUD_NAV,
    modules: ['Investigation tickets', 'Individual and batch agent execution', 'Knowledge Base (RAG)', 'Dual-approval evidence access', 'Privacy-preserving AI assistant'],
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
