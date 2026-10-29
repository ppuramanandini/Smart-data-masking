"""Staff account administration from the Admin API (Task 04). Reuses the Task 01C building blocks.

* Passwords: ``app.auth.passwords.Passwords`` (policy check + Argon2id hash), the same object the login
  path uses. A password, when given, is checked, hashed and dropped; it is never stored, logged, audited
  or returned. Without one the account exists but cannot sign in until a password is set
  (``python -m app.cli set-password``), exactly like seeded accounts.
* Roles: only the five approved role codes (``RoleCode``); the role id comes from the ``roles`` table.
  The ACTING administrator's role comes from their session, never from the request.
* Sessions: changing a user's role or deactivating them revokes all of their sessions in the same
  transaction (``auth_sessions.revoked_at``), the mechanism ``AuthService`` already enforces.
* Safety: an administrator cannot change their own role or deactivate themselves, and the last active
  administrator cannot be demoted or deactivated (the admin rows are locked while this is checked).

Responses never include password hashes or session tokens: only ``has_password`` and a count of active
sessions. Each change and its audit events (``user_created`` / ``user_updated`` / ``session_revoked``)
commit together.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, and_, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.auth.audit import AuditWriter
from app.auth.passwords import Passwords, WeakPasswordError
from app.auth.permissions import ROLE_LABELS
from app.auth.tokens import normalize_email
from app.core.clock import Clock
from app.models.enums import AuditEventType, AuditOutcome, RoleCode, SessionRevokeReason
from app.models.identity import Role, User
from app.models.security import AuthSession
from app.privacy import Principal
from app.services.admin_errors import Conflict, InvalidInput, NotFound

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
U, R, S = User.__table__.c, Role.__table__.c, AuthSession.__table__.c


class UserNotFound(NotFound):
    detail = "User not found."


class EmailTaken(Conflict):
    code = "email_taken"
    detail = "A user with that email address already exists."


class WeakPassword(InvalidInput):
    code = "weak_password"


class SelfModification(Conflict):
    code = "cannot_modify_self"
    detail = "You cannot change your own role or deactivate your own account."


class LastAdministrator(Conflict):
    code = "last_administrator"
    detail = "This is the last active administrator. Create or activate another administrator first."


def like_escape(text: str) -> str:
    """Escape LIKE wildcards so search text matches literally (use with escape="\\")."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean_name(name: str) -> str:
    name = unicodedata.normalize("NFC", name).strip()
    if not name or len(name) > 150 or any(unicodedata.category(ch) in ("Cc", "Cf") for ch in name):
        raise InvalidInput(errors=[{"loc": ["full_name"], "code": "invalid_name"}])
    return name


