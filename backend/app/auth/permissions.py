"""Server-side permission model for the five approved roles.

Permissions are defined in code (reviewable, version-controlled) and resolved from the role stored in
the database for the session's user. A role or permission sent by the client is never consulted.

Only permissions for things that exist today are defined.

Business-data permissions (Task 03) are RESOURCE-level gates for the read endpoints under
``/api/v1/{customers,transactions,...}``. They decide whether a role may query a dataset at all; they
grant no field. Which fields are returned, and how masked, is decided per field by the privacy engine
from ``privacy_policy_rules`` (default deny), and some resources are further restricted per record in
``app.services.protected_data``. No export permission exists yet: read never implies export.
"""

from __future__ import annotations

import enum

from app.models.enums import RoleCode


class Permission(enum.StrEnum):
    SESSION_READ = "session:read"  # read own session / identity
    OVERVIEW_VIEW = "overview:view"  # Admin Overview page; GET /api/v1/admin/{overview,activity,health} (Task 04)
    AGENTS_VIEW = "agents:view"  # Agent Activity Center page (frontend; simulated)
    WORKSPACE_VIEW = "workspace:view"  # role workspace page (frontend)
    AUDIT_READ = "audit:read"  # GET /api/v1/admin/audit-events
    SESSIONS_REVOKE = "sessions:revoke"  # POST /api/v1/admin/users/{id}/revoke-sessions
    # Task 03: dataset-level read gates (fields still need explicit privacy policy rules)
    CUSTOMERS_READ = "customers:read"  # GET /api/v1/customers[/{id}]
    TRANSACTIONS_READ = "transactions:read"  # GET /api/v1/transactions[/{id}]
    SUPPORT_TICKETS_READ = "support_tickets:read"  # GET /api/v1/support-tickets[/{id}] (own + unassigned)
    LOANS_READ = "loans:read"  # GET /api/v1/loans[/{id}] (loan officers: own + unassigned)
    KYC_DOCUMENTS_READ = "kyc_documents:read"  # GET /api/v1/kyc-documents[/{id}]
    CRM_NOTES_READ = "crm_notes:read"  # GET /api/v1/crm-notes[/{id}]
    ACCOUNTS_READ = "accounts:read"  # Task 07: GET /api/v1/accounts[/{id}]
    FRAUD_ALERTS_READ = "fraud_alerts:read"  # Task 07: GET /api/v1/fraud-alerts[/{id}]
    # Task 04: Admin data management (administrator only)
    DATASETS_MANAGE = "datasets:manage"  # /api/v1/admin/datasets: CSV upload, PII scan, import, discard
    POLICIES_MANAGE = "policies:manage"  # /api/v1/admin/policies: list, create, update, (de)activate rules
    USERS_MANAGE = "users:manage"  # /api/v1/admin/users: list, create, change role / status
    # Task 05: Customer Support workspace and temporary access
    SUPPORT_WORK = "support:work"  # /api/v1/support: own assignments, notes, records, blind checks, access requests, AI
    SUPPORT_TASKS_MANAGE = "support_tasks:manage"  # /api/v1/admin/support-tasks: assign work to support agents
    ACCESS_APPROVE = "access_requests:approve"  # /api/v1/admin/access-approvals: decide temporary access (two approvers)
    # Task 06: Data Analyst workspace (analyst only)
    ANALYST_WORK = "analyst:work"  # /api/v1/analyst: overview, schema, masking, records, access requests, AI, activity
    ANALYST_QUERY = "analyst:query"  # validate / run read-only SQL and natural-language queries, visualise results
    ANALYST_EXPORT = "analyst:export"  # CSV / Excel export (each field also needs an EXPORT policy rule)
    ANALYST_SAVE_QUERIES = "analyst:save_queries"  # own saved queries (create, edit, delete, rerun)
    # Task 08: Fraud Investigator workspace (fraud role) and its administration
    FRAUD_WORK = "fraud:work"  # /api/v1/fraud: overview, cases (own + unassigned queue), records, masking, access requests, AI, activity
    FRAUD_EXECUTE = "fraud:execute"  # request / cancel / retry an investigation execution on an OWN, eligible case
    FRAUD_BATCH_EXECUTE = "fraud:batch_execute"  # validate and run a sequential batch of own, eligible cases
    FRAUD_RESOLVE = "fraud:resolve"  # record the final decision on an own case in human review or escalation
    FRAUD_CASES_MANAGE = "fraud_cases:manage"  # /api/v1/admin/fraud-cases: create cases from alerts, assign, set priority
    KNOWLEDGE_VIEW = "knowledge:view"  # list knowledge documents and retrieve passages the role is allowed to see
    KNOWLEDGE_MANAGE = "knowledge:manage"  # upload, reprocess and archive knowledge documents


