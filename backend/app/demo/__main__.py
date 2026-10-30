"""Operator commands for the integrated BFSI demo (Task 07). Run from ``backend/``.

    python -m app.demo plan                                        # preview data + policies; writes nothing
    python -m app.demo seed     --actor-email admin@your.bank      # preview; add --yes to insert missing demo rows
    python -m app.demo policies --actor-email admin@your.bank      # preview; add --yes to create missing demo rules
    python -m app.demo ai-check                                    # ONE synthetic request through the privacy gateway

The target database is the one in ``DATABASE_URL`` (its name is printed first). Nothing is written without ``--yes``.
``seed`` and ``policies`` only ever INSERT what is missing: no update, no delete, no user or role change, and they are
refused when ``APP_ENV=production``. Every write is audited under the named (active) administrator.
``ai-check`` sends one fixed synthetic prompt, prints the stage results and never prints the API key.

Exit codes: 0 ok · 2 refused / needs --yes · 3 unknown administrator · 4 schema not migrated · 5 database error
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.core.config import Settings
from app.db.session import build_engine
from app.demo import loader, policies
from app.models.identity import Role, User
from app.services.policy_admin import PolicyAdminService

AI_CHECK_PROMPT = ("Synthetic test only: customer Asha Verma called about card 4000 0012 3456 7899 and phone +91 90000 12345. "
                   "In one sentence, explain why card numbers are masked in banking support tools.")  # fmt: skip


def _admin_id(engine, email: str) -> int | None:  # noqa: ANN001
    with engine.connect() as conn:
        row = conn.execute(
            select(User.id).join(Role, Role.id == User.role_id).where(User.email == email.strip().lower(), Role.code == "admin", User.is_active.is_(True))
        ).first()
    return row.id if row else None


def _print_data_plan(p: dict) -> None:
    print(f"Synthetic BFSI demo data -> database '{p['database']}'")
    print(f"  {'table':<16} {'generated':>9} {'present':>8} {'to insert':>9}")
    for t in p["tables"]:
        print(f"  {t.table:<16} {t.generated:>9} {t.existing:>8} {t.to_insert:>9}")
    print(f"  existing active staff referenced: support agents {p['staff']['support']}, loan officers {p['staff']['loan']}, "
          f"administrators {p['staff']['admin']} (no user is ever created)")  # fmt: skip


def _print_policy_plan(p: dict) -> None:
    print(f"BFSI demo policy matrix: {p['total']} rules; {len(p['create'])} to create, {p['already_same']} already present, "
          f"{len(p['kept_different'])} present with different settings (kept unchanged)")  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.demo", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="preview data and policies (writes nothing)")
    for name in ("seed", "policies"):
        s = sub.add_parser(name)
        s.add_argument("--actor-email", required=True, help="an active administrator; the change is audited under this account")
        s.add_argument("--yes", action="store_true", help="actually write (otherwise only the preview is shown)")
    sub.add_parser("ai-check", help="send ONE synthetic prompt through the privacy gateway to the configured model")
    args = ap.parse_args(argv)

    settings = Settings()
    if args.cmd == "ai-check":
        from app.services.ai_gateway import AiGateway, GroqClient

        if settings.groq_api_key is None:
            print("GROQ_API_KEY is not set: the assistant runs without an external model (nothing is sent). Set it in backend/.env.")
            return 2
        gw = AiGateway(lambda: None, None, Clock(), None, GroqClient(settings))  # type: ignore[arg-type]
        out = gw.diagnose(AI_CHECK_PROMPT)
        print(f"model: {settings.groq_model} | status: {out['status']}")
        for s in out["stages"]:
            print(f"  {s['label']:<28} {s['status']:<8} {s['detail']}")
        print(f"sanitised prompt sent: {out['sanitized_prompt']}")
        if out["status"] == "completed":
            print(f"model output (restored for review): {out['output']}")
        return 0 if out["status"] == "completed" else 2

    if settings.database_url is None:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return 2
    engine = build_engine(settings.database_url.get_secret_value(), settings, null_pool=True)
    try:
        if args.cmd == "plan":
            _print_data_plan(loader.plan(engine))
            _print_policy_plan(policies.plan(engine))
            return 0
        actor = _admin_id(engine, args.actor_email)
        if actor is None:
            print("--actor-email must name an active administrator.", file=sys.stderr)
            return 3
        audit = AuditWriter(lambda: engine, Clock())
        if args.cmd == "seed":
            _print_data_plan(loader.plan(engine))
            if not args.yes:
                print("Preview only: nothing was written. Re-run with --yes to insert the rows listed under 'to insert'.")
                return 2
            done = loader.apply(engine, settings, audit, actor_email=args.actor_email, confirm=True)
            print("Inserted: " + ", ".join(f"{k} {v}" for k, v in done.items()))
            return 0
        p = policies.plan(engine)
        _print_policy_plan(p)
        if not args.yes:
            print("Preview only: nothing was written. Re-run with --yes to create the missing rules.")
            return 2
        if settings.app_env == "production":
            print("Refusing to create demo policies when APP_ENV=production.", file=sys.stderr)
            return 2
        n = policies.apply(engine, PolicyAdminService(lambda: engine, audit, Clock()), actor_id=actor, confirm=True)
        print(f"Created {n} rule(s). Existing rules were not changed.")
        return 0
    except loader.DemoRefused as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    except SQLAlchemyError as exc:
        print(f"Database error ({type(exc).__name__}). Nothing else was changed.", file=sys.stderr)
        return 5
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
