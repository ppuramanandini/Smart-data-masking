# NISHJAY — Project Status

_Last updated: 2026-10-28 · Task 01B (FastAPI + MySQL backend foundation)_

| Part | State |
|---|---|
| Frontend (React 18 + TS + Vite + React Router) | Demo UI. Auth, data, agent and assistant are **simulated in the browser**. Unchanged since the original ZIP. |
| Backend (`backend/`, FastAPI + SQLAlchemy 2.1 + Alembic + PyMySQL) | **Foundation only**: config, MySQL connectivity, schema, migrations, seed command, health endpoints. |
| Database | MySQL 8. Schema revision `0001` (8 tables). Synthetic data via a separate seed command. |
| Frontend ↔ backend | **Not connected.** The frontend does not call the API yet. |

> **Nothing here is production security.** Having a backend scaffold does not make authentication,
> authorization or masking secure. None of the three is implemented on the server yet (see §6).

---

## 1. Verification record

| Check | Where | Result |
|---|---|---|
| Frontend `npm ci` / `npm test` / `npm run typecheck` / `npm run build` | **Your Windows 11** (Node 22.6.0, npm 10.8.2), reported by you after Task 01A | Pass · 55/55 |
| Same four frontend checks, re-run after Task 01B | Linux x64, Node 22.6.0, npm 10.8.2 | Pass · 55/55 · bundle hashes unchanged (`index-C2eBf2ew.js`, `index-BA5HJO38.css`) |
| Backend `pip install -r requirements.txt` + `pip check` | Linux, **Python 3.12.5**, fresh venv | Pass |
| Windows wheel availability for every pinned package (cp312 / win_amd64) | `pip download --platform win_amd64` | All 33 available as wheels; no compiler needed |
| Backend `pytest --require-mysql` | Linux, Python 3.12.5, **MySQL 8.0.46** (Ubuntu build) | **91 passed** (70 unit + 21 MySQL integration), with config from `backend/.env` **and** separately from environment variables only |
| Backend `pytest -m "not mysql"` with a hostile shell (`DATABASE_URL=postgresql://…`, `APP_ENV=production`, `CORS_ORIGINS=*`) | same | 70 passed. Unit tests ignore the shell environment |
| Backend `pytest` with no MySQL configured | same | 70 passed, 21 MySQL tests **skipped with banner "MySQL INTEGRATION TESTS NOT RUN"** |
| Archive check: extract the ZIP into an empty folder, fresh venv (stock pip 24.2), install, test | same | See the Task 01B report. This step found and fixed a test-isolation bug (config from env vars) |
| `alembic upgrade head` → `check` → `downgrade base` → `upgrade head` | MySQL 8.0.46 dev database | Pass; `check` reports no drift |
| `python -m app.seed` on the dev database | MySQL 8.0.46 | 2,266 rows written; second run refused (exit 3) |
| Live server via the documented `uvicorn` command + `curl` | Linux | `/health` 200, `/health/db` 200, CORS allowed for `http://localhost:5173`, rejected (400) for others; no credentials in the log |
| **Backend on Windows 11 / MySQL 8.0.40** | — | **NOT yet verified.** MySQL 8.0.40 itself could not be downloaded here (the official MySQL download site was blocked), so 8.0.46 from the same 8.0 series was used. Follow `backend/README.md` and record the result here. |

---

## 2. How to run

### Frontend (project root)
Node **22.6.0+**, npm **10.8.2+** (`package.json → engines`, `.nvmrc`).

```powershell
npm ci; npm test; npm run typecheck; npm run build
npm run dev          # http://localhost:5173
```

### Backend (Windows PowerShell, from `backend/`)
Full step-by-step instructions, including the one-time MySQL user and database setup and troubleshooting, are in
**`backend/README.md`**. Short version:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
python -m pip install -r requirements.txt
Copy-Item .env.example .env; notepad .env       # replace CHANGE_ME (2×)
python -m alembic upgrade head
python -m app.seed
python -m pytest --require-mysql
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

