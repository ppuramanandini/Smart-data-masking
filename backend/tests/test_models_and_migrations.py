"""Schema checks that need no database: model metadata, MySQL DDL, and offline Alembic SQL."""

import io
import re
from collections import Counter

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

import app.models  # noqa: F401
from app.core.config import BACKEND_DIR
from app.db.base import Base

BUSINESS_AND_IDENTITY = {"roles", "users", "customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes"}
AUTH_TABLES = {"auth_sessions", "login_attempts", "audit_events"}  # Task 01C, migration 0002
PRIVACY_TABLES = {"privacy_policy_rules"}  # Task 02, migration 0003
DATASET_TABLES = {"datasets", "dataset_pii_findings", "dataset_staging_rows"}  # Task 04, migration 0005
SUPPORT_TABLES = {"support_tasks", "support_task_notes", "notifications", "temporary_access_requests"}  # Task 05, 0006
ANALYST_TABLES = {"analyst_saved_queries", "analyst_query_runs", "analyst_exports"}  # Task 06, 0007
BFSI_TABLES = {"accounts", "fraud_alerts"}  # Task 07, 0008
FRAUD_TABLES = {"fraud_cases", "fraud_case_events", "investigation_batches", "investigation_executions", "investigation_events", "investigation_checks", "investigation_batch_items", "fraud_case_resolutions", "knowledge_documents", "knowledge_files", "knowledge_chunks"}  # Task 08, 0009
EXPECTED_TABLES = BUSINESS_AND_IDENTITY | AUTH_TABLES | PRIVACY_TABLES | DATASET_TABLES | SUPPORT_TABLES | ANALYST_TABLES | BFSI_TABLES | FRAUD_TABLES


def _ddl() -> str:
    d = mysql.dialect()
    return "\n".join(str(CreateTable(t).compile(dialect=d)) for t in Base.metadata.sorted_tables)


def test_expected_tables_registered():
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_every_table_is_innodb_utf8mb4():
    for t in Base.metadata.tables.values():
        assert t.kwargs["mysql_engine"] == "InnoDB"
        assert t.kwargs["mysql_charset"] == "utf8mb4"
        assert t.kwargs["mysql_collate"] == "utf8mb4_0900_ai_ci"


def test_constraint_and_index_names_fit_mysql_and_checks_are_unique_per_schema():
    ddl = _ddl()
    names = re.findall(r"CONSTRAINT (\w+)", ddl)
    names += [ix.name for t in Base.metadata.tables.values() for ix in t.indexes]
    assert all(n and len(n) <= 64 for n in names)
    checks = re.findall(r"CONSTRAINT (\w+) CHECK", ddl)
    dupes = [n for n, c in Counter(checks).items() if c > 1]
    assert not dupes, f"MySQL CHECK names must be unique per database: {dupes}"
    assert len(checks) == 78  # 18 from 0001 + 3 from 0002 + 7 from 0003 + 5 from 0005 + 15 from 0006 + 6 from 0007 + 8 from 0008 + 16 from 0009


def test_pii_columns_are_classified_and_commented():
    t = Base.metadata.tables
    assert t["customers"].c.card_number.info["pii"] == "high"
    assert t["customers"].c.account_number.info["pii"] == "high"
    assert t["kyc_documents"].c.document_number.info["pii"] == "high"
    assert t["crm_notes"].c.note_text.info["pii"] == "high"
    for table in t.values():
        for col in table.c:
            if "pii" in col.info:
                assert col.comment and col.comment.startswith("PII:")


def test_password_hash_is_nullable_no_auth_yet():
    assert Base.metadata.tables["users"].c.password_hash.nullable is True


def test_financial_rows_restrict_customer_deletion():
    for name in ("transactions", "support_tickets", "loans", "kyc_documents", "crm_notes"):
        fk = next(iter(Base.metadata.tables[name].c.customer_id.foreign_keys))
        assert fk.ondelete == "RESTRICT"


# ------------------------------------------------------------------ Alembic configuration (no DB)


def _cfg(buf: io.StringIO | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), stdout=buf or io.StringIO())
    cfg.attributes["configure_logger"] = False
    cfg.attributes["database_url"] = None  # never read .env or the environment in these unit tests
    return cfg


def test_single_linear_head():
    script = ScriptDirectory.from_config(_cfg())
    assert script.get_heads() == ["0011"]
    assert script.get_revision("0011").down_revision == "0010"
    assert script.get_revision("0010").down_revision == "0009"
    assert script.get_revision("0009").down_revision == "0008"
    assert script.get_revision("0008").down_revision == "0007"
    assert script.get_revision("0007").down_revision == "0006"
    assert script.get_revision("0006").down_revision == "0005"
    assert script.get_revision("0005").down_revision == "0004"
    assert script.get_revision("0004").down_revision == "0003"
    assert script.get_revision("0003").down_revision == "0002"
    assert script.get_revision("0002").down_revision == "0001"
    assert script.get_revision("0001").down_revision is None


