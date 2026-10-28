"""Real MySQL: the account administration CLI (python -m app.cli)."""

import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cli import main
from app.main import create_app
from app.seed.loader import load
from app.seed.synthetic import generate
from tests.conftest import reset_schema, test_settings

PW = "Initial-Admin-Passphrase-42"


class TtyIO(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def cli_env(mysql_url, mysql_engine, monkeypatch):
    reset_schema(mysql_url, mysql_engine)
    for k, v in {"DATABASE_URL": mysql_url, "TEST_DATABASE_URL": "", "APP_ENV": "test",
                 "ARGON2_TIME_COST": "1", "ARGON2_MEMORY_KIB": "1024", "ARGON2_PARALLELISM": "1"}.items():  # fmt: skip
        monkeypatch.setenv(k, v)
    yield mysql_engine
    reset_schema(mysql_url, mysql_engine)


def _q(engine, sql, **p):  # noqa: ANN001, ANN003
    with engine.connect() as c:
        return c.execute(text(sql), p).all()


def test_create_admin_from_stdin_never_prints_password(cli_env, capsys):
    code = main(["create-admin", "--email", "Owner@Bank.Example", "--name", "Owner", "--password-stdin"], stdin=io.StringIO(PW + "\r\n"))
    out = capsys.readouterr()
    assert code == 0 and PW not in out.out + out.err
    assert "Created Administrator user" in out.out
    row = _q(cli_env, "SELECT u.email, r.code, u.password_hash, u.is_active FROM users u JOIN roles r ON r.id=u.role_id")[0]
    assert row.email == "owner@bank.example" and row.code == "admin" and row.is_active
    assert row.password_hash.startswith("$argon2id$") and PW not in row.password_hash
    assert _q(cli_env, "SELECT event_type, reason FROM audit_events")[0] == ("user_created", "cli:admin")


def test_created_admin_can_sign_in(cli_env, mysql_url):
    assert main(["create-admin", "--email", "owner@bank.example", "--name", "Owner", "--password-stdin"], stdin=io.StringIO(PW)) == 0
    with TestClient(create_app(test_settings(database_url=mysql_url))) as c:
        r = c.post("/api/v1/auth/login", json={"email": "owner@bank.example", "password": PW})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"


@pytest.mark.parametrize("weak", ["short", "owner@bank.example", "aaaaaaaaaaaaaaa"])
def test_weak_password_rejected_and_not_echoed(cli_env, capsys, weak):
    code = main(["create-admin", "--email", "owner@bank.example", "--name", "O", "--password-stdin"], stdin=io.StringIO(weak))
    err = capsys.readouterr().err
    assert code == 2 and _q(cli_env, "SELECT COUNT(*) FROM users")[0][0] == 0
    assert weak not in err or weak == "owner@bank.example"  # the email may be named; never the password


def test_duplicate_email_refused(cli_env):
    args = ["create-user", "--email", "a@bank.example", "--name", "A", "--role", "loan", "--password-stdin"]
    assert main(args, stdin=io.StringIO(PW)) == 0
    assert main(args, stdin=io.StringIO(PW)) == 3


def test_retired_roles_cannot_be_created(cli_env):
    for role in ("compliance", "dba"):
        with pytest.raises(SystemExit) as exc:
            main(["create-user", "--email", "x@bank.example", "--name", "X", "--role", role, "--password-stdin"], stdin=io.StringIO(PW))
        assert exc.value.code == 2


def test_requires_tty_or_explicit_stdin_flag(cli_env, capsys):
    assert main(["create-admin", "--email", "o@bank.example", "--name", "O"], stdin=io.StringIO(PW)) == 2
    assert "--password-stdin" in capsys.readouterr().err


def test_interactive_prompt_requires_matching_entries(cli_env):
    answers = iter([PW, PW + "typo"])
    assert main(["create-admin", "--email", "o@bank.example", "--name", "O"], stdin=TtyIO(), prompt=lambda _: next(answers)) == 2
    prompts: list[str] = []
    answers2 = iter([PW, PW])
    code = main(["create-admin", "--email", "o@bank.example", "--name", "O"], stdin=TtyIO(),
                prompt=lambda p: (prompts.append(p), next(answers2))[1])  # fmt: skip
    assert code == 0 and len(prompts) == 2 and all("hidden" in p or "Repeat" in p for p in prompts)


def test_set_password_revokes_sessions(cli_env, mysql_url):
    main(["create-user", "--email", "s@bank.example", "--name", "S", "--role", "support", "--password-stdin"], stdin=io.StringIO(PW))
    with TestClient(create_app(test_settings(database_url=mysql_url))) as c:
        assert c.post("/api/v1/auth/login", json={"email": "s@bank.example", "password": PW}).status_code == 200
        new_pw = "Rotated-Passphrase-77"
        assert main(["set-password", "--email", "s@bank.example", "--password-stdin"], stdin=io.StringIO(new_pw)) == 0
        assert c.get("/api/v1/auth/session").status_code == 401  # signed out everywhere
        assert c.post("/api/v1/auth/login", json={"email": "s@bank.example", "password": PW}).status_code == 401
        assert c.post("/api/v1/auth/login", json={"email": "s@bank.example", "password": new_pw}).status_code == 200
    assert ("password_set",) in _q(cli_env, "SELECT event_type FROM audit_events")


def test_set_password_unknown_email(cli_env):
    assert main(["set-password", "--email", "ghost@bank.example", "--password-stdin"], stdin=io.StringIO(PW)) == 3


def test_seed_after_admin_creation_reuses_existing_account(cli_env):
    assert main(["create-admin", "--email", "admin@nishjay.demo", "--name", "Real Admin", "--password-stdin"], stdin=io.StringIO(PW)) == 0
    before = _q(cli_env, "SELECT full_name, password_hash FROM users WHERE email='admin@nishjay.demo'")[0]
    written = load(cli_env, generate(20))
    after = _q(cli_env, "SELECT full_name, password_hash FROM users WHERE email='admin@nishjay.demo'")[0]
    assert after == before  # never modified by the seed
    assert written["users"] == 9 and written["customers"] == 20
    assert _q(cli_env, "SELECT COUNT(*) FROM users WHERE password_hash IS NOT NULL")[0][0] == 1
