# NISHJAY — Project Status

_Last updated: 2026-10-29 · Task 02 (deterministic privacy engine), on top of Task 01C (authentication & authorization)_

| Part | State |
|---|---|
| Authentication | **Real.** Argon2id passwords; opaque server-side sessions in HttpOnly, SameSite=Strict cookies; idle (30 min) and absolute (8 h) expiry; logout invalidates server-side; failed-login rate limiting; generic errors. |
| Authorization | **Server-enforced** for every protected API endpoint, from the role stored for the session's user. Five approved roles: admin, support, analyst, fraud, loan. |
| CSRF | Per-session token in the `X-CSRF-Token` header on state-changing requests, plus Origin checks. |
| Audit | `audit_events` table: logins, failures, rate limiting, logout, expiry, invalid sessions, revocations, denials, CSRF/Origin rejections, CLI account changes, and (Task 02) `data_access` decisions of the privacy engine. **Append-only in application code only (not tamper-proof).** |
| Privacy engine | **Real, tested, not yet used by any endpoint** (Task 02). Backend, role-aware, field-level, default-deny decisions and deterministic masking; rules in MySQL `privacy_policy_rules` (**empty by default = deny everything**). See §0. |
| Frontend | Same design. Login, session restore, logout and expiry go through the API. No passwords or session data in browser storage. Route guards are UX only. |
| Dashboards / data | **Unchanged and still synthetic.** Admin Overview, Agent Activity Center and Workspace render bundled mock data. **No dashboard or business-data APIs yet, so the privacy engine protects no workflow today.** |

> Authentication decides *who* the caller is and *which endpoints* they may call. The privacy engine decides *which fields,
> in what form* — but only once an endpoint passes data through it. The masking shown in the UI is still a browser-side
> display of synthetic records (see S-4).

---

