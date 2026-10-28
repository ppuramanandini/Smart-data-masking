// Role catalogue + DEMO credentials.
// DEMO ONLY: these are public test values for evaluators. Real auth (SSO/MFA) comes with the FastAPI backend.

export type RoleId = 'admin' | 'support' | 'analyst' | 'fraud' | 'loan' | 'compliance' | 'dba'

export interface NavItem {
  to: string
  label: string
}

export interface RoleDef {
  id: RoleId
  label: string
  blurb: string
  email: string
  password: string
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
  password: 'Admin@2026',
  home: '/overview',
  nav: [
    { to: '/overview', label: 'Overview' },
    { to: '/agents', label: 'Agent Activity Center' },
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

const ws: NavItem[] = [{ to: '/workspace', label: 'Workspace' }]

export const ROLES: RoleDef[] = [
  {
    id: 'support',
    label: 'Customer Support Agent',
    blurb: 'CRM, tickets, masked profiles, free-text PII masking.',
    email: 'support@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['Customer CRM & search', 'Ticket queue', 'NER note masking demo', 'Emergency-unmask request'],
  },
  {
    id: 'analyst',
    label: 'Data Analyst',
    blurb: 'Natural-language queries on masked data, inference firewall.',
    email: 'analyst@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['NL query → allowlisted SQL', 'Masked results & CSV export', 'Inference firewall', 'TRUE/FALSE condition checker (simulated)'],
  },
  {
    id: 'fraud',
    label: 'Fraud Investigator',
    blurb: 'Cases, suspicious transactions, timelines, linked customers.',
    email: 'fraud@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['Assigned investigations', 'Transaction charts', 'Case timeline & evidence', 'AI-assisted case summary'],
  },
  {
    id: 'loan',
    label: 'Loan / Credit Officer',
    blurb: 'Applications, repayment history, masked identifiers.',
    email: 'loan@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['Application queue', 'Income & repayment records', 'Credit indicators', 'Decision history'],
  },
  {
    id: 'compliance',
    label: 'Compliance Officer',
    blurb: 'KYC queues, policy violations, audit trails, reports.',
    email: 'compliance@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['KYC verification queue', 'Compliance cases', 'Policy violations', 'Report generation'],
  },
  {
    id: 'dba',
    label: 'Database Administrator',
    blurb: 'PostgreSQL / MySQL health, schema metadata, diagnostics.',
    email: 'dba@nishjay.demo',
    password: 'Demo@2026',
    home: '/workspace',
    nav: ws,
    modules: ['Connection cards (simulated tests)', 'Schema & table metadata', 'Scan status', 'Performance indicators'],
  },
]

export const ALL_ROLES: RoleDef[] = [ADMIN, ...ROLES]
export const roleById = (id: RoleId): RoleDef => ALL_ROLES.find((r) => r.id === id) as RoleDef