_NON_ADMIN = frozenset({Permission.SESSION_READ, Permission.WORKSPACE_VIEW})

# Dataset access per role: the minimum each role's job needs (see PROJECT_STATUS.md, Task 03).
# The administrator is a security administrator, not a super-user: customer and KYC data only.
ROLE_PERMISSIONS: dict[RoleCode, frozenset[Permission]] = {
    RoleCode.ADMIN: frozenset(
        {
            Permission.SESSION_READ,
            Permission.OVERVIEW_VIEW,
            Permission.AGENTS_VIEW,
            Permission.AUDIT_READ,
            Permission.SESSIONS_REVOKE,
            Permission.CUSTOMERS_READ,
            Permission.KYC_DOCUMENTS_READ,
            # Task 07: dataset gates for operational oversight. They grant no field: every field still needs an
            # explicit admin policy rule, so the administrator sees exactly what the administrator policy allows.
            Permission.TRANSACTIONS_READ,
            Permission.SUPPORT_TICKETS_READ,
            Permission.LOANS_READ,
            Permission.CRM_NOTES_READ,
            Permission.ACCOUNTS_READ,
            Permission.FRAUD_ALERTS_READ,
            Permission.DATASETS_MANAGE,
            Permission.POLICIES_MANAGE,
            Permission.USERS_MANAGE,
            Permission.SUPPORT_TASKS_MANAGE,
            Permission.ACCESS_APPROVE,
            # Task 08: oversight of fraud investigations (assignment, priority) and the knowledge base. The administrator
            # does not execute investigations or decide cases.
            Permission.FRAUD_CASES_MANAGE,
            Permission.KNOWLEDGE_VIEW,
            Permission.KNOWLEDGE_MANAGE,
        }
    ),
    # Task 05: the support agent works in the Customer Support workspace (no bundled-mock workspace page).
    RoleCode.SUPPORT: frozenset({Permission.SESSION_READ, Permission.SUPPORT_WORK})
    | {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.SUPPORT_TICKETS_READ, Permission.CRM_NOTES_READ,
       Permission.ACCOUNTS_READ},
    # Task 06: the analyst works in the Data Analyst workspace (no bundled-mock workspace page).
    RoleCode.ANALYST: frozenset({Permission.SESSION_READ, Permission.ANALYST_WORK, Permission.ANALYST_QUERY,
                                 Permission.ANALYST_EXPORT, Permission.ANALYST_SAVE_QUERIES})
    | {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.LOANS_READ, Permission.ACCOUNTS_READ,
       Permission.FRAUD_ALERTS_READ},
    # Task 08: the fraud investigator works in the Fraud Investigator workspace (no bundled-mock workspace page). Loans and
    # support cases are related evidence of an investigation (fields still need explicit policy rules).
    RoleCode.FRAUD: frozenset({Permission.SESSION_READ, Permission.FRAUD_WORK, Permission.FRAUD_EXECUTE, Permission.FRAUD_BATCH_EXECUTE,
                               Permission.FRAUD_RESOLVE, Permission.KNOWLEDGE_VIEW, Permission.KNOWLEDGE_MANAGE})
    | {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.KYC_DOCUMENTS_READ, Permission.ACCOUNTS_READ,
       Permission.FRAUD_ALERTS_READ, Permission.LOANS_READ, Permission.SUPPORT_TICKETS_READ},
    RoleCode.LOAN: _NON_ADMIN | {Permission.CUSTOMERS_READ, Permission.LOANS_READ, Permission.KYC_DOCUMENTS_READ, Permission.ACCOUNTS_READ},
}

ROLE_LABELS: dict[RoleCode, str] = {
    RoleCode.ADMIN: "Administrator",
    RoleCode.SUPPORT: "Customer Support Agent",
    RoleCode.ANALYST: "Data Analyst",
    RoleCode.FRAUD: "Fraud Investigator",
    RoleCode.LOAN: "Loan / Credit Officer",
}


def permissions_for(role: str) -> frozenset[Permission]:
    """Unknown or retired role codes get NO permissions (fail closed)."""
    try:
        return ROLE_PERMISSIONS[RoleCode(role)]
    except ValueError:
        return frozenset()
