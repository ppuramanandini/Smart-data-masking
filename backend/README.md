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
- **Task 04:** the **Admin backend**: a dataset registry with secure two-phase CSV upload and import, PII
  scan summaries, privacy-policy administration, staff account administration, and overview / activity /
  health / audit APIs. See [Admin backend](#admin-backend-task-04).

There are still **no AI/LLM components**, and **the frontend pages still render bundled mock data**: they do
not call the Admin or business-data endpoints yet (wiring the Admin UI is the next task). With an empty
`privacy_policy_rules` table every business-data request is denied (403); see
[Policies](#policies-default-deny-and-how-to-configure-them).

Target: Windows 11 · Python 3.12.5 · MySQL Community Server 8.0.40 · Node.js 22.6.0 · npm 10.8.2.
Task 01C was tested on Linux (MySQL 8.0.46) and then verified on Windows 11 with MySQL 8.0.40. Task 02 was
tested on Windows 11 with Python 3.12.5, MySQL 8.0.40, Node 22.6.0 and npm 10.8.2: `pytest --require-mysql`
**581 passed**. Task 03 was tested on the same Windows 11 setup; results are in `PROJECT_STATUS.md` §0.2. Task 04 results: Prompt 1 in §0.1, Prompt 2 in §0.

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
python -m alembic upgrade head         # applies 0002 (auth, five roles), 0003 (privacy rules), 0004 (sanitize), 0005 (datasets)
python -m alembic current              # expect: 0005 (head)
python -m alembic check                # expect: No new upgrade operations detected.
```

Migration **0005** (Task 04) is additive: it creates the empty `datasets`, `dataset_pii_findings` and
`dataset_staging_rows` tables and adds five admin event types to the `audit_events` CHECK constraint. No
existing row is changed. Its downgrade refuses while `datasets` holds rows or the new audit events exist
(override: `-x allow_data_loss=true`, which deletes those audit events and drops the three tables; rows
already imported into the business tables are not touched).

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
| GET | `/api/v1/admin/audit-events` | `audit:read` (admin) | Newest first; `limit` (1–200), `before_id`, filters (Task 04, see below) |
| POST | `/api/v1/admin/users/{id}/revoke-sessions` | `sessions:revoke` (admin) + CSRF | Ends all active sessions of a user |
| | `/api/v1/admin/…` (Task 04) | admin-only + CSRF on writes | Datasets, policies, users, overview, activity, health, access requests: [Admin backend](#admin-backend-task-04) |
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
| `workspace:view` | | | | ✓ | ✓ |
| `support:work` (Task 05) | | ✓ | | | |
| `analyst:work` · `analyst:query` · `analyst:export` · `analyst:save_queries` (Task 06) | | | ✓ | | |
| `audit:read` · `sessions:revoke` | ✓ | | | | |
| `datasets:manage` · `policies:manage` · `users:manage` (Task 04) | ✓ | | | | |
| `support_tasks:manage` · `access_requests:approve` (Task 05) | ✓ | | | | |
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

## Admin backend (Task 04)

Every route below is under `/api/v1/admin`, needs a session with an **administrator-only** permission, and
(for POST/PATCH) the `X-CSRF-Token` header and a trusted `Origin`. Query and body models reject unknown
members (422); 422 bodies list locations and codes only and **never echo submitted values** (passwords
included). Errors: `{"detail", "code"}`, plus `errors` (row/column/code or loc/code) and `ref_id` (the
dataset or rule a request refers to) where relevant. A database outage is 503 and changes nothing.

### Datasets: two-phase CSV upload and import (`datasets:manage`)

| Method | Path | Result |
|---|---|---|
| GET | `/datasets/import-format` | Target tables, importable columns (type, required, length, choices, foreign key, unique, PII class, `allowed_roles` for staff columns), size and row limits |
| POST | `/datasets?resource=&display_name=[&filename=]` | Body: the raw file, `Content-Type: text/csv` (UTF-8). **201** `{dataset, preview}` when valid; **422** `validation_failed` + `ref_id` + `errors` when not; 409 `duplicate_upload` + `ref_id`; 413; 415 |
| GET | `/datasets?q=&status=&resource=&pii_scan_status=&limit=&offset=` | Page of datasets, newest first. `q`: display-name or file-name substring (wildcards literal; Prompt 2) |
| GET | `/pii-findings?resource=&dataset_id=&category=&requires_review=&limit=&offset=` | PII scan summary rows of all datasets with dataset name, status and scan time. Counts only (Prompt 2) |
| GET | `/datasets/{id}` | Metadata, validation problems, PII scan summary (counts only) |
| GET | `/datasets/{id}/preview` | First 5 staged rows, masked (409 once imported or discarded) |
| POST | `/datasets/{id}/import` | `{dataset, replayed}`. Writes every staged row in one transaction; 422 `import_failed` + `errors` rolls back everything |
| POST | `/datasets/{id}/discard` | Withdraws a not-yet-imported dataset and deletes its staged rows |

* **Controlled mapping.** An upload targets one of the six business tables (`resource`, an allowlist). The
  header must name that table's columns (all but `id` and the timestamps). Header names are compared
  with the allowlist, never put into SQL. No table, schema or database is ever created or chosen by an
  upload. Unknown headers are reported by position only (`#3`), because a header can itself be data.
* **Validation** (whole file, before anything is stored): size (`DATASET_MAX_UPLOAD_BYTES`, default 2 MiB;
  refused from `Content-Length` before reading, and while streaming), UTF-8 only, no NUL bytes (rejects
  .xlsx and UTF-16), strict CSV quoting, at most `DATASET_MAX_ROWS` (default 5000) rows and 64 columns.
  Per cell: type, length, enum values, the tables' CHECK ranges, ISO 8601 dates (UTC if no offset), no
  control, zero-width or bidi-override characters (cells are NFC-normalised), line breaks only in
  free-text columns, no leading `=` or `@`, and a leading `+`/`-` only on phone- or number-like text
  (formula injection). UNIQUE columns must be unique in the file (case-insensitive) and not already in
  the table; foreign keys (`customer_id`, staff ids) must exist. **Staff references** (Stage B Prompt 2) must
  name an **active** user with the column's role, or be empty where the column is nullable:

  | Column | Required role | Source of the rule |
  |---|---|---|
  | `support_tickets.assigned_to_user_id` | support | seed generator; support sees tickets assigned to them |
  | `loans.officer_user_id` | loan | seed generator; loan officers see loans assigned to them |
  | `crm_notes.author_user_id` | support | seed generator; only support reads CRM notes |
  | `kyc_documents.verified_by_user_id` | admin | seed generator (since `compliance` was retired in 0002); admin holds `kyc_documents:read` |

  Problems: `unknown_reference`, `ineligible_staff_role`, `inactive_staff_user` (row and column only). The
  check runs at upload and again inside the import transaction, so a user deactivated or moved to another role
  in between makes the whole import fail (nothing imported). A users foreign key without a rule in
  `csv_import.STAFF_ROLES` makes the application refuse to start (fail closed). Problems are stored as
  `{row, column, code}`; the API adds a fixed message. **Cell values are never stored in, or returned by,
  a problem.** The first 50 problems are kept and all of them are counted.
* **PII scan** (`dataset_pii_findings`): per column, category and match type, the number of rows affected
  and occurrences, plus `requires_review` for ambiguous matches. Schema-classified columns are always
  reported; text columns are also scanned with the deterministic detector (`app.privacy.detection`). This
  is **pattern matching, not trained NER**: names, addresses and anything without a fixed shape are not
  found in free text. A failed scan blocks the import.
* **Preview**: every column classified as personal data is shown as `••••••`; unclassified text columns
  are sanitised (`[EMAIL]`, `[PHONE]`, …); other columns are shown as validated.
* **Import = approval.** Uploads are only staged (`dataset_staging_rows`, which hold the cell values until
  import or discard). `POST /import` locks the dataset row, re-checks references and uniqueness (the
  table may have changed), inserts every row, deletes the staging rows and marks the dataset
  `imported`, all in **one transaction** with its audit event. Any failure rolls back all of it and marks
  the dataset `import_failed` with its problems; the staged rows stay for a retry.
* **Retries and duplicates.** Re-importing an imported dataset changes nothing (`replayed: true`); two
  concurrent imports run one after the other. Uploading the same rows (a digest of the parsed rows, so BOM, line endings and row order do not
  matter) for the same table while
  an earlier upload is validated, import_failed or imported is refused (409, enforced by a UNIQUE key, so
  also under races). Rejected and discarded uploads do not block a new upload.
* Statuses: `validated` → `imported` | `import_failed` (→ retry or `discarded`) | `discarded`; or `rejected`.
  Imported rows are never deleted by this API. Once imported they are ordinary business rows and are only
  readable through the privacy engine.

### Privacy policies (`policies:manage`)

| Method | Path | Result |
|---|---|---|
| GET | `/policies/catalog` | Roles, operations, effects, strategies with reveal limits; each dataset's fields (kind, PII class, permitted strategies) and the roles that can reach it |
| GET | `/policies?role=&resource=&field=&operation=&effect=&is_active=&limit=&offset=` | Rules |
| POST | `/policies` | Create `{role, resource, field, operation, effect, strategy?, reveal_first?, reveal_last?, description?, is_active?}` (201) |
| GET · PATCH | `/policies/{id}` | Read; change `effect` / `strategy` / `reveal_first` / `reveal_last` / `description` only |
| POST | `/policies/{id}/activate` · `/deactivate` | Idempotent. Activation re-validates the stored rule |

Each write is validated with **the same `parse_rule` the engine applies when it loads rules** (five roles,
catalog datasets and fields only, strategy permitted for the field's kind, reveal limits, deny without a
strategy, no unmasked export of personal data). In addition an `allow` rule is refused for a role that
cannot reach the dataset (no permission or record scope), one rule per (role, dataset, field, operation)
exists (409 `policy_conflict` + `ref_id`), the key cannot change, and the description may not contain a
recognisable identifier. There is no delete: deactivate instead. Changes apply **on the next request
without a restart** (the engine reads active rules per evaluation), default deny is unchanged, and every
change is audited (`policy_changed`) in the same transaction. Nothing a client, the frontend or an AI layer
sends at read time can widen a decision.

### Staff accounts (`users:manage`)

| Method | Path | Result |
|---|---|---|
| GET | `/users?q=&role=&is_active=&limit=&offset=` | Accounts (`q`: email or name substring; wildcards are literal) |
| POST | `/users` | `{email, full_name, role, password?}` (201). Without `password` the account cannot sign in until `python -m app.cli set-password` |
| GET · PATCH | `/users/{id}` | Read; change `role`, `is_active`, `full_name` |
| POST | `/users/{id}/revoke-sessions` | (Task 01C) end all sessions |

Responses contain `has_password` and `active_sessions`, never a hash or token. Passwords go through the
login path's policy and Argon2id hasher and are not stored, logged, audited or returned. Only the five role
codes are accepted. A role change or deactivation revokes all of the user's sessions in the same
transaction. An administrator cannot change their own role or status, and the last active administrator
cannot be demoted or deactivated. Audit: `user_created`, `user_updated`, `session_revoked`.

### Overview, activity, health, audit (`overview:view`, `audit:read`)

| Method | Path | Result |
|---|---|---|
| GET | `/overview` | Datasets by status, uploads/imports by outcome, PII totals by category, access requests (all time / 24 h / 7 days), policy and user counts, business-table sizes with PII field and ruled-field counts, the last 10 audit events, health, and `unavailable` |
| GET | `/activity?days=1..90` | Per UTC day, zero-filled: access requests (allowed / denied / failed), uploads, imports, policy changes |
| GET | `/health` | Database (latency), schema revision vs. the code's head, policy store and audit log readable; `ok` or `degraded` |
| GET | `/access-requests` | `data_access` audit events: `outcome`, `actor_user_id`, `actor_role`, `resource`, `record_id`, `since`, `until`, `before_id`, `limit` |
| GET | `/audit-events` | All events: the filters above plus `event_type`, `target_user_id`, `user_id` (actor or target) |

All numbers come from persisted rows or live checks. Security incidents, emergency-unmask approvals,
export requests and agent activity do not exist yet: they are listed in `unavailable` with
`reason: not_implemented` instead of being estimated. "Access requests" are the privacy engine's
`data_access` decisions; the dual-approval temporary access workflow is separate (Task 05, `/access-approvals`). Date ranges are limited to 366 days.

---

## Customer Support workspace (Task 05)

Prefix `/api/v1/support`. Every route needs a session whose database role holds `support:work` (only the
**support** role); writes also need the CSRF token and a trusted Origin. Identity always comes from the session.
422 bodies never echo submitted values (notes and AI prompts can contain personal data). Migration **0006** adds
`support_tasks`, `support_task_notes`, `notifications` and `temporary_access_requests` (all created empty) and ten
audit event types.

| Method | Path | Result |
|---|---|---|
| GET | `/overview` | Counts from the caller's own tasks/requests (assigned today = due today, follow-ups pending, new, open, overdue, pending access requests), the open-task queue, the last 5 notifications |
| GET | `/tasks?day&q&filter&sort&limit&offset` | Only tasks assigned to the caller. `filter`: `all` (open), `call`, `email`, `follow_up`, `new`, `completed`; `sort`: `due`, `priority`, `updated`; `q`: title (literal), task id, or customer reference **only if** the policy shows references unmasked |
| GET | `/tasks/{id}` | Task, masked customer card, related case (through the policy) and the customer's notes (text through the `crm_notes.note_text` policy) |
| POST | `/tasks/{id}/notes` | Stores a `crm_notes` row (+ link to the task). **Never changes the task's status** |
| POST | `/tasks/{id}/status` · `/complete` · `/follow-up` | `pending` / `in_progress`; explicit completion (409 if already completed); a new follow-up task due in the next 180 days |
| GET | `/activity?q&outcome&before_id&limit` | The caller's own `audit_events` (identifiers and reason codes only) |
| GET | `/sources` | Data sources → tables the role may read → columns with the caller's effective policy (`allowed`, `strategy`, `searchable`) |
| GET | `/records?source&table&field&value&sort&order` | Masked rows. Identifiers are checked against the catalog; the value is bound. Searching or sorting needs the field to be visible **unmasked** (otherwise 403 `filter_not_permitted`) |
| GET | `/records/{source}/{table}/{id}` | One masked record, a plain-language explanation per field (strategy, rule id, classification, reason), related cases and notes, and the values of an **active temporary grant** in a separate `granted` block |
| GET | `/masking/{table}` | The effective masking for the caller's role (read-only) |
| GET/POST | `/blind-checks/rules` · `/blind-checks` | Approved rules (code-defined, versioned) and a run: TRUE / FALSE / not evaluable plus the audit event id. Only for customers assigned to the caller; rate limited (10 per 10 min, 3 per customer and rule per hour) |
| GET/POST | `/access-requests[/requestable][/{id}]`, `/access-requests/{id}/revoke` | Temporary access requests (see below); the requester may withdraw or end early |
| GET/POST | `/assistant/status` · `/assistant` | The AI privacy gateway (see below) |

`/api/v1/notifications` (any signed-in user, own rows only): `GET` (with `unread_only`, `before_id`), `POST /{id}/read`,
`POST /read-all`. Messages hold references and reason codes only.

Admin side (`/api/v1/admin`): `GET/POST /support-tasks` (`support_tasks:manage`: assign work to an **active support
agent**; the customer must exist and a related case must belong to it; titles are sanitised; the agent is notified)
and `GET /access-approvals`, `POST /access-approvals/{id}/decision`, `POST /access-approvals/{id}/revoke`
(`access_requests:approve`).

### Temporary access (dual approval)

* A support agent asks for 1–10 catalog fields of **one** record of `customers`, `transactions`, `support_tickets`
  or `crm_notes`, belonging to a customer they work on, for 1–30 minutes, with a reason (sanitised before storage).
* Nothing is visible until **two different approvers** (users with `access_requests:approve`, i.e. administrators;
  never the requester) have approved. Any rejection ends the request. Decisions run in one transaction that locks
  the row (`SELECT … FOR UPDATE`): concurrent second approvals produce exactly one grant; the other gets 409.
  MySQL CHECK constraints back this up (no self-approval, distinct approvers, no grant without two approvals,
  grant length 1 s – 30 min).
* A grant is used only by the requester, for that record and those fields, on the record-detail endpoint, while
  `now < expires_at` (server clock, checked on every request). It is audited as `data_access` with reason
  `temporary_grant:<id>`. Expired rows are marked `expired` (with a notification) when the server next sees them;
  enforcement never depends on that. Approvers can revoke; revocation is immediate.
* **Two administrator accounts are needed** to approve anything. With one administrator, requests stay pending.

### AI privacy gateway

`POST /assistant` with `mode` (`explain`, `analyze`, `draft_email`), `prompt` (≤ 4000 chars) and optional record
context (`table` + `record_id`, read through the policy, already masked). Stages, each reported as it really ran:
detection (Task 03 detector + **pattern-based** name detection, **not NER**) → placeholders (`[PERSON_1]`,
`[CARD_1]`, …; the map lives only in server memory for that request) → re-scan (anything left: **blocked**, nothing
sent) → model (Groq, only if `GROQ_API_KEY` is set; only the sanitised text is sent; the key stays on the server) →
validation (unknown or malformed placeholders and identifiers the model invented are removed) → restoration (names
and customer references as typed; email, phone, card, account, Aadhaar and PAN only masked; a full card number is
never restored) → a draft for human review. **Without a key** nothing leaves the server: `explain`/`analyze` return
`model_unavailable`; `draft_email` uses a clearly labelled local template. No email service exists, so nothing can
be sent. One `ai_request` audit event per run (mode and status only); 20 runs per 10 minutes per user.

---

## Data Analyst workspace (Task 06)

Prefix `/api/v1/analyst`. Only the **analyst** role holds `analyst:work` (read the workspace), `analyst:query` (validate,
run, visualise, generate SQL), `analyst:export` (CSV / Excel) and `analyst:save_queries`. Writes need the CSRF token and a
trusted Origin; 422 bodies never echo SQL or prompts. Migration **0007** adds `analyst_saved_queries`,
`analyst_query_runs` and `analyst_exports` (created empty), four audit event types, five notification categories and
two link types, and lets temporary access requests name `loans`.

### SQL security architecture

The SQL text an analyst writes (or a model generates) is **never sent to MySQL**:

1. `app/analyst/sqlguard.py` tokenises and parses it with a recursive-descent parser that accepts only an allowlisted
   grammar: `SELECT [DISTINCT] … FROM t [alias] [[INNER|LEFT] JOIN t ON a = b] [WHERE …] [GROUP BY …] [HAVING …]
   [ORDER BY …] [LIMIT n [OFFSET m]]`, with `COUNT/SUM/AVG/MIN/MAX`, `DATE/YEAR/MONTH`, comparisons, `IN`, `BETWEEN`,
   `LIKE`, `IS [NOT] NULL`. Rejected with a reason code and position: any other statement (INSERT, UPDATE, DELETE,
   DROP, ALTER, CREATE, TRUNCATE, GRANT, …), multiple statements, CTEs, UNION, subqueries/derived tables, comments,
   variables, any other function, schema-qualified names, INTO/OUTFILE, locking clauses, double quotes, backslashes,
   over-long or over-deep input.
2. `app/analyst/planner.py` authorises the AST **against the current policy on every run** and compiles it to
   SQLAlchemy Core with bound parameters:
   * tables: only datasets the role has a read permission and a record scope for (unknown = unauthorised, same message);
     the role's record scope is added for every table (in `ON` for LEFT joins);
   * columns: catalog columns only; **selecting** needs an allow rule and the value is masked with its strategy;
     **computing** (WHERE, JOIN ON, GROUP BY, ORDER BY, HAVING, DISTINCT, aggregate arguments, date buckets) needs the
     column visible **unmasked** (`none`), otherwise the result would reveal hidden values; denied columns cannot be
     used anywhere; `SELECT *` expands to permitted columns only;
   * literals are type-checked against the column (enum values, numbers, ISO dates) and bound;
   * aggregates: groups with fewer than `ANALYST_MIN_GROUP_SIZE` (5) rows are removed in SQL (`HAVING COUNT(*) >= k`)
     and counted (also for a single total); the analyst is notified (`inference_risk`);
   * at most `ANALYST_MAX_ROWS` (1000) rows; MySQL stops the statement after `ANALYST_QUERY_TIMEOUT_MS` (5000)
     (`MAX_EXECUTION_TIME` hint); the transaction is `READ ONLY`; 60 queries per 10 minutes per analyst.
3. Values are masked on the server (`mask_rows`); a value that fails to mask becomes `[REDACTED]`.

Rejected queries are recorded (history with **sanitised** SQL, `query_run` audit event with outcome `denied` and the
reason code, a notification). Successful runs store the canonical SQL (its literals can only compare unmasked columns),
row count and duration; **no result values are stored**.

### Endpoints

| Method | Path | Result |
|---|---|---|
| GET | `/overview?days=1..90` | KPIs (imported datasets on analysable tables, tables with ≥1 permitted field, successful queries, completed exports), per-day rows returned and succeeded/denied/failed counts, recent runs, distribution options |
| GET | `/distribution?table&field` | `COUNT(*)` by one unmasked category through the same pipeline (small groups hidden) |
| GET | `/sources` · `/masking/{table}` | Permitted schema; per field: masking, query / filter-aggregate / export permitted, export strategy, example on a fixed synthetic sample, rule id and last update |
| POST | `/queries/validate` · `/queries/format` | Parse + authorise without executing; canonical formatting |
| POST | `/queries/run` | Validate → execute → mask → record. A rejection is `200` with `status: denied` and reasons |
| POST | `/queries/nl` | Natural language → SQL **for review** (never executed here): the AI model through the privacy gateway (mode `sql`: only the sanitised request and the permitted schema are sent; placeholders are never restored into SQL) or, without a key, a **labelled deterministic fallback** for a small set of phrasings. The SQL is validated by the same planner |
| GET / POST | `/queries/history[/{id}]`, `/{id}/rerun`, `/{id}/visualize`, `/{id}/export` | Own runs only. Rerun, chart and export re-plan the stored SQL under the **current** policy. Charts are computed on the server (dimension must be unmasked; small categories hidden) |
| GET | `/exports` | Own export history (format, outcome, row count) |
| GET/POST/PUT/DELETE | `/saved-queries[/{id}]`, `/{id}/run` | Own saved queries (private). Listed with `valid` under the current policy; a run of a query the policy no longer allows is denied and notified (`saved_query`) |
| GET | `/records/{source}/{table}/{id}` | One masked record with explanations and an **active temporary grant** of the caller (Task 05 service) |
| GET/POST | `/access-requests…`, `/blind-checks…` | Task 05 services: dual approval, 30 minutes; analysts' records must be in their dataset scope. Blind checks: only rules without customer-stated input (`card_on_file`) |
| GET/POST | `/assistant/status` · `/assistant` | The shared AI gateway with modes `explain`, `analyze`, `explain_sql`, `explain_result`; the server adds the permitted schema and, for a run id, the actual masked rows (re-executed under the current policy) |
| GET | `/activity?q&action&source&outcome&since&until&before_id` | Own audit events |

### Exports

`POST /queries/history/{id}/export` with `{"format": "csv" | "xlsx"}`: the stored SQL is re-planned under the current
policy and re-executed (at most `ANALYST_MAX_EXPORT_ROWS`, 5000). **Every** output column derived from a field needs an
**EXPORT** policy rule (read rules never imply export); aggregates need an unmasked export rule; values are masked with
the export rule's strategy. Any column without one → `403`, recorded as a denied export (history, audit, notification).
CSV is UTF-8 with BOM and neutralises formula injection; XLSX is a minimal OOXML workbook with inline strings only
(standard library). Files are generated on request and never stored. Temporary grants never apply to queries or exports.

---

## BFSI demo environment (Task 07)

Full walkthrough, policy matrix and judge script: [`../docs/DEMO.md`](../docs/DEMO.md).

- **Migration `0008`** (additive) adds `accounts` and `fraud_alerts`, plus their API routes `/api/v1/accounts` and `/api/v1/fraud-alerts`.
  - Permissions: `accounts:read` and `fraud_alerts:read`.
  - CSV import specs and temporary-access resources cover both tables.
- **Support record scope** is now *assigned customers only*: customers with a support task or case assigned to the agent. Others return 404.
  - This applies to customers, accounts, transactions and CRM notes.
- **Admin dataset gates.** The administrator holds read gates on every business dataset. Fields still need explicit admin rules (default deny).
- **Synthetic demo data** comes from `python -m app.demo plan|seed|policies|ai-check`.
  - The generator is deterministic (`app/demo/generator.py`).
  - The loader is idempotent, preview-first, refuses without `--yes`, refuses production, and is audited (`app/demo/loader.py`).
  - The 187-rule role matrix is created through `PolicyAdminService` (`app/demo/policies.py`).
- **AI gateway.**
  - Groq errors are classified: `invalid_api_key`, `rate_limited`, `model_not_found`, `timeout`, `network_error`, `provider_error`, `bad_response`. There are no automatic retries.
  - Support gains `summarize`, which requires `task_id`; the server builds the context from the agent's own task.
  - `ai-check` makes one synthetic call and never prints the key.
- **Second administrator:** `python -m app.cli create-admin --email … --name …` (hidden password prompt).

## Fraud Investigator workspace (Task 08)

Docs: [`../docs/FRAUD_INVESTIGATOR.md`](../docs/FRAUD_INVESTIGATOR.md) (role, sections, lifecycle, eligibility, configuration),
[`../docs/INVESTIGATION_AGENT_ARCHITECTURE.md`](../docs/INVESTIGATION_AGENT_ARCHITECTURE.md) (worker, workflow, checks, events,
safeguards), [`../docs/KNOWLEDGE_BASE_RAG.md`](../docs/KNOWLEDGE_BASE_RAG.md) (ingestion and retrieval), [`../docs/FRAUD_DEMO.md`](../docs/FRAUD_DEMO.md).

- Migration **0009** (additive): `fraud_cases` (one per fraud alert), timeline, executions, persisted events, checks, batches and
  items, resolutions; `knowledge_documents` / `knowledge_files` / `knowledge_chunks`; `temporary_access_requests.fraud_case_id`;
  new audit event types and notification categories. Guarded downgrade.
- APIs: `/api/v1/fraud/*` (workspace, including SSE `GET /executions/{id}/events` and `/batches/{id}/events`), `/api/v1/knowledge`
  (raw-body upload, list, detail, reprocess, archive, search), `/api/v1/admin/fraud-cases` (create from alerts, assign, priority).
- Permissions: `fraud:work`, `fraud:execute`, `fraud:batch_execute`, `fraud:resolve` (fraud role), `fraud_cases:manage` (admin),
  `knowledge:view` / `knowledge:manage` (fraud and admin). The fraud role also gained the `loans` and `support_tickets` gates.
- Worker: in-process by default (`INVESTIGATION_WORKER=auto`, started on first use of the fraud / knowledge API; not under
  `APP_ENV=test`), or separate processes: `INVESTIGATION_WORKER=external` + `python -m app.fraud`.
- Demo: `python -m app.demo fraud-cases --actor-email … [--yes]` and `python -m app.demo knowledge --actor-email … [--yes]`;
  `python -m app.demo policies` now also creates 63 fraud-investigator rules (create-only, never overwrites).
- New dependency: `pypdf==6.20.1` (pure Python; PDF text extraction).
- Fixes found on the way: the dataset import reported every `fraud_alerts.transaction_id` as an unknown reference (references are
  now checked against the referenced table); temporary access to `accounts` / `fraud_alerts` failed with a server error (the
  request service lacked those tables).

## Imported source datasets and relocated tables (Task 09)

- **Cause of the 503s on `nishjay_dev`:** `import_saffron_dataset.py` renamed the application's `customers`, `accounts`,
  `transactions` and `support_tickets` to `legacy_20261030_171628_*` (their foreign keys followed) and created the nine source
  tables under those names, so the ORM queried columns that no longer existed ("Unknown column" -> `OperationalError` -> 503).
- **Fix (configuration, nothing renamed):** `APP_TABLE_OVERRIDES=customers=legacy_…_customers,…` (`app/db/relocation.py`) points
  those four models at the preserved tables. Only these four, only `legacy_<stamp>_<name>` targets, refused for `*_test`
  databases. Logical names (privacy resources, policies, audit) are unchanged.
- **Source datasets:** `/api/v1/source-datasets` (list), `/{dataset}/records?limit&offset`, `/{dataset}/records/{key}` — one
  service for the nine allowlisted tables (`app/services/source_data.py`): columns and primary keys discovered from MySQL, privacy
  resources `src_<table>` classified in `app/privacy/source_catalog.py`, reads through `PrivacyEngine.protect_query`
  (default deny, masking, audit). Gates reuse existing dataset permissions; Support has no record scope for these tables.
- **Administrator rules:** `python -m app.demo source-policies --actor-email … [--yes]` creates 120 admin-only read rules
  (personal data masked). No rule for any other role is created.
- **Dataset upload (Task 10):** a rejected header now lists EVERY problem by exact column name (unknown headers, duplicates,
  missing required columns); a header that does not look like an identifier or contains detected personal data is still
  reported only by position (`#n`). Spellings of the same name are accepted (case, spaces, `-` for `_`); nothing else is mapped.
  The Admin Overview skips the `src_*` source datasets (they are not application tables).
- **PII review target (Task 10, migration 0010):** `resource=pii_review` ("Any CSV – PII review" in the UI) accepts ANY
  well-formed CSV. Every column is kept under its own header label and every row is staged; cells are validated as text with
  the same safety rules (UTF-8, structure, control/bidi characters, formula prefixes, size and row limits); the pattern
  detector scans every value (counts only); the preview masks every value. A review dataset has no target table: the import
  endpoint refuses it with 409 `not_importable`, so it can only be discarded. Header cells that look like data (an email,
  phone, card…) are rejected so a header-less file never stores personal data as column labels. Migration 0010 only widens
  `ck_datasets_resource_allowed`; its downgrade refuses while `pii_review` datasets exist (`-x allow_data_loss=true` deletes
  them first). Upload limits still apply (`DATASET_MAX_UPLOAD_BYTES` ≤ 20 MiB, `DATASET_MAX_ROWS` ≤ 50,000).
- **Imported source datasets as upload targets (Task 10, migration 0011):** `resource=src_<table>` stores a file in the
  layout of one of the nine B1 datasets. The header must name exactly that dataset's columns (`app.privacy.source_catalog`;
  unknown, duplicate and missing columns are reported by name), cells are validated as text with the same safety rules,
  and the PII scan and masked preview use the dataset's column classification. The rows stay in the dataset registry; the
  imported table is read-only, so import is refused (409 `not_importable`). Migration 0011 only widens
  `ck_datasets_resource_allowed`; its downgrade refuses while `src_*` datasets exist.
- **Detect automatically:** `resource=auto` chooses the target from the header row. A business table qualifies when the
  header holds only its columns and all required ones; a source dataset when it names exactly its columns; otherwise the
  file goes to `pii_review`. The UI uses this by default.
- **Excel uploads:** `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` (`.xlsx`). The
  first visible worksheet is converted to CSV text by `app/services/xlsx_import.py` (standard library only), then checked
  like a CSV. That module reads the ZIP within bounds (member count, sizes, compression ratio), rejects DTDs and entities,
  never evaluates formulas (it uses the cached values), and refuses macros, ActiveX, legacy `.xls` and encrypted
  workbooks with a reason. Dates become ISO 8601; numbers are written without float noise or exponents.
- **Caution:** Alembic migrations name tables literally. On a database with relocated tables, review any future migration that
  touches `customers` / `accounts` / `transactions` / `support_tickets` before running it (it would reach the imported table).

## Layout

```
backend/
├─ app/
│  ├─ main.py               create_app(): middleware, CORS, error handlers, routers
│  ├─ cli.py                python -m app.cli  (create-admin, create-user, set-password)
│  ├─ core/                 config (Settings), clock, errors (ApiError), middleware (request id, headers)
│  ├─ auth/                 passwords (Argon2id), permissions, tokens, service (login/sessions/rate limit),
│  │                        dependencies (current_session, require_permission, require_csrf), audit writer
│  ├─ api/routes/           health.py, auth.py, admin.py, data.py (Task 03 business-data reads),
│  │                        admin_datasets.py, admin_policies.py, admin_monitoring.py (Task 04)
│  ├─ db/                   base (naming convention, PII tags), session (engine, session scope)
│  ├─ models/               identity (Role, User), banking (6 tables), security (AuthSession, LoginAttempt, AuditEvent),
│  │                        privacy (PrivacyPolicyRule), datasets (Dataset, DatasetPiiFinding, DatasetStagingRow)
│  ├─ privacy/              Task 02: catalog, strategies, policy, repository, engine; Task 03: detection,
│  │                        demo_policies (development only)
│  ├─ services/             Task 03: protected_data (the only path from business tables to a response);
│  │                        Task 04: csv_import (pure validation/scan/preview), datasets, policy_admin,
│  │                        user_admin, monitoring, admin_errors
│  ├─ schemas/              response/request models
│  └─ seed/                 synthetic generator + insert-only loader + CLI
├─ alembic/versions/        0001 initial schema · 0002 auth & audit, five approved roles · 0003 privacy rules, data-access audit · 0004 sanitize strategy
│                           · 0005 dataset registry, PII findings, staging rows, admin audit events
└─ tests/                   unit tests + tests/mysql (integration, marker "mysql")
```
