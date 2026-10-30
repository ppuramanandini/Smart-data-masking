"""Importing this package registers every model on ``Base.metadata`` (used by Alembic)."""

from app.db.base import Base
from app.models.analyst import AnalystExport, AnalystQueryRun, AnalystSavedQuery
from app.models.bfsi import Account, FraudAlert
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.datasets import Dataset, DatasetPiiFinding, DatasetStagingRow
from app.models.fraud import (
    FraudCase, FraudCaseEvent, FraudCaseResolution, InvestigationBatch, InvestigationBatchItem, InvestigationCheck,
    InvestigationEvent, InvestigationExecution, KnowledgeChunk, KnowledgeDocument, KnowledgeFile,
)  # fmt: skip
from app.models.identity import Role, User
from app.models.privacy import PrivacyPolicyRule
from app.models.security import AuditEvent, AuthSession, LoginAttempt
from app.models.support import Notification, SupportTask, SupportTaskNote, TemporaryAccessRequest

__all__ = [
    "AuditEvent", "AuthSession", "Base", "CrmNote", "Customer", "Dataset", "DatasetPiiFinding",
    "DatasetStagingRow", "KycDocument", "Loan", "LoginAttempt", "PrivacyPolicyRule", "Role",
    "SupportTicket", "Transaction", "User",
    "Notification", "SupportTask", "SupportTaskNote", "TemporaryAccessRequest",
    "AnalystExport", "AnalystQueryRun", "AnalystSavedQuery", "Account", "FraudAlert",
    "FraudCase", "FraudCaseEvent", "FraudCaseResolution", "InvestigationBatch", "InvestigationBatchItem", "InvestigationCheck",
    "InvestigationEvent", "InvestigationExecution", "KnowledgeChunk", "KnowledgeDocument", "KnowledgeFile",
]  # fmt: skip
