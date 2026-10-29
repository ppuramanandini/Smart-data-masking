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
- **Task 03:** **privacy-protected, read-only business-data endpoints** for all six business tables, a shared
  protected-data service, deterministic sensitive-data detection and free-text sanitisation. See
  [Business-data endpoints](#business-data-endpoints-task-03).

There are still **no dashboard endpoints and no AI/LLM components**, and **the frontend pages still render bundled
mock data** (they do not call the new endpoints yet). With an empty `privacy_policy_rules` table every
business-data request is denied (403); see [Policies](#policies-default-deny-and-how-to-configure-them).

Target: Windows 11 · Python 3.12.5 · MySQL Community Server 8.0.40 · Node.js 22.6.0 · npm 10.8.2.
Task 01C was tested on Linux (MySQL 8.0.46) and then verified on Windows 11 with MySQL 8.0.40. Task 02 was
tested on Windows 11 with Python 3.12.5, MySQL 8.0.40, Node 22.6.0 and npm 10.8.2: `pytest --require-mysql`
**581 passed**. Task 03 was tested on the same Windows 11 setup; results are in `PROJECT_STATUS.md` §0.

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
python -m alembic upgrade head         # applies 0002 (auth, five roles), 0003 (privacy rules), 0004 (sanitize)
python -m alembic current              # expect: 0004 (head)
python -m alembic check                # expect: No new upgrade operations detected.
```

Migration **0004** (Task 03) is additive: `privacy_policy_rules.strategy` widens from VARCHAR(7) to VARCHAR(8)
and its CHECK constraint accepts the new strategy `sanitize`. No row is changed. Its downgrade refuses while any
rule uses `sanitize` (override: `-x allow_data_loss=true`, which deletes those rules).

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
| GET | `/api/v1/customers`, `/api/v1/customers/{id}` | `customers:read` + field policy | Task 03, see below |
| GET | `/api/v1/transactions`, `…/{id}` | `transactions:read` + field policy | |
| GET | `/api/v1/support-tickets`, `…/{id}` | `support_tickets:read` + field policy | support: own and unassigned tickets only |
| GET | `/api/v1/loans`, `…/{id}` | `loans:read` + field policy | loan officers: own and unassigned loans only |
| GET | `/api/v1/kyc-documents`, `…/{id}` | `kyc_documents:read` + field policy | |
| GET | `/api/v1/crm-notes`, `…/{id}` | `crm_notes:read` + field policy | |

Errors have the shape `{"detail": "...", "code": "..."}`. Every response carries `X-Request-ID`.
`/api/*` responses are `Cache-Control: no-store`. `/docs` is available outside production.

### Permissions (server-side, `app/auth/permissions.py`)

| Permission | admin | support | analyst | fraud | loan |
|---|:-:|:-:|:-:|:-:|:-:|
| `session:read` | ✓ | ✓ | ✓ | ✓ | ✓ |
| `overview:view` · `agents:view` | ✓ | | | | |
| `workspace:view` | | ✓ | ✓ | ✓ | ✓ |
| `audit:read` · `sessions:revoke` | ✓ | | | | |
| `customers:read` | ✓ | ✓ | ✓ | ✓ | ✓ |
| `transactions:read` | | ✓ | ✓ | ✓ | |
| `support_tickets:read` | | ✓ | | | |
| `loans:read` | | | ✓ | | ✓ |
| `kyc_documents:read` | ✓ | | | ✓ | ✓ |
| `crm_notes:read` | | ✓ | | | |

The role always comes from the database row of the session's user, never from the request. The data
permissions (Task 03) only open a dataset; **they grant no field**. Each field still needs an explicit
`allow` rule in `privacy_policy_rules`. No role has an export permission.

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

## Business-data endpoints (Task 03)

Every business-data response is produced by `app/services/protected_data.py` (`ProtectedDataService`). No
route queries the business tables directly (checked by review; a unit test asserts that exactly the 12 data routes use the service), and
another checks every data route for a session and its dataset permission.

**Per request:**
1. **Session.** No cookie, or an expired or revoked session: 401.
2. **Dataset permission** (`require_permission`): missing → 403 `forbidden`, audited as `access_denied`.
3. **Record scope** (`RESOURCES` in the service): a support agent sees tickets assigned to them or unassigned; a
   loan officer sees loans assigned to them or unassigned. Other permitted roles see every row. A row outside the
   scope gets the same 404 as a missing row, so ids cannot be probed.
4. **Field policy and masking** (`PrivacyEngine.protect_query`): the decision is made first, and the SQL `SELECT`
   then lists **only** the allowed columns. Each value is masked per its rule. Fields without an `allow` rule are
   left out of the JSON (not `null`). No allowed field at all → 403 `data_access_denied`.
5. **Audit**: one `data_access` event per request (actor, role, resource, operation, record id, outcome, reason,
   request id). Never values.

**Responses.** A list returns `{"items": [...], "fields": {"<field>": "<strategy>"}, "limit", "offset", "has_more"}`.
A single record returns `{"item": {...}, "fields": {...}}`. `fields` tells the client which values are masked.
Item schemas (`app/schemas/data.py`) are explicit allowlists that reject extra keys.

**Query parameters.** `limit` is 1–100 (default 25) and `offset` is 0–10 000. Each resource has a small set of
typed equality filters (`customers`: `segment`, `risk_level`; others: `customer_id`, `status` and a type
field). **Unknown parameters are rejected (422)**, so `?unmask=true`, `?role=admin` or `?fields=…` cannot change
anything. Filtering on a field requires that field to be visible **unmasked** to the caller, otherwise 403
`filter_not_permitted`. Looking up by id is treated as a filter on `id`. All values are bound parameters; no
SQL is built from request text. On these paths, validation errors return
`{"detail", "code": "invalid_request", "errors": [{loc, msg}]}` without the submitted values.

**Fail closed.** If the policy store fails, the policy is invalid, the database query fails or the audit write
fails, the response is 503 `data_unavailable` with no data. If masking one value fails, that value becomes
`[REDACTED]`. Error bodies are fixed strings; they never include SQL, driver messages or values.

**No** write, export, unmask or approval endpoint exists. `PrivacyOperation.EXPORT` is denied by the service
whatever the rules say.

### Free text: detection and `sanitize`

`app/privacy/detection.py` is a **deterministic baseline, not NER**. It finds:
- email addresses;
- phone numbers (`+` country code, or Indian 10-digit mobiles);
- card numbers (Luhn-validated);
- Aadhaar-format numbers (Verhoeff-validated, or a pattern match flagged for review);
- PAN-format values;
- other 9–19-digit account-like runs;
- `CUS-…` references.

Each finding has a category, offsets, a match type (`validated` or `pattern`), a confidence, a
`requires_review` flag and a placeholder. It never holds the matched value. Overlaps resolve deterministically
(longest span first, then validated before pattern), and Unicode digits, fullwidth forms, Unicode dashes and
zero-width characters are folded before matching.

It does **not** find names, addresses or dates of birth, and it does not cover every national format.

The strategy `sanitize` (allowed only on text fields) returns the text with every detected span replaced, for
example `[PHONE]` or `[EMAIL]`. Undetected personal data (such as a name in a note) stays visible, so use it
only where that residual risk is acceptable. Use `redact`, or no rule at all, otherwise.

Sanitising never changes the stored record. `scan_record()` reports which fields of a record hold personal data:
schema-classified columns always count, whatever their content, and text columns are also scanned. A trained NER
model can be added behind the `Detector` interface (`CompositeDetector`); none is bundled and no text is sent to
an external service.

### Policies: default deny and how to configure them

`privacy_policy_rules` is **empty after migration**, so every data request returns 403 until rules exist. Policy
administration (API and UI) is a later task. Until then, an administrator with database access adds rules, one
row per (role, resource, field, operation):

```sql
-- Example only: decide real rules with the data owner.
INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy, reveal_first, reveal_last, description)
VALUES ('support', 'customers', 'phone', 'read', 'allow', 'phone', NULL, 4, 'Support verifies callers by the last 4 digits');
```

The engine re-validates every rule on every request: an invalid rule makes the whole request fail closed (503),
and a role with rules for only some fields gets only those fields. Rules take effect on the next request; nothing
is cached. The role still needs the dataset permission in `app/auth/permissions.py`.

**Development demo policies** (synthetic data only, never production):

```powershell
python -m app.privacy.demo_policies --dry-run   # list what would be loaded
python -m app.privacy.demo_policies             # refuses with APP_ENV=production or a non-empty table
```

These are 152 `read` rules covering every field of each permitted (role, resource) pair, each labelled
`DEMO policy (Task 03)…`. They contain no export rule and never unmask account, card or document numbers or
notes; free text is `sanitize`d. To remove them, delete the rows whose `description` starts with `DEMO policy`.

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
│  ├─ api/routes/           health.py, auth.py, admin.py, data.py (Task 03 business-data reads)
│  ├─ db/                   base (naming convention, PII tags), session (engine, session scope)
│  ├─ models/               identity (Role, User), banking (6 tables), security (AuthSession, LoginAttempt, AuditEvent),
│  │                        privacy (PrivacyPolicyRule)
│  ├─ privacy/              Task 02: catalog, strategies, policy, repository, engine; Task 03: detection,
│  │                        demo_policies (development only)
│  ├─ services/             Task 03: protected_data (the only path from business tables to a response)
│  ├─ schemas/              response/request models
│  └─ seed/                 synthetic generator + insert-only loader + CLI
├─ alembic/versions/        0001 initial schema · 0002 auth & audit, five approved roles · 0003 privacy rules, data-access audit · 0004 sanitize strategy
└─ tests/                   unit tests + tests/mysql (integration, marker "mysql")
```
