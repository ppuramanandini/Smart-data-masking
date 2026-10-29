"""Importing this package registers every model on ``Base.metadata`` (used by Alembic)."""

from app.db.base import Base
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.datasets import Dataset, DatasetPiiFinding, DatasetStagingRow
from app.models.identity import Role, User
from app.models.privacy import PrivacyPolicyRule
from app.models.security import AuditEvent, AuthSession, LoginAttempt

__all__ = [
    "AuditEvent", "AuthSession", "Base", "CrmNote", "Customer", "Dataset", "DatasetPiiFinding",
    "DatasetStagingRow", "KycDocument", "Loan", "LoginAttempt", "PrivacyPolicyRule", "Role",
    "SupportTicket", "Transaction", "User",
]  # fmt: skip
