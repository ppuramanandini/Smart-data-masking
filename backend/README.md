# NISHJAY backend (FastAPI + MySQL 8)

**Task 01C: authentication and authorization foundation.** This provides:
- configuration and MySQL connectivity, with SQLAlchemy models and Alembic migrations;
- a synthetic-data seed command and health endpoints;
- **Argon2id password hashing** and **server-side sessions in HttpOnly cookies**, with idle and absolute expiry;
- **CSRF protection**, **failed-login rate limiting** and **server-side permissions** for the five approved roles;
- a **security audit log**, and an **account CLI**;
- **Task 02:** a **deterministic privacy engine** (`app/privacy/`): role-aware, field-level, default-deny
  decisions and backend masking, with rules stored in MySQL (`privacy_policy_rules`). See
  [Privacy engine](#privacy-engine-task-02).

It still has **no dashboard or business-data endpoints and no AI/LLM components**. The privacy engine is
ready for those endpoints but **no route uses it yet**, so it does not protect any workflow today.
Authentication establishes *who* is calling and *which endpoints* they may call.

Target: Windows 11 · Python 3.12.5 · MySQL Community Server 8.0.40 · Node.js 22.6.0 · npm 10.8.2.
Task 01C was tested on Linux (MySQL 8.0.46) and then verified on Windows 11 with MySQL 8.0.40. Task 02 was
tested on Windows 11 with Python 3.12.5, MySQL 8.0.40, Node 22.6.0 and npm 10.8.2: `pytest --require-mysql`
**581 passed** (see `PROJECT_STATUS.md`).

---

## Windows setup

Run every command from the `backend` folder unless stated otherwise. Each step shows **PowerShell**
first, then **Command Prompt (CMD)** where the syntax differs.

### 1. One-time MySQL setup (skip if you did this in Task 01B)

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p
```

```sql
CREATE DATABASE nishjay_dev  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE nishjay_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'nishjay_app'@'localhost' IDENTIFIED BY '<choose-a-strong-password>';
GRANT ALL PRIVILEGES ON nishjay_dev.*  TO 'nishjay_app'@'localhost';
GRANT ALL PRIVILEGES ON nishjay_test.* TO 'nishjay_app'@'localhost';
```

- `nishjay_test` must stay **dedicated and empty of anything else**. The integration tests create and drop
  this project's tables in it, and refuse to run if it contains other tables.
- If you see `Access denied ... @'127.0.0.1'`, also create `'nishjay_app'@'127.0.0.1'` with the same password and grants.

### 2. Python virtual environment and dependencies

PowerShell:
```powershell
cd backend
python --version                       # expect Python 3.12.x
python -m venv .venv                   # skip if .venv already exists
.venv\Scripts\Activate.ps1             # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
python -m pip install -r requirements.txt
python -m pip check                    # expect: No broken requirements found.
```

CMD:
```bat
cd backend
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
```

Task 01C adds `argon2-cffi` (with `argon2-cffi-bindings`). Both have prebuilt Windows wheels, so no compiler is needed.

### 3. Configuration

```powershell
Copy-Item .env.example .env            # CMD: copy .env.example .env
notepad .env                           # replace both CHANGE_ME values with the nishjay_app password
```

`.env` is git-ignored and is never included in archives. The new authentication settings in `.env.example`
are commented out and have safe defaults; leave them unless you need to change them.

### 4. Back up, then migrate (IMPORTANT when upgrading from Task 01B)

MySQL commits each schema change immediately, so a failed migration cannot be rolled back automatically.
**Take a backup first.** Use `--result-file`; PowerShell's `>` would write the dump in UTF-16.

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysqldump.exe" -u root -p --single-transaction --result-file=nishjay_dev_backup.sql nishjay_dev
```

Then:

```powershell
python -m alembic upgrade head         # applies 0002 (auth tables, five approved roles) and 0003 (privacy rules)
python -m alembic current              # expect: 0003 (head)
python -m alembic check                # expect: No new upgrade operations detected.
```

Migration **0003** (Task 02) is additive: it creates the empty `privacy_policy_rules` table and adds three
nullable columns (`resource`, `operation`, `record_id`) and the `data_access` event type to `audit_events`.
No existing row is changed. No policy rules are inserted, so the privacy engine denies every field until
rules are added. Its downgrade refuses while rules or `data_access` audit events exist (override:
`-x allow_data_loss=true`, which deletes them).

Migration **0002** makes these changes:
- It creates `auth_sessions`, `login_attempts` and `audit_events`.
- It retires the prototype roles `compliance` and `dba`:
  - If any user holding them **has a password**, the migration stops and changes nothing.
  - Users holding them **without** a password are removed. These are seeded placeholders that could never sign in; with the Task 01B seed that means `compliance@`, `compliance2@` and `dba@nishjay.demo`. Business rows that referenced them keep their data, and their staff reference becomes empty (`ON DELETE SET NULL`).
- It inserts any missing approved role rows (admin, support, analyst, fraud, loan).

To restore the backup if something goes wrong:
`& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p nishjay_dev -e "source nishjay_dev_backup.sql"`

### 5. Create the first administrator

```powershell
python -m app.cli create-admin --email you@yourbank.example --name "Your Name"
```

You are prompted twice for the password, with input hidden.
- Rules: at least 12 characters, not your email address, not repetitive.
- The password is never printed, logged or stored. Only its Argon2id hash is stored.
- There is no default administrator and no built-in password.

Other account commands:

```powershell
python -m app.cli create-user --email agent@yourbank.example --name "Agent Name" --role support
#   --role is one of: admin, support, analyst, fraud, loan
python -m app.cli set-password --email agent@yourbank.example      # also signs that user out everywhere
```

Seeded staff (for example `support@nishjay.demo`) have **no password** and cannot sign in until you run
`set-password` for them.

For automation only, `--password-stdin` reads one line from standard input. Prefer the hidden prompt:
anything you pipe in may end up in your shell history. If the prompt misbehaves in Git Bash, use
PowerShell or CMD.

### 6. Synthetic data (optional; separate from migrations)

```powershell
python -m app.seed --dry-run
python -m app.seed
```

Run it after `create-admin` if you like: existing users are never modified. Since Task 01C the seed creates
staff only for the five approved roles and no longer inserts roles (the migration does). It still refuses
when business tables already contain data.

### 7. Tests

```powershell
python -m pytest --require-mysql       # all backend tests, FAILS if the MySQL test DB is not configured
python -m pytest -m "not mysql"        # unit tests only (no database)
```

### 8. Run backend + frontend together (two terminals)

Terminal 1 (backend):
```powershell
cd backend; .venv\Scripts\Activate.ps1
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 (frontend, project root):
```powershell
npm ci
npm run dev                            # open http://localhost:5173
```

The browser talks only to `http://localhost:5173`. Vite forwards `/api/...` to the backend at
`http://127.0.0.1:8000` (see `vite.config.ts`), so the session cookie is first-party and CORS is not involved.
If your backend runs elsewhere, set `NISHJAY_API_URL` before `npm run dev`:
- PowerShell: `$env:NISHJAY_API_URL="http://127.0.0.1:8001"`
- CMD: `set NISHJAY_API_URL=http://127.0.0.1:8001`

### Troubleshooting

| Symptom | Likely cause |
|---|---|
| Login page says "Cannot reach the NISHJAY server" | Backend not running on 127.0.0.1:8000, or `NISHJAY_API_URL` points elsewhere |
| "That email and password do not match an active account." | Wrong password, unknown email, account without a password (seeded staff) or deactivated. All look the same on purpose; the specific reason is in the admin audit log |
| "Too many failed attempts" | 5 failures for that email (or 20 from your IP) within 15 minutes. Wait for the time shown, or ask an admin to `set-password` |
| "Your session expired" | 30 minutes without activity, or 8 hours since sign-in |
| `alembic upgrade` stops with "Refusing to retire the 'compliance'/'dba' roles" | A user with a retired role has a password. Move them to an approved role, then run the migration again |
| `/health/db` → `unreachable` | MySQL service stopped (`Get-Service MySQL80`), wrong password or host in `.env` |

---

## API endpoints

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/health` | public | Liveness check |
| GET | `/health/db` | public | Readiness check (`SELECT VERSION()`); 503 when not usable |
| POST | `/api/v1/auth/login` | public, Origin-checked | Body `{"email","password"}` only (any extra field such as `role` → 422). 200 sets the session cookie and returns the user, permissions and CSRF token. 401 generic. 429 + `Retry-After` when rate limited |
| GET | `/api/v1/auth/session` | `session:read` (all roles) | Current user, role, permissions, CSRF token, expiry times |
| POST | `/api/v1/auth/logout` | session + CSRF | Revokes the session server-side and clears the cookie (204). Without a valid session it just clears the cookie |
| GET | `/api/v1/admin/audit-events` | `audit:read` (admin) | Newest first; `limit` (1–200), `before_id`, `event_type` |
| POST | `/api/v1/admin/users/{id}/revoke-sessions` | `sessions:revoke` (admin) + CSRF | Ends all active sessions of a user |

Errors have the shape `{"detail": "...", "code": "..."}`. Every response carries `X-Request-ID`.
`/api/*` responses are `Cache-Control: no-store`. `/docs` is available outside production.

### Permissions (server-side, `app/auth/permissions.py`)

| Permission | admin | support | analyst | fraud | loan |
|---|:-:|:-:|:-:|:-:|:-:|
| `session:read` | ✓ | ✓ | ✓ | ✓ | ✓ |
| `overview:view` · `agents:view` | ✓ | | | | |
| `workspace:view` | | ✓ | ✓ | ✓ | ✓ |
| `audit:read` · `sessions:revoke` | ✓ | | | | |

The role always comes from the database row of the session's user, never from the request. The four
non-admin roles have identical *server* permissions today because no role-specific endpoints exist yet;
module permissions will be added with those endpoints.

---

## Privacy engine (Task 02)

`app/privacy/` decides, for each field of a business record, whether the caller may receive it and in what
form. It is a security boundary, not a formatting helper, and it is independent of any AI output.

| Module | Role |
|---|---|
| `catalog.py` | Resources (`customers`, `transactions`, `support_tickets`, `loans`, `kyc_documents`, `crm_notes`) and their fields, each with a kind that limits the allowed strategies. Sensitivity comes from the column's PII tag |
| `strategies.py` | Pure masking functions: `none`, `full`, `partial`, `email`, `phone`, `account`, `name`, `redact` |
| `policy.py` | `PolicyRule` (strict validation) and conflict resolution |
| `repository.py` | `SqlPolicyRepository` (table `privacy_policy_rules`, read-only) and `StaticPolicyRepository` (tests only; not durable) |
| `engine.py` | `PrivacyEngine.evaluate` (decision only), `protect` / `protect_many` (decision → masking → one `data_access` audit event) |

**Usage in a future endpoint** (after `require_permission(...)`):
```python
result = privacy.protect(Principal.from_session(ctx), AccessRequest(resource="customers", operation="read"),
                         row, record_id=row["id"], http_request=request)
```

**Inputs.** The role comes only from the session (the user's database role). `AccessRequest` holds only
the resource, operation, fields and optional per-field *views*, and rejects any other key (`role`,
`user_id`, `unmask`, ...). A requested view may only be **more** restrictive (`full`/`redact`). Asking for
`none` where the policy masks the field denies that field (`unmask_not_permitted`).

**Default deny.** Each of these denies: unknown or retired role; an operation other than `read`/`export`;
an unknown resource or field; no rules for the role, resource and operation; no rule for a field; any
invalid rule in the matching set (the whole request is denied, `invalid_policy`); the policy store being
unreachable (`policy_unavailable`); any unexpected error (`evaluation_error`). Denied fields are **left out**
of the output. A `read` rule never grants `export`.

**Rule validation.** A rule must name one of the five roles, a catalog resource and field, `read` or
`export`, and `allow` with a strategy or `deny` with none. The strategy must suit the field's kind (no
`partial` on free-text notes, no `email` on a phone field). Reveal counts must fit the strategy:
`partial` 1–4 characters in total, `email` ≤1, `phone`/`account` ≤4 final characters, `name` 1–2 per word.
Unmasked (`none`) **export** of any field classified as personal data is rejected. MySQL CHECK constraints
and a unique key on (role, resource, field, operation) enforce the structural rules again in the database.

**Conflicts** (only possible from non-database sources): any `deny` wins; identical `allow` rules collapse;
differing `allow` rules become `redact` if any of them redacts, otherwise `full`.

**Masking behaviour.** Output is deterministic, and masks have a fixed length. Malformed, empty or too-short
values produce `••••••`, never the original. An unsupported value type produces `[REDACTED]` and the audit
reason `masking_failed`. Unicode is NFC-normalised, and values with control characters are fully masked.
`None` stays `None`, except under `full`/`redact`. Masking is **not** encryption, tokenisation or
anonymisation.

**Audit.** Every `protect` call writes one `data_access` event to `audit_events`: actor id and role,
resource, operation, record id, outcome (`success`/`denied`/`failure`), reason code and request id.
**Never field values.** If the audit write fails, no data is returned.

**No rules exist by default.** No endpoint edits rules; policy administration belongs to the Admin
Dashboard task. Until then, every role is denied every field.

---

## Layout

```
backend/
├─ app/
│  ├─ main.py               create_app(): middleware, CORS, error handlers, routers
│  ├─ cli.py                python -m app.cli  (create-admin, create-user, set-password)
│  ├─ core/                 config (Settings), clock, errors (ApiError), middleware (request id, headers)
│  ├─ auth/                 passwords (Argon2id), permissions, tokens, service (login/sessions/rate limit),
│  │                        dependencies (current_session, require_permission, require_csrf), audit writer
│  ├─ api/routes/           health.py, auth.py, admin.py
│  ├─ db/                   base (naming convention, PII tags), session (engine, session scope)
│  ├─ models/               identity (Role, User), banking (6 tables), security (AuthSession, LoginAttempt, AuditEvent),
│  │                        privacy (PrivacyPolicyRule)
│  ├─ privacy/              Task 02: catalog, strategies, policy, repository, engine
│  ├─ schemas/              response/request models
│  └─ seed/                 synthetic generator + insert-only loader + CLI
├─ alembic/versions/        0001 initial schema · 0002 auth & audit, five approved roles · 0003 privacy rules, data-access audit
└─ tests/                   unit tests + tests/mysql (integration, marker "mysql")
```
