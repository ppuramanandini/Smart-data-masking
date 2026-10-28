"""Real MySQL: the seed command persists data, and refuses unmigrated or non-empty databases. Marker: mysql."""

from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import text

from app.seed.__main__ import main as seed_main
from app.seed.loader import SeedRefused, load
from app.seed.synthetic import generate
from tests.conftest import alembic_config, reset_schema


@pytest.fixture
def clean_schema(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    return mysql_engine


def _counts(engine) -> dict[str, int]:
    tables = ["roles", "users", "customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes"]
    with engine.connect() as c:
        return {t: c.execute(text(f"SELECT COUNT(*) FROM `{t}`")).scalar_one() for t in tables}


def test_refuses_unmigrated_database(mysql_url, clean_schema):
    command.downgrade(alembic_config(mysql_url), "base")
    with pytest.raises(SeedRefused) as exc:
        load(clean_schema, generate(20))
    assert exc.value.exit_code == 4


def test_seed_persists_and_reads_back(clean_schema):
    ds = generate(40, 99)
    written = load(clean_schema, ds)
    assert written == ds.counts()
    assert _counts(clean_schema) == ds.counts()
    with clean_schema.connect() as c:
        row = c.execute(text("SELECT full_name, balance, segment FROM customers WHERE customer_ref='CUS-1001'")).one()
        assert (row.full_name, row.balance, row.segment) == ("Ravi Kumar", Decimal("184250.00"), "premium")
        assert c.execute(text("SELECT COUNT(*) FROM users WHERE password_hash IS NOT NULL")).scalar_one() == 0
        orphans = c.execute(
            text("SELECT COUNT(*) FROM transactions t LEFT JOIN customers c ON c.id=t.customer_id WHERE c.id IS NULL")
        ).scalar_one()
        assert orphans == 0


def test_second_seed_is_refused_and_changes_nothing(clean_schema):
    load(clean_schema, generate(20))
    before = _counts(clean_schema)
    with pytest.raises(SeedRefused) as exc:
        load(clean_schema, generate(20))
    assert exc.value.exit_code == 3
    assert _counts(clean_schema) == before


def test_cli_end_to_end(mysql_url, clean_schema, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", mysql_url)
    monkeypatch.setenv("TEST_DATABASE_URL", "")
    monkeypatch.setenv("APP_ENV", "test")
    assert seed_main(["--customers", "25"]) == 0
    out = capsys.readouterr().out
    assert "Seed complete" in out
    pw = mysql_url.split(":", 2)[2].split("@", 1)[0]
    assert pw not in out
    assert _counts(clean_schema)["customers"] == 25
    assert seed_main(["--customers", "25"]) == 3  # refuses to overwrite


def test_cli_refuses_production(mysql_url, clean_schema, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", mysql_url)
    monkeypatch.setenv("TEST_DATABASE_URL", "")
    monkeypatch.setenv("APP_ENV", "production")
    assert seed_main(["--customers", "10"]) == 2
    assert _counts(clean_schema)["customers"] == 0