---

## 3. Backend files created (Task 01B)

| Path | Purpose |
|---|---|
| `backend/app/main.py` | `create_app()` factory (no import-time side effects); narrow CORS; docs disabled in production |
| `backend/app/core/config.py` | `Settings` from env / `backend/.env`; validates MySQL URL, `_test` suffix, CORS origins; secrets as `SecretStr`; errors never echo input |
| `backend/app/db/base.py` | Declarative base, constraint naming convention, InnoDB/utf8mb4 table args, PII classification helper, VARCHAR+CHECK enum helper, timestamp mixin |
| `backend/app/db/session.py` | Lazy engine (`pool_pre_ping`, `hide_parameters`, UTC session time zone), `session_scope` (rollback + close), connectivity check that returns an error *class* only |
| `backend/app/api/deps.py`, `api/routes/health.py`, `schemas/health.py` | Dependencies (`get_db`), health routes, response models |
| `backend/app/models/{enums,identity,banking}.py` | 8 ORM models (see §5) |
| `backend/app/seed/{synthetic,loader,__main__}.py` | Deterministic synthetic generator, insert-only loader, CLI |
| `backend/alembic.ini`, `alembic/env.py`, `alembic/script.py.mako` | Alembic config. URL comes from settings, never from the ini file; offline `--sql` mode needs no DB |
| `backend/alembic/versions/20261028_0001_initial_schema.py` | Initial migration (autogenerated, then hand-reviewed) |
| `backend/tests/…` (8 test modules) | Unit tests + `tests/mysql/` integration tests |
| `backend/requirements.in`, `requirements.txt` | Direct pins and the full pinned set |
| `backend/.env.example`, `backend/pytest.ini`, `backend/README.md` | Placeholder config, test config, Windows instructions |
| `.gitignore` (root) | Extended with Python/tooling caches |

No frontend file was modified.

---

## 4. Pinned dependencies

Python **3.12** (verified with 3.12.5). The rule: the newest release that was **at least 2 weeks old** on 2026-10-28.
Generated with `uv pip compile requirements.in --universal --python-version 3.12 --exclude-newer 2026-10-14`.

| Direct | Version | | Direct | Version |
|---|---|---|---|---|
| fastapi | 0.143.0 | | SQLAlchemy | 2.1.4 |
| uvicorn | 0.54.0 | | alembic | 1.20.0 |
| pydantic | 2.14.1 | | PyMySQL | 1.2.3 |
| pydantic-settings | 2.15.0 | | cryptography | 50.0.2 (needed for MySQL 8 `caching_sha2_password`) |
| python-dotenv | 1.2.4 | | pytest | 9.1.1 |
| httpx | 0.28.1 (TestClient) | | | |

`requirements.txt` also pins all 22 indirect dependencies (33 packages in total) (starlette 1.8.0, pydantic-core 2.50.1, …;
`colorama` is Windows-only).

---

## 5. Database and migrations

**Engine and settings:** InnoDB, `utf8mb4` / `utf8mb4_0900_ai_ci`, timestamps stored in UTC (each connection sets `time_zone='+00:00'`).

| Table | Key points |
|---|---|
| `roles` | 7 codes matching frontend role ids (admin, support, analyst, fraud, loan, compliance, dba) |
| `users` | staff; `email` unique; FK → roles; `password_hash` **NULL for every user (nobody can log in)** |
| `customers` | `customer_ref` unique; name/phone/email/account/card/balance tagged as PII; email and account deliberately **not** unique (duplicate test record `CUS-1007-T`) |
| `transactions` | amount `> 0` CHECK; channel/type/status enums; index (customer_id, occurred_at) |
| `support_tickets` | status/priority enums; optional assigned support user |
| `loans` | CHECKs on principal, interest 0–60 %, term 1–480 months, credit score 300–900 |
| `kyc_documents` | Aadhaar/PAN/passport/voter ID/driving licence types; document number tagged High PII |
| `crm_notes` | free text that may contain unstructured PII (classified High) |

