"""Deterministic privacy engine (Task 02): role-aware, field-level, default-deny access decisions and
backend masking.

* ``catalog``    resources and fields the engine knows (from the SQLAlchemy models)
* ``strategies`` pure masking functions (NONE, FULL, PARTIAL, EMAIL, PHONE, ACCOUNT, NAME, REDACT, SANITIZE)
* ``policy``     validated rule representation and conflict resolution
* ``repository`` rule sources (MySQL ``privacy_policy_rules``; in-memory for tests)
* ``engine``     ``PrivacyEngine.evaluate`` (decide), ``protect`` / ``protect_many`` (mask + audit) and
                 ``protect_query`` (decide, fetch allowed fields only, mask, audit)
* ``detection``  deterministic detection of identifiers in text; ``sanitize`` for free text (Task 03)
* ``demo_policies``  DEMO rules for local development only (``python -m app.privacy.demo_policies``)

Used by ``app.services.protected_data`` (Task 03), which every business-data endpoint goes through.
New business endpoints must use that service, never query the business tables directly.
"""

from app.privacy.engine import AccessDecision, AccessRequest, FieldDecision, PrivacyEngine, Principal, Reason
from app.privacy.repository import SqlPolicyRepository, StaticPolicyRepository

__all__ = [
    "AccessDecision", "AccessRequest", "FieldDecision", "PrivacyEngine", "Principal", "Reason",
    "SqlPolicyRepository", "StaticPolicyRepository",
]  # fmt: skip
