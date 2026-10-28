"""Importing this package registers every model on ``Base.metadata`` (used by Alembic)."""

from app.db.base import Base
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.identity import Role, User

__all__ = ["Base", "CrmNote", "Customer", "KycDocument", "Loan", "Role", "SupportTicket", "Transaction", "User"]
