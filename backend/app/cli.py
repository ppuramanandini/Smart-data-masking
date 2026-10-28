"""Account administration CLI. Run from ``backend/`` with the virtual environment active.

    python -m app.cli create-admin --email you@yourbank.example --name "Your Name"
    python -m app.cli create-user  --email agent@yourbank.example --name "Agent" --role support
    python -m app.cli set-password --email agent@yourbank.example

Passwords are NEVER accepted as command-line arguments (they would land in shell history and process
listings). By default you are prompted twice with input hidden. For automation, ``--password-stdin``
reads one line from standard input. The password is never printed, logged or written anywhere except
as an Argon2id hash.

Exit codes: 0 ok · 2 invalid input/configuration · 3 conflict (email exists / not found) ·
4 database not migrated · 5 database error
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable

from pydantic import ValidationError
from sqlalchemy import Engine, insert, inspect, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.auth.passwords import Passwords, WeakPasswordError
from app.auth.permissions import ROLE_LABELS
from app.auth.tokens import normalize_email
from app.core.clock import Clock
from app.core.config import Settings
from app.db.session import build_engine
from app.models.enums import AuditEventType, AuditOutcome, RoleCode, SessionRevokeReason
from app.models.identity import Role, User
from app.models.security import AuditEvent, AuthSession


class CliError(Exception):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def read_password(args: argparse.Namespace, *, stdin=sys.stdin, prompt: Callable[[str], str] = getpass.getpass) -> str:  # noqa: ANN001
    if args.password_stdin:
        line = stdin.readline()
        if not line:
            raise CliError("No password received on standard input.", 2)
        return line.rstrip("\r\n")
    if not stdin.isatty():
        raise CliError("No interactive terminal. Use --password-stdin to pipe the password in.", 2)
    first = prompt("New password (input hidden): ")
    second = prompt("Repeat new password: ")
    if first != second:
        raise CliError("The two passwords did not match. Nothing was changed.", 2)
    return first


def _ensure_migrated(engine: Engine) -> None:
    insp = inspect(engine)
    if not (insp.has_table("users") and insp.has_table("auth_sessions") and insp.has_table("audit_events")):
        raise CliError("Database is not migrated. Run: python -m alembic upgrade head", 4)


def _audit(conn, clock: Clock, event: AuditEventType, *, target_user_id: int, reason: str) -> None:  # noqa: ANN001
    conn.execute(
        insert(AuditEvent.__table__).values(
            occurred_at=clock.now(), event_type=event.value, outcome=AuditOutcome.SUCCESS.value,
            target_user_id=target_user_id, reason=reason, path="cli",
        )  # fmt: skip
    )


def create_user(engine: Engine, settings: Settings, *, email: str, name: str, role: RoleCode, password: str,
                clock: Clock | None = None) -> int:  # fmt: skip
    clock = clock or Clock()
    email = normalize_email(email)
    if "@" not in email or len(email) > 254:
        raise CliError("Please give a valid email address.", 2)
    if not name.strip():
        raise CliError("Please give the user's full name.", 2)
    passwords = Passwords(settings)
    try:
        passwords.check_policy(password, email=email)
    except WeakPasswordError as exc:
        raise CliError(str(exc), 2) from None
    _ensure_migrated(engine)
    with engine.begin() as conn:
        role_id = conn.execute(select(Role.id).where(Role.code == role.value)).scalar()
        if role_id is None:
            raise CliError(f"Role '{role.value}' is missing. Run: python -m alembic upgrade head", 4)
        if conn.execute(select(User.id).where(User.email == email)).first() is not None:
            raise CliError("A user with that email already exists. Use set-password to change their password.", 3)
        try:
            user_id = conn.execute(
                insert(User).values(email=email, full_name=name.strip(), role_id=role_id,
                                    password_hash=passwords.hash(password), is_active=True)  # fmt: skip
            ).inserted_primary_key[0]
        except IntegrityError:
            raise CliError("A user with that email already exists.", 3) from None
        _audit(conn, clock, AuditEventType.USER_CREATED, target_user_id=user_id, reason=f"cli:{role.value}")
    return user_id


def set_password(engine: Engine, settings: Settings, *, email: str, password: str, clock: Clock | None = None) -> int:
    """Set/reset a password and revoke all of that user's sessions. Returns the number of sessions revoked."""
    clock = clock or Clock()
    email = normalize_email(email)
    passwords = Passwords(settings)
    try:
        passwords.check_policy(password, email=email)
    except WeakPasswordError as exc:
        raise CliError(str(exc), 2) from None
    _ensure_migrated(engine)
    with engine.begin() as conn:
        user_id = conn.execute(select(User.id).where(User.email == email)).scalar()
        if user_id is None:
            raise CliError("No user with that email.", 3)
        conn.execute(update(User).where(User.id == user_id).values(password_hash=passwords.hash(password)))
        revoked = conn.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=clock.now(), revoked_reason=SessionRevokeReason.PASSWORD_CHANGED.value)
        ).rowcount
        _audit(conn, clock, AuditEventType.PASSWORD_SET, target_user_id=user_id, reason="cli")
    return revoked


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="NISHJAY account administration")
    sub = p.add_subparsers(dest="command", required=True)
    stdin_help = "read the password from standard input instead of a hidden prompt"

    a = sub.add_parser("create-admin", help="create the initial (or another) Administrator")
    a.add_argument("--email", required=True)
    a.add_argument("--name", required=True)
    a.add_argument("--password-stdin", action="store_true", help=stdin_help)

    u = sub.add_parser("create-user", help="create a user with one of the five approved roles")
    u.add_argument("--email", required=True)
    u.add_argument("--name", required=True)
    u.add_argument("--role", required=True, choices=[r.value for r in RoleCode])
    u.add_argument("--password-stdin", action="store_true", help=stdin_help)

    s = sub.add_parser("set-password", help="set or reset a user's password (signs them out everywhere)")
    s.add_argument("--email", required=True)
    s.add_argument("--password-stdin", action="store_true", help=stdin_help)
    return p


def main(argv: list[str] | None = None, *, stdin=sys.stdin, prompt: Callable[[str], str] = getpass.getpass) -> int:  # noqa: ANN001
    args = build_parser().parse_args(argv)
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"error: invalid configuration:\n{exc}", file=sys.stderr)
        return 2
    if settings.database_url is None:
        print("error: DATABASE_URL is not set (see backend/.env.example)", file=sys.stderr)
        return 2
    engine = build_engine(settings.database_url, settings, null_pool=True)
    try:
        password = read_password(args, stdin=stdin, prompt=prompt)
        if args.command in ("create-admin", "create-user"):
            role = RoleCode.ADMIN if args.command == "create-admin" else RoleCode(args.role)
            user_id = create_user(engine, settings, email=args.email, name=args.name, role=role, password=password)
            print(f"Created {ROLE_LABELS[role]} user #{user_id} ({normalize_email(args.email)}). They can sign in now.")
        else:
            revoked = set_password(engine, settings, email=args.email, password=password)
            print(f"Password updated for {normalize_email(args.email)}. Signed out of {revoked} active session(s).")
        return 0
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except SQLAlchemyError as exc:
        print(f"error: database operation failed ({type(getattr(exc, 'orig', None) or exc).__name__}); nothing was changed",
              file=sys.stderr)  # fmt: skip
        return 5
    finally:
        password = ""  # noqa: F841  (drop the reference as soon as possible)
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
