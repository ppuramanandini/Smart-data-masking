"""Enumerations stored as VARCHAR + CHECK constraints (see ``app.db.base.str_enum``)."""

import enum


class RoleCode(enum.StrEnum):
    """The five approved roles (Task 01C). Matches the frontend role ids in ``src/data/roles.ts``.

    The prototype's 'compliance' and 'dba' roles are retired by migration 0002 and must not be re-added.
    """

    ADMIN = "admin"
    SUPPORT = "support"
    ANALYST = "analyst"
    FRAUD = "fraud"
    LOAN = "loan"


class AuditEventType(enum.StrEnum):
    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOGIN_RATE_LIMITED = "login_rate_limited"
    LOGOUT = "logout"
    SESSION_EXPIRED = "session_expired"
    SESSION_INVALID = "session_invalid"
    SESSION_REVOKED = "session_revoked"
    ACCESS_DENIED = "access_denied"
    CSRF_REJECTED = "csrf_rejected"
    ORIGIN_REJECTED = "origin_rejected"
    USER_CREATED = "user_created"
    PASSWORD_SET = "password_set"
    DATA_ACCESS = "data_access"  # Task 02: privacy engine decision (outcome success / denied / failure)


class AuditOutcome(enum.StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class SessionRevokeReason(enum.StrEnum):
    LOGOUT = "logout"
    EXPIRED = "expired"
    ROTATED = "rotated"
    ADMIN_REVOKED = "admin_revoked"
    PASSWORD_CHANGED = "password_changed"
    USER_INACTIVE = "user_inactive"


class PrivacyOperation(enum.StrEnum):
    """Operations the privacy engine evaluates (Task 02). Each needs its own explicit policy rules:
    a READ rule never implies EXPORT."""

    READ = "read"
    EXPORT = "export"


class PolicyEffect(enum.StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class MaskingStrategy(enum.StrEnum):
    """How an allowed field is presented. Only ``NONE`` returns the stored value unchanged."""

    NONE = "none"  # original value; only when a rule explicitly says so
    FULL = "full"  # fixed-length mask
    PARTIAL = "partial"  # first/last characters per the rule's reveal counts
    EMAIL = "email"  # masked local part, domain kept
    PHONE = "phone"  # last digits only
    ACCOUNT = "account"  # last characters of an account/card/document number only
    NAME = "name"  # leading characters of each word only
    REDACT = "redact"  # redaction marker
    SANITIZE = "sanitize"  # Task 03: free text with detected personal data replaced by placeholders


class CustomerSegment(enum.StrEnum):
    RETAIL = "retail"
    PREMIUM = "premium"
    SME = "sme"


class RiskLevel(enum.StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TransactionType(enum.StrEnum):
    CREDIT = "credit"
    DEBIT = "debit"


class TransactionChannel(enum.StrEnum):
    UPI = "upi"
    NEFT = "neft"
    IMPS = "imps"
    RTGS = "rtgs"
    CARD = "card"
    ATM = "atm"
    BRANCH = "branch"


class TransactionStatus(enum.StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"
    FAILED = "failed"
    REVERSED = "reversed"


class TicketStatus(enum.StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(enum.StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class LoanType(enum.StrEnum):
    PERSONAL = "personal"
    HOME = "home"
    AUTO = "auto"
    BUSINESS = "business"
    EDUCATION = "education"


class LoanStatus(enum.StrEnum):
    APPLIED = "applied"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    DISBURSED = "disbursed"
    CLOSED = "closed"


class KycDocumentType(enum.StrEnum):
    AADHAAR = "aadhaar"
    PAN = "pan"
    PASSPORT = "passport"
    VOTER_ID = "voter_id"
    DRIVING_LICENCE = "driving_licence"


class KycStatus(enum.StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPIRED = "expired"
