"""Server-side permission model for the five approved roles.

Permissions are defined in code (reviewable, version-controlled) and resolved from the role stored in
the database for the session's user. A role or permission sent by the client is never consulted.

Only permissions for things that exist today are defined. Role-specific module permissions (tickets,
loans, analytics, ...) will be added together with their endpoints in later tasks. Until then the four
non-admin roles have the same *server* permissions.
"""

from __future__ import annotations

import enum

from app.models.enums import RoleCode


class Permission(enum.StrEnum):
    SESSION_READ = "session:read"  # read own session / identity
    OVERVIEW_VIEW = "overview:view"  # Admin Overview page (frontend; mock data)
    AGENTS_VIEW = "agents:view"  # Agent Activity Center page (frontend; simulated)
    WORKSPACE_VIEW = "workspace:view"  # role workspace page (frontend)
    AUDIT_READ = "audit:read"  # GET /api/v1/admin/audit-events
    SESSIONS_REVOKE = "sessions:revoke"  # POST /api/v1/admin/users/{id}/revoke-sessions


_NON_ADMIN = frozenset({Permission.SESSION_READ, Permission.WORKSPACE_VIEW})

ROLE_PERMISSIONS: dict[RoleCode, frozenset[Permission]] = {
    RoleCode.ADMIN: frozenset(
        {
            Permission.SESSION_READ,
            Permission.OVERVIEW_VIEW,
            Permission.AGENTS_VIEW,
            Permission.AUDIT_READ,
            Permission.SESSIONS_REVOKE,
        }
    ),
    RoleCode.SUPPORT: _NON_ADMIN,
    RoleCode.ANALYST: _NON_ADMIN,
    RoleCode.FRAUD: _NON_ADMIN,
    RoleCode.LOAN: _NON_ADMIN,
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
