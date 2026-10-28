from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import BACKEND_DIR, DEFAULT_DEV_ORIGINS, Settings

SECRET = "Sup3r-Secret-Pw"
GOOD = f"mysql+pymysql://nishjay_app:{SECRET}@127.0.0.1:3306/nishjay_dev?charset=utf8mb4"
GOOD_TEST = f"mysql+pymysql://nishjay_app:{SECRET}@127.0.0.1:3306/nishjay_test?charset=utf8mb4"


def test_defaults_without_env(make_settings):
    s = make_settings()
    assert s.app_env == "development"
    assert s.database_url is None and not s.database_configured
    assert s.cors_origins == DEFAULT_DEV_ORIGINS
    assert s.safe_database_label() == "<not configured>"


def test_reads_environment_variables(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", GOOD)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    s = Settings(_env_file=None)
    assert s.app_env == "test"
    assert s.database_url.get_secret_value() == GOOD
    assert s.cors_origins == ["http://localhost:5173"]


def test_blank_database_url_means_not_configured(make_settings):
    assert make_settings(database_url="   ").database_url is None


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        (f"postgresql://u:{SECRET}@localhost/nishjay", "mysql+pymysql"),
        ("sqlite:///nishjay.db", "mysql+pymysql"),
        (f"mysql://u:{SECRET}@localhost/nishjay", "mysql+pymysql"),
        (f"mysql+pymysql://u:{SECRET}@localhost:3306/", "database name"),
        (f"mysql+pymysql://u:{SECRET}@/nishjay", "host"),
        ("not a url", "not a valid"),
    ],
)
def test_rejects_non_mysql_or_incomplete_urls(make_settings, url, fragment):
    with pytest.raises(ValidationError) as exc:
        make_settings(database_url=url)
    assert fragment in str(exc.value)


def test_password_never_appears_in_repr_dump_or_errors(make_settings):
    s = make_settings(database_url=GOOD, test_database_url=GOOD_TEST)
    for text in (repr(s), str(s), s.model_dump_json(), s.safe_database_label()):
        assert SECRET not in text
        assert "nishjay_app" not in s.safe_database_label()
    with pytest.raises(ValidationError) as exc:
        make_settings(database_url=f"postgresql://u:{SECRET}@h/db")
    assert SECRET not in str(exc.value)
    with pytest.raises(ValidationError) as exc:
        make_settings(test_database_url=GOOD)  # wrong name; cross-check error
    assert SECRET not in str(exc.value)


def test_safe_label_shows_only_target(make_settings):
    assert make_settings(database_url=GOOD).safe_database_label() == "mysql+pymysql://127.0.0.1:3306/nishjay_dev"


def test_test_database_must_end_with_test_suffix(make_settings):
    with pytest.raises(ValidationError, match="_test"):
        make_settings(test_database_url=GOOD)
    assert make_settings(test_database_url=GOOD_TEST).test_database_url is not None


def test_test_database_must_differ_from_main(make_settings):
    same = GOOD_TEST
    with pytest.raises(ValidationError, match="different database"):
        make_settings(database_url=same, test_database_url=same)


def test_production_requires_database_url(make_settings):
    with pytest.raises(ValidationError, match="required when APP_ENV=production"):
        make_settings(app_env="production")
    assert make_settings(app_env="production", database_url=GOOD).app_env == "production"


def test_unknown_app_env_rejected(make_settings):
    with pytest.raises(ValidationError):
        make_settings(app_env="staging")


def test_cors_comma_separated_and_normalised(make_settings):
    s = make_settings(cors_origins="http://localhost:5173/, https://app.example.test")
    assert s.cors_origins == ["http://localhost:5173", "https://app.example.test"]


@pytest.mark.parametrize("origin", ["*", "http://*.example.test", "localhost:5173", "ftp://x.test", "http://localhost:5173/app"])
def test_cors_rejects_wildcards_and_malformed_origins(make_settings, origin):
    with pytest.raises(ValidationError):
        make_settings(cors_origins=origin)


@pytest.mark.parametrize("field,value", [("db_pool_size", 0), ("db_connect_timeout_seconds", 0), ("db_pool_recycle_seconds", 5)])
def test_numeric_limits(make_settings, field, value):
    with pytest.raises(ValidationError):
        make_settings(**{field: value})


def test_env_example_is_valid_and_contains_placeholders_only(monkeypatch):
    for var in ("APP_ENV", "DATABASE_URL", "TEST_DATABASE_URL", "CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)  # real environment variables would override the file
    example = BACKEND_DIR / ".env.example"
    text = example.read_text(encoding="utf-8")
    s = Settings(_env_file=example)
    assert s.database_url is not None and s.test_database_url is not None
    assert "CHANGE_ME" in s.database_url.get_secret_value()
    assert "CHANGE_ME" in s.test_database_url.get_secret_value()
    # Only the placeholder password may appear in the file.
    for line in text.splitlines():
        if line.strip().startswith(("DATABASE_URL", "TEST_DATABASE_URL")):
            assert ":CHANGE_ME@" in line


def test_real_env_file_is_gitignored():
    gitignore = (Path(BACKEND_DIR).parent / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in gitignore and "!.env.example" in gitignore