## 0. Task 02 — Deterministic privacy engine

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Baseline before Task 02 (commit `c36f7dc`, tag `task01c-verified-baseline`) | backend `pytest --require-mysql` **206 passed**; frontend **71 passed**; typecheck and build pass |
| Backend `pytest --require-mysql` after Task 02 | **581 passed** (206 existing + 375 new: 345 unit, 30 MySQL), no warnings |
| All 206 baseline test IDs still present | 206/206 (collected from a worktree of the baseline tag and compared) |
| Migration 0003 on the test DB: upgrade, `alembic check` (no drift), guarded downgrade, re-upgrade, upgrade from 0002 keeping existing rows | Pass (MySQL tests) |
| Mutation check: planted plaintext fallback, honoured client unmask, ignored repository failure, echoed malformed email, allow-beats-deny | All 5 caught by the new tests |
| Frontend `npm test` | 71/71 in 3 of 5 full runs after Task 02; **2 runs each had 1 failing test** (one run's test name was not captured; the other was the pre-existing `App.routing.test.tsx` › `loan is kept out of admin pages and lands on /workspace`, which passed 6/6 when run alone). The frontend is byte-identical to the baseline commit, so this is pre-existing timing flakiness under load (F-18), not a Task 02 regression |
| Frontend `npm run typecheck`, `npm run build` | Pass |
| Development database `nishjay_dev` | **Not migrated** by Task 02 (still `0002`). Back up, then `python -m alembic upgrade head` (see `backend/README.md`) |

### What it is

`backend/app/privacy/` (catalog, strategies, policy, repository, engine), model `PrivacyPolicyRule`, migration
`0003`. Details and rules: `backend/README.md` › *Privacy engine (Task 02)*.

* **Decisions** use the session's database role only, plus resource, field and operation (`read`/`export`), plus the
  persisted rules. An LLM, agent, prompt or browser value cannot be an input. A client may only ask for a *more*
  restrictive view; asking for unmasked data where the policy masks is denied.
* **Default deny**: missing policy, missing field rule, unknown or retired role, invalid operation, unknown resource or
  field, invalid or unsafe rule (whole request denied), repository failure, unexpected error. Denied fields are
  omitted. Masking failures produce `[REDACTED]`. Malformed values produce a full mask. There is **no path to
  plaintext on error**.
* **Strategies**: `none`, `full`, `partial`, `email`, `phone`, `account`, `name`, `redact`. They are deterministic and use
  fixed-length masks. This is **not** encryption, tokenisation, format-preserving encryption or anonymisation.
* **Audit**: one `data_access` event per `protect` call (ids, role, resource, operation, record id, outcome, reason code,
  request id), with **no field values**. If the audit write fails, no data is returned.
* **Not included (by design)**: no API that returns business data, no policy-editing endpoint or UI, no unmasking or
  two-person approval, no default policy. These come with later tasks.

### Test expectation updates (intentional schema change)

As in Task 01C, schema-level expectations were updated because migration 0003 adds a table and constraints:
`KNOWN_TABLES` (conftest), the registered-table set, CHECK counts (21 → 28), head revision (0002 → 0003) and offline-SQL
expectations (`ck_audit_events_event_type` is now created twice: in 0002, then widened in 0003). No test was deleted or
weakened.

---

## 1. Verification record

| Check | Where | Result |
|---|---|---|
| Task 01B baseline (backend 91/91, frontend 55/55, type-check, build) | **Your Windows 11**, MySQL 8.0.40 (reported by you) | Pass |
| Backend `pytest --require-mysql` | Linux, Python 3.12.5, MySQL 8.0.46 (Ubuntu) | **206 passed** (120 unit + 86 MySQL) |
| Backend unit only / no MySQL configured | same | 120 passed / 120 passed + 86 skipped with the "NOT RUN" banner |
| All 91 Task 01B backend test IDs still present | collected IDs compared against the 01B commit | 91/91 present (some expectations updated where the schema intentionally changed; see §8) |
| Frontend `npm test` (3 runs) | Linux, Node 22.6.0, npm 10.8.2 | **71 passed** every run |
| Frontend `npm run typecheck`, `npm run build` | same | Pass. The production bundle contains no demo passwords and no development accounts panel |
| Migration 0002 on a copy of a 01B-style dev database (7 roles, 12 seeded users) | MySQL 8.0.46 | Pass after a fix (see §6). Roles → 5, 3 password-less placeholder users removed, 150 customers / 1,487 transactions / 273 KYC rows unchanged; `alembic check`: no drift |
| **End-to-end in a real browser** (Chromium → Vite dev server + proxy → FastAPI → MySQL) | Linux | All 15 checks passed (§7) |
| Clean extract of `nishjay-task01C-auth-foundation.zip` → fresh venv/npm ci → tests | Linux | See the Task 01C report |
| **Task 01C on Windows 11 / MySQL 8.0.40** | Your Windows 11 | **Pass**: backend 206, frontend 71, typecheck, build, `alembic check`, manual admin login (reported by you; baseline re-run before Task 02 matched) |

---

## 2. Run it

Full Windows PowerShell/CMD steps: **`backend/README.md`**. The short version:

```powershell
# backend (from backend/, venv active)
python -m pip install -r requirements.txt
mysqldump ... --result-file=nishjay_dev_backup.sql nishjay_dev    # back up first (see README)
python -m alembic upgrade head
python -m app.cli create-admin --email you@yourbank.example --name "Your Name"   # hidden password prompt
python -m pytest --require-mysql
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload

# frontend (project root, second terminal)
npm ci; npm test; npm run typecheck; npm run build
npm run dev        # http://localhost:5173, /api proxied to 127.0.0.1:8000
```

There are **no default credentials**. Seeded staff accounts have no password until an administrator runs
`python -m app.cli set-password --email ...`.

---

## 3. What Task 01C changed

### Backend (new)
| Path | Purpose |
|---|---|
| `app/auth/passwords.py` | Argon2id via argon2-cffi (RFC 9106 low-memory profile: m=64 MiB, t=3, p=4), rehash on login when cost changes, timing equalisation for unknown accounts, password policy (≥12 chars, ≤256, not the email, not repetitive) |
| `app/auth/permissions.py` | `Permission` enum + role→permission matrix for the five approved roles; unknown/retired roles get nothing |
| `app/auth/service.py` | Login, rate limiting, session creation/rotation/validation/expiry/revocation |
| `app/auth/dependencies.py` | `current_session`, `require_permission(...)`, `require_csrf`, Origin check |
| `app/auth/audit.py`, `app/auth/tokens.py` | Audit writer (separate transaction per event); token generation/hashing |
| `app/api/routes/auth.py`, `admin.py` | `/api/v1/auth/{login,session,logout}`, `/api/v1/admin/{audit-events,users/{id}/revoke-sessions}` |
| `app/cli.py` | `create-admin`, `create-user`, `set-password` (hidden prompt or `--password-stdin`; never prints passwords) |
| `app/core/{clock,errors,middleware}.py` | Injectable clock, `{detail, code}` errors (DB down → 503), `X-Request-ID`, `nosniff`, `no-referrer`, `no-store` |
| `app/models/security.py` | `AuthSession`, `LoginAttempt`, `AuditEvent` (+ ORM guard against UPDATE/DELETE of audit rows) |
| `alembic/versions/20261029_0002_auth_and_audit.py` | New tables; retire `compliance`/`dba` roles safely; provision the 5 roles |
| tests: `test_auth_units.py`, `mysql/test_mysql_auth.py`, `mysql/test_mysql_cli.py`, `mysql/test_mysql_migration_0002.py` | 115 new tests |

### Backend (modified)
`core/config.py` (auth settings + production rules), `models/enums.py` (5 roles; audit/session enums),
`models/identity.py` (password comment), `db/base.py` (`str_enum(length=)`), `main.py` (wiring),
`seed/synthetic.py` and `seed/loader.py` (staff for 5 roles only; roles come from the migration; existing users reused, never modified),
`alembic/versions/..._0001_...py` (downgrade guard no longer treats `roles` as user data; downgrade only),
`requirements.in/.txt` (+ `argon2-cffi==25.1.0`, `argon2-cffi-bindings==26.1.0`; every other pin unchanged), `.env.example`, `README.md`.

### Frontend
| Path | Change |
|---|---|
| `src/services/api.ts` (new) | Credentialed fetch client, CSRF token in memory only, `ApiError {status, code, message, retryAfter}`, session-ended notifications |
| `src/services/auth.tsx` | Rewritten: session from `GET /auth/session`, `signIn`/`activate`/`logout` via the API, expiry timer, activity-based keep-alive, notices. **Removed:** `authenticate()` and the sessionStorage "session" |
| `src/data/roles.ts` | Five roles; **passwords removed**; nav items carry the server permission they need |
| `src/App.tsx` | Guards use server permissions; "Checking your session…" screen while loading |
| `src/pages/Login.tsx` | Calls the API; clear messages (generic auth failure, rate limit with wait time, server unreachable, service error, role mismatch); session notices; "Fill demo login" removed; the accounts panel is **development-only and lists emails without passwords** |
| `src/components/Shell.tsx` | Shows the server's user; logout ends the server session |
| `vite.config.ts` | `/api` proxy to `http://127.0.0.1:8000` for `dev` and `preview` (override with `NISHJAY_API_URL`) |
| `src/vite-env.d.ts` (new), `src/styles/global.css` (+2 small classes: `.boot`, `.notice`) | Types for `import.meta.env`; loading and notice styles using the existing tokens |
| `src/services/masking.ts`, `pages/admin/Overview.tsx`, `pages/login/LoginHero.tsx`, `data/agent.ts` | Retired roles removed (the Overview chart shows 5 roles; the hero's "Viewing as" no longer has DBA; one agent mock string) |
| tests: `api.test.ts` (new), `fakeApi.ts` (new), `auth.test.tsx`, `App.routing.test.tsx`, `Login.test.tsx`, `renderApp.tsx`, `setup.ts` | See §8 |

Visible UI differences (all intentional): 4 non-admin role cards instead of 6; no "Fill demo login" button;
an accounts panel without passwords (development builds only); a session-check screen on load; session/server
notices on the login page; the user's real name/email in the sidebar; admins are redirected from `/workspace`
to `/overview` (resolves F-4).

---

## 4. Database and migrations

Head: **`0002`**. MySQL InnoDB, utf8mb4, UTC timestamps. 11 tables: `roles`, `users`, `customers`, `transactions`,
`support_tickets`, `loans`, `kyc_documents`, `crm_notes`, `auth_sessions`, `login_attempts`, `audit_events`.
21 CHECK constraints and 13 foreign keys.

| Table (new in 0002) | Contents | Never contains |
|---|---|---|
| `auth_sessions` | user, SHA-256 of the session token, CSRF token, created / last seen / idle expiry / absolute expiry, revoked at + reason | the session token itself |
| `login_attempts` | time, SHA-256 of the normalised email, client IP, success flag. Purged after 24 h | the typed email, any password |
| `audit_events` | time, event type, outcome, actor user + role, target user, reason code, permission, request id, method, path (no query string) | passwords, tokens, cookies, request bodies, the typed email of unknown accounts |

**Migration 0002 and the retired roles.** The upgrade first checks, without changing anything, that no user with
the `compliance`/`dba` role has a password, and stops if one does. Otherwise it removes password-less placeholder
users with those roles (their business rows keep their data; the staff references become NULL), deletes the two
roles, narrows `ck_roles_code` to the five codes, and inserts any missing approved roles. Downgrade refuses
if the new tables hold data unless `-x allow_data_loss=true` is given.

**MySQL DDL is not transactional.** Back up before migrating (command in `backend/README.md`).

---

## 5. API and permissions

| Method | Path | Required |
|---|---|---|
| GET | `/health`, `/health/db` | public |
| POST | `/api/v1/auth/login` | public; trusted Origin; body `{email, password}` only |
| GET | `/api/v1/auth/session` | `session:read` |
| POST | `/api/v1/auth/logout` | session + CSRF (cookie simply cleared if no valid session) |
| GET | `/api/v1/admin/audit-events` | `audit:read` (admin) |
| POST | `/api/v1/admin/users/{id}/revoke-sessions` | `sessions:revoke` (admin) + CSRF |

Admin: `session:read`, `overview:view`, `agents:view`, `audit:read`, `sessions:revoke`.
Support / Analyst / Fraud / Loan: `session:read`, `workspace:view`. These four are identical on the server
today because no role-specific endpoints exist yet; module permissions arrive with those endpoints.

A unit test walks every registered route and fails if any non-public route lacks a session check and a
permission check. A planted unprotected route is detected, which proves the test works.

---

## 6. Problems found and fixed during Task 01C

| Problem | Found by | Fix |
|---|---|---|
| Migration 0002 draft: Alembic's naming convention renamed `ck_roles_code` to `ck_roles_ck_roles_code` → `ALTER` failed **after** the role clean-up had already been committed (MySQL DDL is not transactional) | Applying it to a copy of the dev DB (restored from backup) | `op.f()` names; all refusal checks run read-only first; README now says to back up before migrating |
| Autogenerated duplicate CHECK names and FK-backing index drops (same issues as 0001) | Review | Hand-written migration |
| `downgrade base` would always stop halfway once roles are migration-provisioned | Review | 0001's guard ignores `roles` (downgrade code only) |
| A successful login did not reset failures recorded in the same second | MySQL test | Reset anchored on the row id of the last success |
| FastAPI 0.143 wraps included routers lazily, so the route-security inventory test was checking **zero** routes and passing | The test's own `checked >= 3` guard | Recursive route walk + completeness check against OpenAPI + planted-route mutation test |

---

## 7. End-to-end browser check (real stack)

Chromium → `npm run dev` (Vite proxy) → uvicorn → MySQL, with `SESSION_IDLE_TIMEOUT_MINUTES=1`:

| # | Check | Result |
|---|---|---|
| 1 | Signed-out `/overview` | redirected to `/login` |
| 2 | Wrong password | "That email and password do not match an active account." |
| 3 | Admin sign-in | `/overview` |
| 4 | Session cookie | `HttpOnly`, `SameSite=Strict`, `Path=/`, browser-session cookie; `document.cookie` is empty; 0 storage items |
| 5 | Page reload | still signed in (restored from the server) |
| 6 | Admin opens `/workspace` | redirected to `/overview` |
| 7 | Admin reads audit events from the page | 200 |
| 8 | Admin POST without CSRF header | 403 |
| 9–10 | Sign out; replay the old cookie | cookie gone; replay → 401 `session_invalid` |
| 11 | Support sign-in via role card | `/workspace` |
| 12 | Support + `sessionStorage`/`localStorage` set to "admin", open `/overview` | redirected to `/workspace` |
| 13 | Support calls audit API with `X-Role: admin` | 403 |
| 14 | 65 s idle | "Your session expired. Please sign in again." shown on `/login` |
| 15 | 6 wrong passwords | "Too many failed attempts. Try again in about 15 minutes." |

---

## 8. Test changes (Task 01B baseline → Task 01C)

**Backend:** all 91 baseline tests kept (IDs unchanged), plus 115 new (206 total). Baseline expectations that
were updated because the schema intentionally changed:
- table list, CHECK/FK counts and head revision (0001 → 0002);
- seed dataset (no `roles`; 9 staff users for five roles);
- the downgrade-guard and rollback tests now use customer rows instead of role rows (roles are reference data; `dba` is retired);
- offline SQL expectations.

**Frontend:** 55 → **71**. 40 baseline tests are unchanged. 15 baseline tests tested insecure prototype behaviour
or the retired roles, and were replaced:

| Removed baseline test | Reason | Replacement |
|---|---|---|
| 4 × `authenticate (demo, frontend-only)` | client-side password check removed (S-1) | `sign-in via the API` (4 tests) |
| `login stores the role id in sessionStorage…`, `restores the session from sessionStorage…`, `treats an unknown stored role id…` | client-side session removed (S-2) | logout via API with CSRF, restore from server, unknown server role, expiry, server unreachable, legacy key ignored |
| `known limitation: … sessionStorage value grants admin` | limitation fixed | inverted: storage cannot grant access (2 tests) |
| `compliance`/`dba` × 2 routing tests | roles not approved | — (4 approved non-admin roles still tested) |
| `shows the six non-admin role cards` | 4 approved non-admin roles | `shows the four non-admin role cards` |
| `role login via "Fill demo login"` | button filled a hard-coded password | role login with the role's own account |
| `demo accounts panel lists all seven accounts` | listed passwords | `lists five accounts and no passwords` |

New frontend tests also cover: API client (credentials, CSRF only on unsafe methods, error normalisation, network errors), role mismatch, rate-limit/server-error/unreachable messages, the session-check screen and expiry notices.

---

## 9. Security status

| ID | Item | Status after 01C |
|---|---|---|
| S-1 | Hard-coded demo passwords in the bundle/login page | **Fixed.** No passwords anywhere in the frontend; the production bundle checked |
| S-2 | Client-side session (role id in sessionStorage) | **Fixed.** Server-side sessions; storage is ignored (tested, including end-to-end) |
| S-3 | Authorization only in the browser | **Fixed for the API.** Every protected endpoint checks the session and permission on the server. Frontend pages still render bundled mock data, which anyone can read from the JS bundle (synthetic only) |
| S-4 | Raw synthetic records in the bundle; masking in the browser | **Partly addressed.** The server-side privacy engine exists and is tested (Task 02), but no endpoint serves business data through it yet, and the UI still masks bundled mock data in the browser |
| S-5 | Frontend "hash"/"token" uses unsalted FNV-1a | **Open** (display only) |
| S-6 | No expiry, rate limiting, CSRF | **Fixed:** idle + absolute expiry, rate limits per account and IP, CSRF token + Origin check |
| S-7 | `npm audit` advisories (vite/esbuild dev server, react-router) | **Open.** Major upgrades needed; keep the dev server on localhost |
| S-8 | Security headers / CSP | **Partial.** API sends `nosniff`, `no-referrer`, `no-store`. No CSP/HSTS yet (needs the production web server) |
| S-9 | PII in MySQL stored as plain text | **Open** (synthetic data only) |
| S-10 | `nishjay_app` has ALL PRIVILEGES | **Open.** Recommended: separate migration and runtime accounts; runtime account with only `SELECT, INSERT` on `audit_events` |
| S-11 | API had no authentication | **Fixed.** Only `/health`, `/health/db` and login are public |
| S-12 | No TLS (database connection; local HTTP so the cookie is not `Secure` in dev) | **Open for local dev.** Production enforces `Secure` + `__Host-` cookie; TLS must be configured at deployment |
| S-13 | **New:** no MFA, no SSO, no self-service password reset (admin CLI only) | Open |
| S-14 | **New:** account lockout can be triggered by anyone who knows an email (15-min denial of service). Behind the Vite proxy every browser shares the IP `127.0.0.1`, so the per-IP limit is shared; `X-Forwarded-For` is deliberately not trusted | Open; tune for deployment |
| S-15 | **New:** audit log is append-only in application code only. The app's MySQL account can UPDATE/DELETE rows (a test documents this). Triggers need the SUPER privilege when binary logging is on (MySQL error 1419, verified). No retention policy | Open |
| S-16 | **New:** an XSS bug would let script act as the user (CSRF does not protect against XSS; HttpOnly only prevents cookie theft). No CSP yet | Open |
| S-17 | **New:** no breached/common-password check (length/repetition rules only) | Open |
| S-18 | **New:** `login_attempts.client_ip` is personal data (kept ≤24 h) | Documented |

No real credentials exist in the repository or archive. `.env` is git-ignored and excluded. Passwords are
never logged. The audit-secrets test scans every audit and attempt row for passwords, tokens and typed emails.

## 10. Known functional limitations

F-1/F-2 (frontend `maskValue` edge cases, tracked by `it.fails`), F-5 (fixed demo audit ids in the Agent
Center), F-6 (single 798 KB chunk), F-7 (Recharts 2 end-of-life, React Router v7 notices), F-8 (double
`MotionConfig`), F-9 (Google Fonts), F-10 (phone-width dashboards not checked), F-11 (dashboards still read
`mock.ts`, not MySQL), F-12 (`httpx2` not adopted), F-14 (UTC relies on the connection time zone).
F-3 and F-4 are resolved (`roleById` returns `undefined` for unknown roles; admins no longer reach `/workspace`).

New:
- **F-15:** client-side navigation between mock pages doesn't call the API, so only real user input (clicks or keys, at most one refresh every 5 minutes) keeps a session alive.
- **F-16:** offline `alembic upgrade --sql` for 0002 deletes the retired roles without the online safety checks. Use online migrations.
- **F-17:** ~~policy table deferred~~ — `privacy_policy_rules` added in Task 02 (empty; no admin UI or API yet). The two-key approval / unmask workflow is still deferred.
- **F-18 (new, pre-existing):** `App.routing.test.tsx` › `loan is kept out of admin pages…` fails intermittently under full-suite load on Windows (seen in 1–2 of 5 full runs; 6/6 when run alone). The test asserts the path right after `settled()`. Frontend code is unchanged since Task 01C.