def test_alembic_ini_contains_no_url():
    text = (BACKEND_DIR / "alembic.ini").read_text(encoding="utf-8")
    assert re.search(r"^sqlalchemy\.url\s*=\s*$", text, re.M)


def test_offline_upgrade_renders_mysql_ddl(capsys):
    # Offline mode needs no database and no credentials (database_url=None -> dialect-only URL).
    cfg = _cfg()
    command.upgrade(cfg, "head", sql=True)
    sql = capsys.readouterr().out
    for t in EXPECTED_TABLES | {"alembic_version"}:
        assert f"CREATE TABLE {t}" in sql
    assert "ENGINE=InnoDB" in sql
    checks = re.findall(r"CONSTRAINT (\w+) CHECK", sql)
    # ck_roles_code is created twice in the script (0001, then narrowed in 0002),
    # ck_audit_events_event_type four times (0002, widened in 0003, 0005 for the Task 04 admin events and 0006 for
    # the Task 05 support events) and ck_privacy_policy_rules_strategy twice (0003, then widened in 0004 for
    # 'sanitize'): unique per final schema.
    # Task 06 (0007) widens ck_audit_events_event_type a fifth time and re-creates the notification category / link
    # type and temporary-access resource CHECKs once each.
    # Task 07 (0008) re-creates the temporary-access and dataset resource CHECKs once more.
    # Task 08 (0009) widens the audit event type and the notification category / link type CHECKs once more.
    # Task 10 (0010) widens the dataset resource CHECK with the PII-review target, (0011) with the nine source datasets.
    recreated = {"ck_roles_code": 2, "ck_audit_events_event_type": 6, "ck_privacy_policy_rules_strategy": 2,
                 "ck_notifications_category": 3, "ck_notifications_link_type": 3, "ck_temporary_access_requests_resource_allowed": 3,
                 "ck_datasets_resource_allowed": 4}
    final = [c for c in checks if c not in recreated]
    assert len(final) == len(set(final)) == 71 and all(checks.count(c) == n for c, n in recreated.items())
    assert "INSERT INTO alembic_version (version_num) VALUES ('0001')" in sql
    assert "UPDATE alembic_version SET version_num='0002'" in sql
    assert "UPDATE alembic_version SET version_num='0003'" in sql
    assert "UPDATE alembic_version SET version_num='0004'" in sql
    assert "UPDATE alembic_version SET version_num='0005'" in sql
    assert "'redact', 'sanitize')" in sql  # 0004: strategy CHECK gains 'sanitize'
    assert "'policy_changed', 'user_updated')" in sql  # 0005: admin audit events
    assert "UPDATE alembic_version SET version_num='0006'" in sql
    assert "UPDATE alembic_version SET version_num='0007'" in sql
    assert "UPDATE alembic_version SET version_num='0008'" in sql
    assert "INSERT INTO accounts" not in sql and "INSERT INTO fraud_alerts" not in sql  # 0008 seeds nothing
    assert "UPDATE alembic_version SET version_num='0009'" in sql and "INSERT INTO fraud_cases" not in sql  # 0009 seeds nothing
    assert "'knowledge_document', 'knowledge_search')" in sql  # 0009: audit event types
    assert "UPDATE alembic_version SET version_num='0010'" in sql and "'fraud_alerts', 'pii_review')" in sql  # 0010
    assert "UPDATE alembic_version SET version_num='0011'" in sql and "'src_support_tickets', 'src_loan_applications')" in sql  # 0011
    assert "'data_export', 'visualization')" in sql and "INSERT INTO analyst_saved_queries" not in sql  # 0007
    assert "'access_expired', 'ai_request')" in sql  # 0006: support audit events
    assert "INSERT INTO temporary_access_requests" not in sql and "INSERT INTO notifications" not in sql  # start empty
    assert "INSERT INTO datasets" not in sql  # the registry starts empty
    assert "INSERT INTO privacy_policy_rules" not in sql  # no policy is seeded (default deny)
    for code in ("admin", "support", "analyst", "fraud", "loan"):
        assert f"VALUES ('{code}'," in sql  # approved roles provisioned by the migration
    assert "DELETE FROM roles WHERE code IN ('compliance', 'dba')" in sql


def test_offline_downgrade_renders_drop_tables_only(capsys):
    cfg = _cfg()
    command.downgrade(cfg, "0001:base", sql=True)
    sql = capsys.readouterr().out
    assert sql.count("DROP TABLE") == len(BUSINESS_AND_IDENTITY)
    assert "DROP INDEX" not in sql  # MySQL error 1553 if FK-backing indexes are dropped first