- Customer foreign keys use `ON DELETE RESTRICT`, so customers with history cannot be deleted by accident. Staff foreign keys use `ON DELETE SET NULL`.
- There are 18 CHECK constraints in total, each named `ck_<table>_<column>`. MySQL requires CHECK constraint names to be unique across the whole database. Autogenerate produced duplicate bare names (`status`), and I fixed those by hand. A test guards against this coming back.
- Enums are stored as `VARCHAR` with a CHECK constraint, not native `ENUM`. They are validated both in Python (SQLAlchemy) and by MySQL (tested with raw SQL, error 3819).
- PII columns are classified only (`Column.info['pii']` + `COMMENT 'PII:<level>'`). **They are stored in plain text, with no encryption or masking at the database layer.**

**Migration status:** a single linear head, `0001`. It has been applied, checked for drift and round-tripped on MySQL 8.0.46. `downgrade` **refuses when any table holds data** unless `-x allow_data_loss=true` is passed. It drops tables without dropping their indexes first (MySQL error 1553 otherwise).

**Deferred deliberately: policy, audit-log and two-key approval tables.** Their designs still depend on decisions not yet made: field-level policy versioning, append-only enforcement through DB privileges or triggers, and approval state rules (two distinct approvers, a timer that starts after the second approval). They will be added once those are agreed.

**Seed data:** `python -m app.seed` is separate from migrations, deterministic, insert-only and uses a single transaction. The defaults give 7 roles, 12 users, 150 customers (the first 8 identical to the frontend mock), 1,487 transactions, 130 tickets, 62 loans, 273 KYC documents and 145 CRM notes. Safety features of the generated identifiers:
- `example.test` email addresses.
- Card numbers with the `400000` test prefix.
- Aadhaar-format numbers that deliberately **fail** the Verhoeff checksum.
- PAN-format values with an invalid 4th character, `Z`.
- Phone numbers are random and not checked against real allocations, so never use them for contact.

---

## 6. API endpoints

| Method | Path | Behaviour |
|---|---|---|
| GET | `/health` | Liveness check, `200 {"status":"ok","service","version","environment"}`. Never touches the DB. |
| GET | `/health/db` | Readiness check (`SELECT VERSION()`). `200 {"database":"ok", server_version, latency_ms}`, or `503` with `"unreachable"` / `"not_configured"` and the error **class name only**. Never returns the URL, user, host or driver message. The version and error type are hidden when `APP_ENV=production`. |
| GET | `/docs`, `/openapi.json` | Development only (`404` in production) |

**CORS:**
- Allowed origins: only those listed in `CORS_ORIGINS` (default `http://localhost:5173`, `http://127.0.0.1:5173`). Wildcards and malformed origins are rejected when settings load.
- Credentials are allowed for those origins.
- Allowed methods are GET/POST/PUT/PATCH/DELETE/OPTIONS, and headers are limited to `Authorization`, `Content-Type` and `X-Requested-With`.

There are **no business, dashboard or auth endpoints**.

---

## 7. Tests

| Suite | Command | Result here |
|---|---|---|
| Frontend (Vitest + RTL) | `npm test` | 55/55 |
| Backend unit (no DB) | `python -m pytest -m "not mysql"` | 70/70 |
| Backend MySQL integration | `python -m pytest --require-mysql` | 21/21 (+70 unit = 91) |

**Backend unit tests cover:**
- Config validation: the MySQL-only driver, a database name is required, the `_test` suffix and separate test DB, production rules, CORS rules, and that secrets never appear in `repr`, JSON or error messages.
- `/health` and `/health/db` (not configured, and unreachable without leaking anything).
- CORS behaviour.
- Lazy engine creation and engine options.
- Session rollback and close.
- Model metadata and MySQL DDL, including CHECK-name uniqueness.
- Offline Alembic SQL for upgrade and downgrade.
- Determinism and safety of the seed generator.

