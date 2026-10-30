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
    # Task 04 (migration 0005): Admin data management. Ids and reason codes only, never values.
    DATASET_UPLOADED = "dataset_uploaded"  # resource = target table, record_id = dataset id
    DATASET_IMPORTED = "dataset_imported"
    DATASET_DISCARDED = "dataset_discarded"
    POLICY_CHANGED = "policy_changed"  # reason created / updated / activated / deactivated; record_id = rule id
    USER_UPDATED = "user_updated"  # role or status change by an administrator
    # Task 05: Customer Support workspace. Identifiers and reason codes only, never values or prompt text.
    TASK_ASSIGNED = "task_assigned"  # an administrator assigned a support task; record_id = task id
    TASK_UPDATED = "task_updated"  # status change or completion; reason = new status
    NOTE_ADDED = "note_added"  # resource crm_notes, record_id = note id
    FOLLOWUP_SCHEDULED = "followup_scheduled"  # record_id = new task id
    BLIND_CHECK = "blind_check"  # reason = rule:version:result; record_id = customer id
    ACCESS_REQUESTED = "access_requested"  # temporary access request created; record_id = request id
    ACCESS_DECIDED = "access_decided"  # approval or rejection by an approver; reason = decision
    ACCESS_REVOKED = "access_revoked"
    ACCESS_EXPIRED = "access_expired"
    AI_REQUEST = "ai_request"  # privacy gateway run; reason = mode:status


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


class DatasetStatus(enum.StrEnum):
    """Lifecycle of an uploaded CSV (Task 04). ``validated`` and ``import_failed`` hold staging rows."""

    VALIDATED = "validated"  # passed validation and the PII scan; waiting for an administrator to import it
    REJECTED = "rejected"  # failed validation; nothing staged
    IMPORTED = "imported"  # rows written to the target table; staging rows deleted
    IMPORT_FAILED = "import_failed"  # import rolled back (e.g. a referenced record vanished); may be retried
    DISCARDED = "discarded"  # withdrawn by an administrator; staging rows deleted


class ValidationStatus(enum.StrEnum):
    PASSED = "passed"
    FAILED = "failed"


class PiiScanStatus(enum.StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"  # the scan raised; the dataset cannot be imported
    NOT_RUN = "not_run"  # validation failed first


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


class SupportTaskType(enum.StrEnum):
    """Task 05: what a support assignment asks the agent to do."""

    CALL = "call"
    EMAIL = "email"
    FOLLOW_UP = "follow_up"
    CASE = "case"


class SupportTaskStatus(enum.StrEnum):
    NEW = "new"
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class NotificationCategory(enum.StrEnum):
    ASSIGNMENT = "assignment"  # a task was assigned to you
    CASE_UPDATE = "case_update"
    ACCESS_REQUEST = "access_request"  # (approvers) a request needs a decision
    ACCESS_DECISION = "access_decision"  # (requester) approval, rejection, grant
    ACCESS_EXPIRED = "access_expired"  # (requester) grant expired or revoked
    BLIND_CHECK = "blind_check"
    DENIED = "denied"  # a protected operation was denied by policy


class NotificationLink(enum.StrEnum):
    NONE = "none"
    TASK = "task"
    CUSTOMER = "customer"
    ACCESS_REQUEST = "access_request"


class AccessRequestStatus(enum.StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    REVOKED = "revoked"


class ApprovalDecision(enum.StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
