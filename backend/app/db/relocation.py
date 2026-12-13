"""Point four application models at preserved ``legacy_*`` tables (configuration only; nothing is renamed).

Why this exists: an operator import (``import_saffron_dataset.py``) placed nine source-dataset tables into
``nishjay_dev`` under the names ``customers``, ``accounts``, ``transactions`` and ``support_tickets``, after renaming the
application's own tables to ``legacy_<YYYYMMDD>_<HHMMSS>_<name>``. The application's records, and every foreign key from
``fraud_alerts``, ``loans``, ``support_tasks``, ``crm_notes``, ``kyc_documents`` and ``temporary_access_requests``, now
live in those ``legacy_*`` tables, while the ORM still asked for ``customers.id``, ``customers.customer_ref``, ... in the
imported table: MySQL answered "Unknown column", surfaced as 503 by the protected-data layer.

``APP_TABLE_OVERRIDES=customers=legacy_20261030_171628_customers,accounts=...`` makes the application read and write its
own data where it now lives. Only these four tables may be relocated, only to a name of the exact ``legacy_<stamp>_<name>``
form, and never against a ``*_test`` database. Logical names (privacy resources, policies, audit, catalog) are unchanged.
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import Table
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.models.banking import Customer, SupportTicket, Transaction
from app.models.bfsi import Account

log = logging.getLogger(__name__)
RELOCATABLE: dict[str, Table] = {
    "customers": Customer.__table__, "accounts": Account.__table__, "transactions": Transaction.__table__,
    "support_tickets": SupportTicket.__table__,
}  # fmt: skip
_ORIGINAL = {k: t.name for k, t in RELOCATABLE.items()}


def validate(overrides: dict[str, str]) -> dict[str, str]:
    for key, target in overrides.items():
        if key not in RELOCATABLE:
            raise ValueError(f"APP_TABLE_OVERRIDES: '{key}' cannot be relocated (allowed: {', '.join(RELOCATABLE)})")
        if not re.fullmatch(rf"legacy_[0-9]{{8}}_[0-9]{{6}}_{key}", target):
            raise ValueError(f"APP_TABLE_OVERRIDES: the target for '{key}' must look like legacy_YYYYMMDD_HHMMSS_{key}")
    return overrides


def apply(settings: Settings) -> dict[str, str]:
    """Apply the configured relocation (process-wide, before any query). Returns what is in effect."""
    overrides = validate(dict(settings.app_table_overrides))
    if overrides and settings.database_url is not None:
        database = make_url(settings.database_url.get_secret_value()).database or ""
        if database.endswith("_test"):
            raise ValueError("APP_TABLE_OVERRIDES must not be used with a *_test database")
    for key, table in RELOCATABLE.items():
        target = overrides.get(key, _ORIGINAL[key])
        if table.name != target:
            table.name = target
            table.fullname = target
    if overrides:
        log.info("application tables relocated: %s", ", ".join(f"{k}->{v}" for k, v in sorted(overrides.items())))
    return overrides


def reset() -> None:
    """Back to the model's own names (tests)."""
    for key, table in RELOCATABLE.items():
        table.name = table.fullname = _ORIGINAL[key]