class UserAdminService:
    def __init__(self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, passwords: Passwords) -> None:
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._passwords = passwords

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    def _select(self, now: datetime):  # noqa: ANN202
        active_sessions = (
            select(func.count()).where(
                S.user_id == U.id, S.revoked_at.is_(None), S.idle_expires_at > now, S.absolute_expires_at > now
            ).scalar_subquery()
        )  # fmt: skip
        return select(
            U.id, U.email, U.full_name, R.code.label("role"), U.is_active, U.password_hash.is_not(None).label("has_password"),
            U.last_login_at, U.created_at, U.updated_at, active_sessions.label("active_sessions"),
        ).join(Role.__table__, R.id == U.role_id)  # fmt: skip

    @staticmethod
    def _out(row: Any) -> dict[str, Any]:
        d = dict(row._mapping)
        d["has_password"] = bool(d["has_password"])
        try:
            d["role_label"] = ROLE_LABELS[RoleCode(d["role"])]
        except ValueError:
            d["role_label"] = d["role"]
        return d

    # ------------------------------------------------------------------ reads

    def list(
        self, *, q: str | None, role: str | None, is_active: bool | None, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], bool]:
        query = self._select(self._clock.now())
        if q:
            pattern = f"%{like_escape(q.strip().lower())}%"
            query = query.where(or_(U.email.like(pattern, escape="\\"), func.lower(U.full_name).like(pattern, escape="\\")))
        if role is not None:
            query = query.where(R.code == role)
        if is_active is not None:
            query = query.where(U.is_active.is_(is_active))
        query = query.order_by(U.id).limit(limit + 1).offset(offset)
        with self.engine.connect() as conn:
            rows = [self._out(r) for r in conn.execute(query)]
        return rows[:limit], len(rows) > limit

    def get(self, user_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return self._get(conn, user_id)

    def _get(self, conn: Connection, user_id: int) -> dict[str, Any]:
        row = conn.execute(self._select(self._clock.now()).where(U.id == user_id)).first()
        if row is None:
            raise UserNotFound()
        return self._out(row)

    def counts(self) -> dict[str, Any]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(R.code, U.is_active, U.password_hash.is_not(None), func.count())
                .join(Role.__table__, R.id == U.role_id).group_by(R.code, U.is_active, U.password_hash.is_not(None))
            ).all()  # fmt: skip
        by_role = {r.value: 0 for r in RoleCode}
        for code, active, _, n in rows:
            if active:
                by_role[code] = by_role.get(code, 0) + n
        return {
            "total": sum(r[3] for r in rows), "active": sum(r[3] for r in rows if r[1]),
            "without_password": sum(r[3] for r in rows if not r[2]), "active_by_role": by_role,
        }  # fmt: skip

    # ------------------------------------------------------------------ writes

    def create(
        self, actor: Principal, *, email: str, full_name: str, role: RoleCode, password: str | None,
        request: Request | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        email = normalize_email(email)
        # ASCII only: no zero-width or lookalike characters that would make a second "same" account.
        if len(email) > 254 or not email.isascii() or not EMAIL.fullmatch(email) or not email.isprintable():
            raise InvalidInput(errors=[{"loc": ["email"], "code": "invalid_email"}])
        name = _clean_name(full_name)
        password_hash = None
        if password is not None:
            try:
                self._passwords.check_policy(password, email=email)
            except WeakPasswordError as exc:  # the message never contains the password
                raise WeakPassword(detail=str(exc), errors=[{"loc": ["password"], "code": "weak_password"}]) from None
            password_hash = self._passwords.hash(password)
        now = self._clock.now()
        try:
            with self.engine.begin() as conn:
                role_id = conn.execute(select(R.id).where(R.code == role.value)).scalar()
                if role_id is None:  # schema not migrated: the five roles are provisioned by migrations
                    raise Conflict("role_missing", detail="The role is not provisioned. Run the database migrations.")
                if conn.execute(select(U.id).where(U.email == email)).first() is not None:
                    raise EmailTaken()
                user_id = conn.execute(insert(User.__table__).values(
                    email=email, full_name=name, role_id=role_id, password_hash=password_hash, is_active=True,
                    created_at=now, updated_at=now,
                )).inserted_primary_key[0]  # fmt: skip
                self._audit.record_in(
                    conn, AuditEventType.USER_CREATED, AuditOutcome.SUCCESS, request=request, actor_user_id=actor.user_id,
                    actor_role=actor.role, target_user_id=user_id, reason=f"admin:{role.value}",
                )  # fmt: skip
                return self._get(conn, user_id)
        except IntegrityError:
            raise EmailTaken() from None  # a concurrent create of the same email won

    def update(self, actor: Principal, user_id: int, changes: Mapping[str, Any], request: Request | None = None) -> dict[str, Any]:
        """``changes`` may hold ``role`` (RoleCode), ``is_active`` (bool) and ``full_name`` (str)."""
        with self.engine.begin() as conn:
            row = conn.execute(
                select(U.id, U.is_active, U.full_name, R.code.label("role")).join(Role.__table__, R.id == U.role_id)
                .where(U.id == user_id).with_for_update()
            ).first()  # fmt: skip
            if row is None:
                raise UserNotFound()
            new_role = changes.get("role")
            new_role = new_role.value if new_role is not None else row.role
            new_active = changes.get("is_active", row.is_active)
            role_changed, status_changed = new_role != row.role, bool(new_active) != bool(row.is_active)
            if (role_changed or status_changed) and user_id == actor.user_id:
                raise SelfModification()
            if row.role == RoleCode.ADMIN.value and row.is_active and (role_changed or not new_active):
                others = conn.execute(
                    select(U.id).join(Role.__table__, R.id == U.role_id)
                    .where(R.code == RoleCode.ADMIN.value, U.is_active.is_(True), U.id != user_id).with_for_update()
                ).all()  # fmt: skip
                if not others:
                    raise LastAdministrator()
            values: dict[str, Any] = {}
            reasons: list[str] = []
            if role_changed:
                values["role_id"] = conn.execute(select(R.id).where(R.code == new_role)).scalar_one()
                reasons.append(f"role:{row.role}>{new_role}")
            if status_changed:
                values["is_active"] = bool(new_active)
                reasons.append("activated" if new_active else "deactivated")
            if "full_name" in changes and changes["full_name"] is not None:
                name = _clean_name(changes["full_name"])
                if name != row.full_name:
                    values["full_name"] = name
                    reasons.append("name_changed")
            if not values:
                return self._get(conn, user_id)
            now = self._clock.now()
            conn.execute(update(User.__table__).where(U.id == user_id).values(**values, updated_at=now))
            self._audit.record_in(
                conn, AuditEventType.USER_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=actor.user_id,
                actor_role=actor.role, target_user_id=user_id, reason=",".join(reasons),
            )  # fmt: skip
            if role_changed or (status_changed and not new_active):
                reason = SessionRevokeReason.USER_INACTIVE if status_changed and not new_active else SessionRevokeReason.ADMIN_REVOKED
                revoked = conn.execute(
                    update(AuthSession.__table__).where(and_(S.user_id == user_id, S.revoked_at.is_(None)))
                    .values(revoked_at=now, revoked_reason=reason.value)
                ).rowcount  # fmt: skip
                self._audit.record_in(
                    conn, AuditEventType.SESSION_REVOKED, AuditOutcome.SUCCESS, request=request, actor_user_id=actor.user_id,
                    actor_role=actor.role, target_user_id=user_id, reason=f"{reason.value}:{revoked}",
                )  # fmt: skip
            return self._get(conn, user_id)
