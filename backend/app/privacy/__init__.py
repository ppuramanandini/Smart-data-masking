"""Deterministic privacy engine (Task 02): role-aware, field-level, default-deny access decisions and
backend masking.

* ``catalog``    resources and fields the engine knows (from the SQLAlchemy models)
* ``strategies`` pure masking functions (NONE, FULL, PARTIAL, EMAIL, PHONE, ACCOUNT, NAME, REDACT)
* ``policy``     validated rule representation and conflict resolution
* ``repository`` rule sources (MySQL ``privacy_policy_rules``; in-memory for tests)
* ``engine``     ``PrivacyEngine.evaluate`` (decide) and ``protect`` / ``protect_many`` (mask + audit)

Not yet wired to any endpoint: no API returns customer data yet. Business endpoints added later must
pass every record through ``PrivacyEngine.protect``/``protect_many`` with ``Principal.from_session``.
"""

from app.privacy.engine import AccessDecision, AccessRequest, FieldDecision, PrivacyEngine, Principal, Reason
from app.privacy.repository import SqlPolicyRepository, StaticPolicyRepository

__all__ = [
    "AccessDecision", "AccessRequest", "FieldDecision", "PrivacyEngine", "Principal", "Reason",
    "SqlPolicyRepository", "StaticPolicyRepository",
]  # fmt: skip