**MySQL tests cover:**
- Migrated tables, engine and collation, and the count of CHECKs and foreign keys.
- `alembic check` reports no drift.
- CHECKs enforced by MySQL itself; foreign keys and unique constraints enforced.
- The downgrade guard.
- A downgrade/upgrade round-trip.
- `/health/db` against a real database, and with a wrong password.
- The `get_db` dependency, rollback on error, and the UTC session time zone.
- The seed: persists and reads back correctly; refuses unmigrated databases, a second run, and production; the CLI end-to-end; the password never appears in output.

**Safety rules for the integration tests:**
- They use only `TEST_DATABASE_URL`, whose name must end in `_test`.
- They refuse a database containing tables this project didn't create.
- They leave the test database empty when they finish.

---

## 8. Known security problems

| ID | Problem | Status after 01B |
|---|---|---|
| S-1 | Demo passwords hard-coded in frontend bundle and login page | **Open** (frontend unchanged by design) |
| S-2 | Session is an unsigned role id in `sessionStorage`; any role can be self-granted | **Open** |
| S-3 | Authorization is client-side only | **Open.** The backend has no auth or authorization yet |
| S-4 | Raw synthetic records ship in the frontend bundle; masking happens in the browser | **Open** |
| S-5 | Frontend "hash"/"token" uses unsalted FNV-1a | **Open** |
| S-6 | No session expiry, rate limiting or CSRF protection | **Open** |
| S-7 | `npm audit`: 1 high + 3 moderate advisories (dev server, react-router); fixes need major upgrades | **Open** |
| S-8 | No security headers or CSP | **Open** |
| S-9 | **New:** PII columns in MySQL are plain text (no encryption at rest, no column-level protection) | Open. Synthetic data only |
| S-10 | **New:** `nishjay_app` has `ALL PRIVILEGES` on the dev/test databases (needed for migrations) | Open. Split into separate migration and runtime accounts with least privilege later |
| S-11 | **New:** API has no authentication; `/health/db` is public | Acceptable for local dev only; bind to `127.0.0.1` as documented |
| S-12 | **New:** the dev MySQL connection is not TLS | Local-only. Require TLS for any non-local database |

No real credentials exist in the repository or archive. `backend/.env` is git-ignored and excluded.

---

## 9. Known functional limitations

| ID | Limitation |
|---|---|
| F-1, F-2 | Frontend `maskValue` edge cases (repeated spaces, email without `@`). Tracked by `it.fails` tests |
| F-3 | `roleById()` typing claims a role is always returned |
| F-4 | Admin can open `/workspace` by URL |
| F-5 | Fixed demo audit IDs; static "Policy engine online" |
| F-6 | Single 795 KB JS chunk |
| F-7 | Recharts 2.x is end-of-life; React Router prints v7 future-flag warnings |
| F-8 | `MotionConfig` is wrapped twice |
| F-9 | Fonts load from Google Fonts |
| F-10 | Dashboards at phone width have not been checked |
| F-11 | **New:** frontend still uses `src/data/mock.ts`; nothing reads the MySQL data yet |
| F-12 | **New:** Starlette 1.8 deprecates `httpx` for `TestClient` in favour of `httpx2`. All `httpx2` releases were under 2 weeks old, so it wasn't adopted; the warning is filtered in `pytest.ini` |
| F-13 | **New:** policy, audit-log and approval tables are deferred (see §5) |
| F-14 | **New:** `updated_at` relies on MySQL `ON UPDATE CURRENT_TIMESTAMP`; `created_at`/`updated_at` assume the connection's UTC time zone |

---

## 10. Frontend test notes (from Task 01A)

The test setup (`src/test/setup.ts`) stubs `matchMedia` (to report reduced motion), `ResizeObserver`, `scrollIntoView` and `scrollTo` for jsdom.
Expected stderr during frontend tests: Recharts "width(0) and height(0)" and React Router future-flag
notices. Neither is a failure.
