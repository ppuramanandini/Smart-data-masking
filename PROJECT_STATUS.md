# NISHJAY — Project Status

_Last updated: 2026-10-30 · Tasks 09–10 (Data Viewer source datasets, dataset upload fixes), on top of Task 08 (Fraud Investigator workspace), Task 07 (integrated BFSI demo, policy configuration, cross-role validation), Task 06 (Data Analyst workspace + Support theme alignment), Task 05 (Customer Support Agent workspace), Task 04 / Stage B Prompt 2 (Admin dashboard integration) and Prompt 1 (Admin backend foundation), Task 03 (privacy protection services), Task 02 (privacy engine) and Task 01C (authentication & authorization)_

| Part | State |
|---|---|
| Authentication | **Real.** Argon2id passwords; opaque server-side sessions in HttpOnly, SameSite=Strict cookies; idle (30 min) and absolute (8 h) expiry; logout invalidates server-side; failed-login rate limiting; generic errors. |
| Authorization | **Server-enforced** for every protected API endpoint, from the role stored for the session's user. Five approved roles: admin, support, analyst, fraud, loan. |
| CSRF | Per-session token in the `X-CSRF-Token` header on state-changing requests, plus Origin checks. |
| Audit | `audit_events` table: logins, failures, rate limiting, logout, expiry, invalid sessions, revocations, denials, CSRF/Origin rejections, CLI account changes, (Task 02) `data_access` decisions of the privacy engine, and (Task 04) dataset uploads/imports/discards, policy changes and admin account changes. **Append-only in application code only (not tamper-proof).** |
| Admin API + dashboard | **Real and integrated** (Task 04): dataset registry with two-phase CSV upload → PII scan → import (staff references role-checked); policy, user, overview, activity, health, PII-findings, access-request and audit APIs under `/api/v1/admin`, **used by every Admin page** (§0, §0.1). |
| Privacy engine | **Real, tested, and used by every business-data endpoint** (Tasks 02–03). Backend, role-aware, field-level, default-deny decisions and deterministic masking; rules in MySQL `privacy_policy_rules` (**empty by default = deny everything**). See §0.2 and §0.3; administered through the Admin API and Policy Studio since Task 04 (§0, §0.1). |
| Business-data API | **Real, read-only** (Task 03): `GET /api/v1/{customers,transactions,support-tickets,loans,kyc-documents,crm-notes}[/{id}]`. Every response goes through the protected-data service. With no policy rules every request returns 403. |
| Frontend | Same design. Login, session restore, logout and expiry go through the API. No passwords or session data in browser storage. Route guards are UX only. |
| Dashboards / data | **Admin pages: real backend data** (Overview, Datasets, PII Discovery, Policy Studio, Users & Roles, Access Requests, Audit History, and since Task 05 Access Approvals and Support Assignments). **Customer Support workspace: real** (Task 05): six sections on `/api/v1/support`. **Data Analyst workspace: real** (Task 06, §0): five sections on `/api/v1/analyst`. **Still synthetic:** the Agent Activity Center, the admin's mock assistant panel, the login hero samples and the fraud / loan workspaces. |

> Authentication decides *who* the caller is. Dataset permissions decide *which endpoints* they may call, and the
> record scope decides *which rows*. The privacy engine decides *which fields, in what form*. The masking shown in the
> non-admin workspaces is still a browser-side display of bundled synthetic records (see S-4).

---

## 0. Tasks 09–10 — Data Viewer source datasets and dataset upload fixes

Based on `4e1e3d8` (Task 08). Details: `backend/README.md`, section *Imported source datasets and relocated tables*.

| Area | State |
|---|---|
| Cause of the 503s (Task 09) | On `nishjay_dev`, `import_saffron_dataset.py` renamed the application's `customers`, `accounts`, `transactions` and `support_tickets` to `legacy_20261030_171628_*`, and created the nine B1 tables (129,260 rows) under the original names. The ORM then queried columns that no longer existed: "Unknown column" → `OperationalError` → 503. |
| Fix (Task 09) | `APP_TABLE_OVERRIDES` (configuration; nothing is renamed, deleted or modified) points those four models at the preserved `legacy_*` tables. It is refused on `*_test` databases. |
| Data Viewer (Task 09) | `/api/v1/source-datasets` serves the nine B1 tables as privacy resources `src_<table>`, read through `PrivacyEngine.protect_query` (default deny, masking, audit). Columns and primary keys are discovered from MySQL. The Admin Data Viewer groups *Application datasets* and *Imported source datasets*. |
| Policies | Administrator rules come from `python -m app.demo source-policies --actor-email <admin> --yes` (120 admin-only read rules, personal data masked); the operator runs it, it was not run by Claude. No rule was granted to Support, Analyst or any other role. |
| Admin Overview (Task 10) | The 500 (`KeyError 'src_branches'`, a Task 09 regression) is fixed: business-table metrics skip the `src_*` source datasets. |
| Rejected headers (Task 10) | Every header problem is listed by exact column name. For B1 `customers.csv` against `customers` that is 19 unknown and 7 missing required columns. A header that looks like data is still reported only by position (`#n`). Spellings of the same name are accepted (case, spaces, `-` for `_`); nothing else is mapped. |
| PII review target (Task 10) | `pii_review` (*Any other file – PII review* in the UI) accepts any well-formed CSV or workbook. Every column is kept as written and every row is staged. Cells are validated with the same safety rules, the pattern detector scans every value and the preview masks every value. It has no target table: import is refused with 409 `not_importable`, so it can only be discarded. A rejection caused by mismatched columns offers this target. |
| Upload targets and Excel (Task 10) | The Datasets page defaults to **Detect automatically**: the server picks the target from the header row (a business table, one of the nine imported B1 datasets, else the PII review). Imported-dataset targets (`src_<table>`) are validated against exactly that dataset's columns, scanned with its classification, and stored in the registry. The imported table is never written (409 `not_importable`). `.xlsx` files are accepted (first visible worksheet, safe standard-library reader); legacy `.xls`, macros and encrypted workbooks are refused with a reason. On success the page says *Dataset #N stored successfully as …*; a re-upload of the same rows says it is already stored. |
| Migration | **0010** and **0011**, both additive (they widen `ck_datasets_resource_allowed`), each with a guarded downgrade. |
| Development DB | Backed up (`backups/nishjay_dev_rev0009_20261030_221950.sql`; dump complete, 45/45 tables). Migrated 0009 → 0010; every row count is unchanged. `alembic check` reports only the drift created by the B1 import (renamed tables, the B1 tables, foreign keys that followed the renames), nothing from 0010. Datasets #1–#9 are rejected uploads with nothing staged, so there was nothing to clean up. Before 0011: backed up again (`backups/nishjay_dev_rev0010_20261031_012924.sql`, 45/45 tables), migrated 0010 → 0011, row counts unchanged. The operator applied the 120 administrator source-dataset rules (307 rules in total). |

**Tests (2026-10-31, after Excel and the source-dataset targets):** T10D_PLACEHOLDER

**Tests (2026-10-30, PII review only):**

- **Backend:** `pytest --require-mysql` gave 1352 passed, 0 failed (38 min).
  - New: `tests/mysql/test_mysql_source_data.py`, the header-name and review tests in `tests/test_csv_import.py`, and two upload tests in `tests/mysql/test_mysql_admin_datasets.py`.
  - The migration-head tests were updated intentionally for 0010.
- **Frontend:** Vitest 173/173 with `--maxWorkers=4 --minWorkers=1`; `tsc` is clean and `vite build` is OK.
- **Live e2e:** 29/29. The new admin step 12 sends a B1-style file to `customers` (rejected by exact column names), then to `pii_review` (validated and scanned, import refused, discarded).

**Limitations:**

- Upload limits still apply (default 2 MiB and 5,000 rows; at most 20 MiB and 50,000 rows through `DATASET_MAX_UPLOAD_BYTES` / `DATASET_MAX_ROWS`). The B1 `cards` (6,000 rows), `accounts` (8,000) and `kyc_records` (5,400) files need a higher row limit. `transactions` (100,000 rows, 16.3 MB) is over the maximum and must be split.
- The review scan is pattern-based: names, dates of birth and addresses in unclassified columns are not detected, which is why the preview masks every value.
- A header-less file whose first row contains no detectable identifier would have that row used as column labels.
- On a database with relocated tables, review any future migration that touches the four relocated table names before running it.

---

## 0. Task 08 — Fraud Investigator workspace

Branch `task08-fraud-investigator-workspace` from `6805d2a`.

Documents:

- [`docs/FRAUD_INVESTIGATOR.md`](docs/FRAUD_INVESTIGATOR.md)
- [`docs/INVESTIGATION_AGENT_ARCHITECTURE.md`](docs/INVESTIGATION_AGENT_ARCHITECTURE.md)
- [`docs/KNOWLEDGE_BASE_RAG.md`](docs/KNOWLEDGE_BASE_RAG.md)
- [`docs/FRAUD_DEMO.md`](docs/FRAUD_DEMO.md)

| Area | State |
|---|---|
| Role and permissions | Role `fraud`, with `fraud:work`, `fraud:execute`, `fraud:batch_execute` and `fraud:resolve`. Shared with admin: `knowledge:view`, `knowledge:manage`. Admin only: `fraud_cases:manage`. The fraud role also gained the `loans` and `support_tickets` read gates. It no longer uses the mock `/workspace` page. |
| UI | Seven sections under `/fraud/*`. Execution and batch panels live inside Investigation Tickets. Admin gains *Fraud Oversight* and *Knowledge Base*. Admin tokens, frame, bell, profile menu and floating assistant are shared. |
| Tickets | `fraud_cases`: one per fraud alert, with no duplicated alert data. Statuses and transitions are enforced on the server. Eligibility is computed on the server: Agent Executable, Human Required, Awaiting Evidence, Blocked. |
| Execution | A versioned deterministic workflow (`fraud-investigation/1.0`) runs in a MySQL-backed worker. Work is claimed with SKIP LOCKED and executed as the requesting investigator. Events are persisted and streamed over SSE. Idempotency keys, one active run per ticket (UNIQUE), safe cancellation, timeout, retry limit and restart recovery are all in place. |
| Decisions | Nine documented checks, with versioned rules. The evaluation has six explicit automated-resolution conditions. The risk score is a documented weighted sum, not a probability. A language model never decides anything. |
| Batches | Validated before starting. One item runs at a time and the next is re-validated before it starts. Pause, resume and cancel are supported, one batch per investigator. The summary is computed from the execution records. |
| Knowledge Base | PDF (pypdf 6.20.1), DOCX and TXT. Uploads are validated (content, size, active content, ZIP bombs, path traversal, XXE). PII is replaced and instruction-like text neutralised before storage. Passages are chunked with page and section. Retrieval uses sparse feature-hashed vectors with BM25 in MySQL: lexical, **not neural**. Access is checked at retrieval, versions are kept, and archived documents are excluded. Citations are recorded in runs and assistant answers. |
| Assistant | Eight fraud modes through the existing privacy gateway. Context is built on the server, retrieved passages are quoted as untrusted, and the sources shown are the ones actually retrieved. The assistant has no write path. |
| Temporary access | The existing dual-approval engine, optionally tied to the investigator's own case (`fraud_case_id`) with an evidence purpose. |
| Migration | **0009**, additive, with a guarded downgrade. |
| Fixes | The dataset import rejected every `fraud_alerts.transaction_id` as an unknown reference (Task 07 bug). Temporary access to `accounts` and `fraud_alerts` raised a server error. |
| Development DB | Backed up (`backups/nishjay_dev_rev0008_20261030_163133.sql`; dump complete, 25/25 tables). Migrated 0008 → 0009; `alembic check` is clean; existing row counts are unchanged. The Task 07 demo data present there was seeded by the operator between tasks. **No fraud cases, knowledge documents, fraud policy rules or fraud user were added by Task 08.** |

**Tests (2026-10-30):**

- **Backend:** `pytest --require-mysql` gave 1330 passed and 1 failed.
  - The failure is the Task 07 0008-downgrade test. With head now at 0009, downgrading drops the empty 0009 tables before 0008 refuses.
  - The test now re-upgrades before `alembic check`. That file was rerun: 9 passed.
  - New tests: 65 unit (`test_fraud_units.py`) and 25 MySQL (`test_mysql_fraud.py`).
- **Frontend:** Vitest 171/171 with `--maxWorkers=4`.
  - In a fully parallel run on this machine, three existing multi-page navigation tests exceeded the 5-second timeout. They pass alone in about 2 seconds.
  - `tsc` is clean and `vite build` is OK.
- **Live e2e:** 28/28, including 5 fraud tests: real worker, Knowledge Base indexing, SSE through the Vite proxy.

**Limitations:**

- No external bank intelligence: location and device checks are reported as not applicable.
- Retrieval is lexical, with no neural embeddings.
- No calibrated confidence.
- A ticket has a single owner.
- The SSE stream polls MySQL every 0.5 s per open stream.
- Ruff is not installed, so no Python lint was run.

---

## 0. Task 07 — Integrated BFSI demo, policy configuration and cross-role validation

Walkthrough, policy matrix and judge script: [`docs/DEMO.md`](docs/DEMO.md). The branch is `task07-bfsi-demo-integration`, from `bc68165`.

| Area | State |
|---|---|
| Schema | Migration **0008** (additive) adds `accounts` and `fraud_alerts`, and widens the resource CHECKs for temporary access and datasets. The downgrade is guarded. |
| Synthetic data | `python -m app.demo plan / seed` generates 100 customers, 130 accounts, 1 500 transactions, 100 loans, 50 fraud alerts, 100 support cases and 100 KYC documents. The seed is deterministic, preview-first, refuses without `--yes`, refuses production, inserts only missing refs, creates no users and is audited. |
| Policies | `python -m app.demo policies` writes 187 rules (Admin / Support / Analyst, read and export) through `PolicyAdminService`. Existing rules are never overwritten. |
| Record scope | Support now sees **assigned customers only** (support task or case). Others return 404. Admin holds dataset gates on every business table; fields still need rules. |
| Admin UI | New **Data Viewer** (`/data`): records as the admin policy returns them, with masking tags and record detail. Policy Studio adds a **Role comparison**: per field, the Admin / Support / Analyst read rules and the analyst export rule. |
| AI | Groq errors are classified (`invalid_api_key`, `rate_limited`, `model_not_found`, `timeout`, `network_error`, …) with no retries. Support adds **Summarize** (server-built task context). `python -m app.demo ai-check` makes one synthetic call. The default model is now `openai/gpt-oss-20b`, because `llama-3.3-70b-versatile` is no longer listed by Groq's `/models` for this key. |
| Real Groq call | **Verified once on 2026-10-30.** A synthetic prompt went through the gateway to `groq:openai/gpt-oss-20b`; the model saw only placeholders, validation passed and the output was restored. An earlier attempt with the old default model returned 404 (`model_not_found`). |
| Development DB | `nishjay_dev` was backed up (`backups/nishjay_dev_rev0007_20261030_130608.sql`; dump complete, 23/23 tables) and then migrated 0007 → 0008. `alembic check` is clean and row counts are unchanged. **Not seeded and no policies applied.** That is an operator decision. |
| Second admin | Created explicitly with `python -m app.cli create-admin` (hidden prompt). None is created automatically. |

Tests on 2026-10-30:

- **Backend:** `pytest --require-mysql` gives **1241 passed**.
  - The first full run had 3 failures, all caused by the intended scope and permission changes.
  - The tests were updated, not weakened: the customer is now assigned to the agent, and the permission list is extended.
- **Frontend:** Vitest **156 passed**, `tsc` clean, `vite build` OK.
- **Live e2e:** **23 passed**.
  - The admin e2e now assigns the imported customer before the support read.
  - The analyst e2e expects `accounts` and `fraud_alerts` among the permitted tables.
  - The expected schema revision is 0008.

Limitations:

- Name detection is pattern-based, not NER.
- Policy "version" means the rule id plus its `updated_at`.
- Seeding needs existing support agents and loan officers for assignments.
- Ruff is not installed in the local venv, so no Python lint was run.

---

## 0. Task 06 — Data Analyst workspace + Support theme alignment

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Start | branch `task06-data-analyst-workspace` created from `76a5cc7` (Task 05, clean tree); `main` (`57c77af`) untouched |
| Backend `pytest --require-mysql` (final run, after the last change) | **1212 passed**, 0 failed, 0 errors, exit 0, 13 min 58 s (1096 + 116 new: 83 unit SQL/export/inventory, 33 MySQL) |
| Earlier full run | 1 failed, 1211 passed: `test_mysql_auth.py::test_correct_login_sets_httponly_session_cookie` still expected the analyst's old permission list (updated) |
| Defects found while testing | `GET /overview?days=…` rejected every value (a `Literal[7, 30, 90]` query parameter is not coerced from text; now an integer 1–90) |
| Frontend `npm test` | **150/150** on three consecutive runs (127 + 21 analyst + 2 design-system tests) |
| `npm run typecheck` · `npm run build` | Pass · pass (existing >500 kB chunk warning only) |
| Live e2e (`npm run test:e2e`): frontend API clients → Vite proxy → FastAPI (`APP_ENV=test`) → MySQL `nishjay_test` | **23/23** (Admin 8, Analyst 7, Support 8). First attempt: 22/23 — the analyst e2e's own policy set-up lacked a rule for `transactions.customer_id`, so its JOIN was (correctly) denied; rule added |
| Development DB backup | `D:\nishjay-task01C-auth-foundation\backups\nishjay_dev_rev0006_20261030_082648.sql` (52,511 bytes, 20 tables, "Dump completed" marker, tables in dump = live tables). Not restore-tested (the upgrade from 0006 with data kept is covered by `test_mysql_migration_0007`) |
| `nishjay_dev` migration | `0006 → 0007 (head)`, `alembic check`: no drift; every existing row count unchanged (users 2, audit 39, sessions 14, login attempts 13, notifications 1, business tables and policy rules 0); three new tables empty. No synthetic data, policy, user or role was added |
| `git diff --check`; secret / forbidden-file scan | Clean |

### What it is

| Piece | Where |
|---|---|
| Strict SQL parser (allowlisted grammar → AST, canonical rendering) | `app/analyst/sqlguard.py` |
| Planner: tables, columns and current policy on every run, record scope, unmasked-only computation, bound literals, small-group threshold in SQL, row cap, `MAX_EXECUTION_TIME`, masking | `app/analyst/planner.py` |
| Deterministic NL → SQL fallback (labelled; small set of phrasings) | `app/analyst/nl.py` |
| CSV / XLSX writers (formula-injection safe, stdlib) | `app/analyst/exporters.py` |
| Service: run / validate / format, history, rerun, charts, exports, saved queries, NL, assistant context, overview, distribution, activity | `app/services/analyst.py` |
| Routes (30) | `app/api/routes/analyst.py`, schemas `app/schemas/analyst.py` |
| Migration **0007** (additive, guarded downgrade) | `alembic/versions/20261030_0007_analyst_workspace.py`, `app/models/analyst.py` |
| Permissions `analyst:work`, `analyst:query`, `analyst:export`, `analyst:save_queries` (analyst only; the analyst no longer has `workspace:view`) | `app/auth/permissions.py` |
| Reused Task 05 services, generalised by role: temporary access (analysts: dataset scope; `loans` allowed), blind checks (rules declare roles; analysts get only `card_on_file`), AI gateway (modes `explain_sql`, `explain_result`, `sql`; server-built context only; SQL mode never restores placeholders) | `app/services/access_requests.py`, `blind_check.py`, `ai_gateway.py` |
| Frontend: five analyst sections, SQL editor (highlighting without a dependency), result grid, charts, exports, saved queries, history, record drawer; shared assistant / access-request components parameterised by role | `src/pages/analyst/*`, `src/components/SqlEditor.tsx`, `src/services/analyst.ts` |
| **Theme:** the Support navy/teal token overrides and colours were removed; Support and Analyst use the Admin dashboard's tokens exactly (`.theme-workspace` is layout-only). Admin CSS above the Task 05 block is unchanged | `src/styles/global.css`, `src/styles/theme.test.ts` |

### Test expectation updates (intentional)

Head 0006 → 0007 (`HEAD_REVISION`, linear head, offline SQL, `test_mysql_migration_0006` now asserts `HEAD_REVISION`);
tables +3, CHECKs 48 → 54, FKs 30 → 35; offline unique CHECKs 45 → 48 with four constraints re-created; analyst
permission set (matrix and the exact login list in `test_mysql_auth`); `test_no_unmask_export_or_write_route_exists`
now allows exactly one export route — under `/api/v1/analyst`, POST, with `analyst:export` and CSRF — plus the export
history list, and still forbids unmask routes and non-GET data routes; the routing test for "non-admin workspace" uses
the fraud role (the analyst moved to `/analyst/*`); the Admin e2e expects schema revision `0007`. No test was removed
or skipped.

### Limitations (real)

* **No AI model is configured** (`GROQ_API_KEY` unset): natural language uses the labelled deterministic fallback (only a
  few phrasings); the assistant reports "model not configured". The model path is tested only with recording fakes and
  a stubbed HTTP client — no real external request was made.
* The SQL subset is deliberately small: no subqueries, CTEs, UNION, window functions, CASE, arithmetic or string
  functions, RIGHT/FULL/CROSS joins. Rejected rather than weakened.
* Small-group protection is a fixed threshold (5) per group. Differencing across queries is limited because every
  filter / group / aggregate column must already be visible unmasked to the analyst, but there is no query-auditing
  model beyond that, rate limits and the inference-risk notifications.
* Result-grid sorting and filtering run in the browser on the already-masked rows of one result (≤ 1000 rows).
* Temporary grants apply only to the record-detail view, never to SQL results or exports.
* "Saved query invalidated" notifications are created when an invalid saved query is run (the list shows validity
  under the current policy at any time); there is no push at the moment an administrator changes a policy.
* `nishjay_dev` has no business data and no analyst policy rules, so the analyst pages show honest zero / "no policy"
  states until an administrator imports data and adds rules (read and, separately, export rules).
* Visual theme alignment is verified by stylesheet tests and component tests; no browser screenshots or browser
  automation were run.

---

## 0.00 Task 05 — Customer Support Agent workspace

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Baseline (`57c77af`, clean tree) | Task 04 recorded backend 1026 passed, frontend 101/101; dev and test at `0005` |
| Backend `pytest --require-mysql` (final run) | **1096 passed**, 0 failed, 0 errors, exit 0, 13 min 27 s (1026 + 70 new). An earlier full run took 3 h 6 min and had **1 failure**: `test_mysql_schema.py::test_migration_creates_all_tables_innodb_utf8mb4` still expected the 0005 table set / CHECK and FK counts (fixed: +4 tables, CHECKs 33 → 48, FKs 17 → 30). Its slowness was not reproduced (the rerun's slowest test took 18 s; it overlapped with frontend builds and a database dump) |
| Defect found by the new tests | The first CHECK constraints for dual approval were not NULL-safe (a CHECK that evaluates to UNKNOWN passes, so a grant after ONE approval was accepted). Rewritten with `IS NOT NULL` guards; `test_mysql_migration_0006` covers 8 invalid shapes |
| Frontend `npm test` | **127/127** on three consecutive runs (101 + 26 new) |
| `npm run typecheck` · `npm run build` | Pass · pass (existing >500 kB chunk warning only) |
| Live e2e (`npm run test:e2e`, both suites): frontend API clients → Vite proxy (5199) → FastAPI (`APP_ENV=test`, 8010) → MySQL `nishjay_test` | **16/16** (Admin 8, Support 8). First attempt: Support 8/8, Admin 7/8 (the Admin e2e still expected schema revision `0005`; updated to `0006`) |
| Development DB backup | `D:
ishjay-task01C-auth-foundationackups
ishjay_dev_rev0005_20261030_032719.sql` (40,019 bytes, `mysqldump --single-transaction`, 16 tables, "Dump completed" marker; tables in dump = live tables). Not restore-tested this time (restoring into `nishjay_test` was not done; the upgrade from 0005 with data kept is covered by `test_mysql_migration_0006`) |
| `nishjay_dev` migration | `0005 → 0006 (head)`, `alembic check`: no drift. Four new tables empty. Between the backup and the upgrade a developer backend on port 8000 (not started by this task) recorded a sign-in (audit 31 → 33, sessions 12 → 13; login attempts 16 → 12 by the 24 h purge). The migration touches none of those tables |
| `nishjay_test` | `0006 (head)` (reset by the suite and the e2e harness) |
| `git diff --check`; secret / forbidden-file scan of the diff and new files | Clean |

### What it is

| Piece | Where |
|---|---|
| Migration **0006** (additive): `support_tasks`, `support_task_notes` (links `crm_notes` rows to tasks; `crm_notes` unchanged), `notifications`, `temporary_access_requests` with NULL-safe CHECK constraints (no self-approval, distinct approvers, no grant without two approvals, grant 1 s–30 min); 10 audit event types; guarded downgrade | `alembic/versions/20261030_0006_support_workspace.py`, `app/models/support.py` |
| Permissions: `support:work` (support only; support no longer has `workspace:view`), `support_tasks:manage` and `access_requests:approve` (admin only) | `app/auth/permissions.py` |
| Assignments, notes (into `crm_notes`, never completing a task), completion, follow-ups, overview, own activity; admin task assignment with notification | `app/services/support.py` |
| Schema discovery, masked search (search/sort only on fields visible unmasked: engine filter rule), record detail with per-field explanations, grant values | `app/services/records.py`, `ProtectedDataService.search/get_many` |
| Blind checks: 5 code-defined, versioned rules; Boolean only; assignment scope; rate limits; audited | `app/services/blind_check.py` |
| Temporary access with dual approval, row-locked decisions, server-clock expiry on every read, revocation | `app/services/access_requests.py` |
| Persisted notifications (references only) | `app/services/notifications.py`, `/api/v1/notifications` |
| AI privacy gateway: detect → tokenise → re-scan (fail closed) → model (Groq if `GROQ_API_KEY`; else nothing sent) → validate → masked restoration → review | `app/services/ai_gateway.py` |
| Routes | `app/api/routes/support.py`, `notifications.py`, `admin_support.py` |
| Frontend: six support sections in a navy/teal theme scoped to `.theme-support`, top bar with product identity, role, unread bell, profile menu; floating assistant on every section; Admin pages **Access Approvals** and **Support Assignments** | `src/pages/support/*`, `src/components/support.tsx`, `SupportAssistant.tsx`, `Shell.tsx`, `src/pages/admin/Approvals.tsx`, `Assignments.tsx`, `src/services/support.ts` |
| Tests: backend 5 files (support, access requests, AI gateway MySQL + unit, migration 0006, route inventory); frontend 26 tests on `src/test/fakeSupport.ts`; live e2e `src/e2e/support.e2e.ts` | |

### Test expectation updates (intentional)

Head revision 0005 → 0006 (`HEAD_REVISION`, `test_single_linear_head`, `test_mysql_migration_0005` now asserts
`HEAD_REVISION`), table inventories (+4), CHECK counts 33 → 48, FKs 17 → 30, offline-SQL unique CHECKs 30 → 45 and
`ck_audit_events_event_type` created four times, admin permission set (+2), support permission set (`workspace:view`
→ `support:work`), admin route count 25 → 30, unsafe admin routes 10 → 13, and three frontend routing tests now expect
each role's own home (`roleById(id).home`) instead of a hardcoded `/workspace` (support's home is `/support/overview`).
No test was removed or skipped.

### Limitations (real)

* **No AI model is configured** in this environment (`GROQ_API_KEY` unset): Explain/Analyze report "model not
  configured"; Draft Email uses a labelled local template. The Groq client is tested only against a stubbed
  `httpx.post`; no real model call was made. **No email service exists**: drafts can be copied, never sent.
* Name detection is **pattern-based, not NER** (honorifics, cue words, capitalised name pairs). Lower-case or
  uncued names and addresses can be missed in prompts; a capitalised sentence-initial word can be absorbed into a
  `[PERSON_n]` placeholder (over-redaction).
* Approvals need **two administrator accounts**; `nishjay_dev` has one, so requests there stay pending until a second
  administrator is created (Users & Roles). The admin approval UI exists (`/approvals`).
* A grant adds values only to a record the agent can already open through the policy (dataset permission, record
  scope and an `id` rule); it does not open a record the policy hides entirely.
* `expired` status is written when the server next sees the row (enforcement uses `expires_at` on every read).
* "Support case updated" notifications are not generated: tickets have no write path except CSV import.
* Blind checks and temporary access are limited to customers the agent has a task or ticket for.
* In `nishjay_dev` the business tables and `privacy_policy_rules` are empty, so the support pages show truthful
  empty / "no policy" states until an administrator imports data and adds rules. All data is synthetic.
* The analyst, fraud and loan workspaces and the Agent Activity Center are still synthetic (unchanged).
* No browser automation (Playwright) was run; UI behaviour is covered by component tests and the API by the live e2e.

---

## 0.0 Task 04 (Stage B, Prompt 2) — Admin dashboard integration

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Baseline at `a9daa2d` (Prompt 1 commit) | backend `pytest --require-mysql` **1007 passed**. Frontend: Prompt 1's final run at the same commit (71/71, typecheck, build) |
| Development DB backup | `D:\nishjay-task01C-auth-foundation\backups\nishjay_dev_rev0004_20261029_231457.sql` (29,134 bytes, `mysqldump --single-transaction`, all 13 tables, revision 0004, "Dump completed" marker). **Restore verified** into the disposable `nishjay_test`: identical row counts. The `0004 → 0005` upgrade was **rehearsed on that copy**: all rows kept, `alembic check` no drift |
| `nishjay_dev` migration | `0004 → 0005 (head)` with the normal Alembic config; `alembic check`: no drift. Before → after: users 1 → 1, roles 5 → 5, sessions 6 → 6, login attempts 8 → 8, audit events 15 → 15, business tables 0 → 0, policy rules 0 → 0; three new empty tables. Never reset, dropped or downgraded |
| Backend `pytest --require-mysql` (final; no backend file changed afterwards) | **1026 passed**, 0 failed, 0 skipped (1007 + 19 new) |
| Frontend `npm test` (final) | **101/101** on three consecutive full runs (71 before + 30 new; the old mock-value Overview test replaced) |
| `npm run typecheck` · `npm run build` | Pass · pass (existing >500 kB chunk warning only) |
| Live e2e (`npm run test:e2e`): the frontend API client → Vite dev proxy → FastAPI (`uvicorn app.main:create_app --factory --reload`, `APP_ENV=test`) → MySQL `nishjay_test` | **8/8**, twice (fresh database, then a re-run on the same data) |
| Alembic | dev and test at `0005 (head)`; `alembic check` no drift on both |
| `git diff --check`; secret and forbidden-file scan of the diff and of `dist/` | Clean (only `<placeholder>` text in the docs) |

**Incident during the live check (disclosed):** the first e2e attempt reached a developer backend that was already
running on port 8000 against `nishjay_dev` (the e2e uvicorn had correctly refused to start because of the
DATABASE_URL/TEST_DATABASE_URL cross-check). It wrote **one** `login_failed` audit row (`unknown_account`, id 16) and
one `login_attempts` row to `nishjay_dev`, nothing else. They were left in place (the audit log is append-only). The
harness now uses its own port (8010), refuses to start if that port is busy, runs with `APP_ENV=test`, and the e2e test
refuses to run unless the backend reports `environment: test`. Later dev rows (ids 17–19, 18:52–18:53 UTC; one new
session) are the dev administrator's own sign-ins through that server, not the e2e run.

### What changed

| Area | Where |
|---|---|
| **Staff-reference validation** (mandatory fix): assignee → support, CRM author → support, loan officer → loan, KYC verifier → admin; the user must be active; empty allowed where the column is nullable; checked at upload and again inside the import transaction; a users FK without a rule fails closed at startup. Mapping taken from `app/seed/synthetic.py` and the record scopes | `app/services/csv_import.py` (`STAFF_ROLES`), `app/services/datasets.py` |
| New endpoint `GET /admin/pii-findings`; dataset list `q` (literal search) and `pii_scan_status` filters; `allowed_roles` in the import format | `admin_datasets.py`, `schemas/admin.py` |
| API client: query strings, raw CSV bodies, safe error `details` | `src/services/api.ts` |
| Typed Admin client, data hook, shared Admin UI kit | `src/services/admin.ts`, `src/services/useApi.ts`, `src/components/admin.tsx` |
| Pages: Overview (rewritten on real data), Datasets, PII Discovery, Policy Studio, Users & Roles, Access Requests, Audit History | `src/pages/admin/*` |
| Navigation and guards for the new pages; admin bell shows real denied/failed events; admin search covers pages only; sidebar health from `/admin/health` | `src/data/roles.ts`, `src/App.tsx`, `src/components/Shell.tsx` |
| Removed the Overview's mock `SCHEMA`, `ACTIVITY`, `ACTIVE_POLICIES` | `src/data/mock.ts` |
| Styles: additive block only (no existing rule changed) | `src/styles/global.css` |
| Tests: staff references (11 MySQL + 2 unit), search and findings (6 MySQL), Admin pages (24) and Overview (5) against an in-memory Admin API fake, API client (3), live e2e (8) | `backend/tests/...`, `src/pages/admin/*.test.tsx`, `src/test/fakeAdmin.ts`, `src/e2e/admin.e2e.ts`, `backend/scripts/e2e_server.py` |

**F-18 root cause found and fixed** (pre-existing flaky routing test): a guard's `<Navigate>` redirects in an effect
after the session check, and the test read the path synchronously once the check was gone. Measured: 1/10 runs failing
at `a9daa2d`, 4/10 with this task's Shell changes, and after the fix (same expected path, awaited) 12/12 isolated runs
and 3/3 full-suite runs pass. Test intent unchanged.

### Test expectation updates (intentional)

`src/pages/admin/Overview.test.tsx` asserted the removed mock values; it now asserts the API's values. Admin route
count 24 → 25 (`GET /pii-findings`). Admin permissions added to the frontend test fake. No test was removed or skipped.

### Limitations (real)

* The Agent Activity Center, the AI assistant and the non-admin workspaces remain simulated. Security alerts,
  incidents, emergency-unmask approvals and exports have no backend and are shown as unavailable.
* The Admin pages are covered by component tests (fake API), and the live e2e drives the real API with the frontend's
  own client through the Vite proxy. **No browser automation** (e.g. Playwright) was run, so rendering against the
  live server was not machine-checked in a real browser.
* The administrator cannot read customer ids without a policy rule (by design), so `customer_id` values for CSVs must
  be known from elsewhere.
* Everything in §0.1 Limitations still applies except the staff-reference item.

---

## 0.1 Task 04 (Stage B, Prompt 1) — Admin backend foundation

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Baseline before Task 04 (`e27ed1c` + the uncommitted Task 03 test-reset fix, committed first as `63e0f86`) | backend `pytest --require-mysql` **788 passed**. Dev DB `nishjay_dev` at **0004 (head)**, `alembic check`: no drift. Frontend `npm test` 71/71, typecheck and build pass |
| Backend `pytest --require-mysql` after Task 04 | **1007 passed**, 0 failed, 0 skipped (788 existing + 219 new: 99 unit, 120 MySQL), 8 min 51 s |
| Unit suite only | **702 passed** (603 existing + 99 new) |
| Migration 0005 on the `_test` DB: upgrade, `alembic check` (no drift), guarded downgrade, `allow_data_loss` downgrade, re-upgrade, upgrade from 0004 keeping rows | Pass |
| Development DB `nishjay_dev` | Left at 0004 during Prompt 1; **upgraded to 0005 in Prompt 2** after a verified backup (§0) |
| Frontend (no frontend file changed) | `npm test` **71/71**, `npm run typecheck` and `npm run build` pass (existing >500 kB chunk warning only) |
| Independent security review of the diff | 3 medium, 7 low findings. Fixed: import-failure write racing a completed import (re-lock + status guard), preview showing classified text only pattern-sanitised (now fully masked), incomplete formula-injection rule (`+`/`-` prefixes), dedupe defeated by re-encoding (now a digest of the parsed rows), raw `IntegrityError` text reaching logs, zero-width/lookalike characters in cells, names and staff emails, `import_attempts` overflow. Regression tests added for each. Remaining low items are listed under Limitations |

### What it is

| Piece | Where |
|---|---|
| Dataset registry (`datasets`, `dataset_pii_findings`, `dataset_staging_rows`), migration **0005** | `app/models/datasets.py`, `alembic/versions/20261029_0005_dataset_registry.py` |
| CSV validation, controlled column mapping (six business tables only, derived from the models + CHECK mirror), PII scan aggregation, preview masking (pure) | `app/services/csv_import.py` |
| Two-phase upload → import, dedupe, retry, rollback, discard | `app/services/datasets.py`, routes `app/api/routes/admin_datasets.py` |
| Policy administration (reuses `parse_rule`, catalog, record scopes; no delete; effective without restart) | `app/services/policy_admin.py`, routes `admin_policies.py` |
| Staff accounts (reuses `Passwords`, roles table, session revocation; self/last-admin protection) | `app/services/user_admin.py`, routes in `admin.py` |
| Overview, activity, health, access requests, filtered audit events (persisted data only; `unavailable` list) | `app/services/monitoring.py`, routes `admin_monitoring.py`, `admin.py` |
| New permissions `datasets:manage`, `policies:manage`, `users:manage` (admin only); `overview:view` now backs real APIs | `app/auth/permissions.py` |
| `AuditWriter.record_in`: admin changes and their audit row commit in one transaction (fail closed) | `app/auth/audit.py` |
| Safe 422 bodies (no echoed input) extended to `/api/v1/admin`; `ApiError.extra` for `errors` / `ref_id` | `app/main.py`, `app/core/errors.py` |
| Settings `DATASET_MAX_UPLOAD_BYTES` (2 MiB), `DATASET_MAX_ROWS` (5000) | `app/core/config.py`, `.env.example` |

API contract: backend README, [Admin backend](backend/README.md#admin-backend-task-04). OpenAPI at `/docs` lists all 24 admin
operations. **Integration point for the Admin UI (Prompt 2):** `GET /api/v1/admin/overview` and `/activity` replace
`SCHEMA`, `ACTIVITY` and `ACTIVE_POLICIES` in `src/data/mock.ts`; `INCIDENTS` and `PENDING_APPROVALS` have no backend
and are reported in `overview.unavailable`.

### Test expectation updates (intentional)

Head revision `0004` → `0005` (`test_models_and_migrations`, `test_mysql_schema`, `test_mysql_privacy`, `test_mysql_reset`
via `HEAD_REVISION`), table inventories (+3 tables), CHECK counts 28 → 33 and FKs 13 → 17, `ck_audit_events_event_type`
now created three times in the offline script, admin permission set (+3), admin route count 2 → 24. No existing test
was removed or skipped.

### Limitations (real)

* **Staging rows hold plaintext personal data** until import or discard, with no automatic expiry (no TTL job yet).
* ~~Imports may set staff references to any existing user~~ **Resolved in Prompt 2** (§0): the referenced user must be
  active and hold the column's role.
* Uniqueness is pre-checked case-insensitively; MySQL's `utf8mb4_0900_ai_ci` also ignores accents, so an accent-only
  duplicate is caught by the INSERT and reported as a generic `import_failed` (nothing imported).
* PII detection is the deterministic pattern baseline (not NER): names and addresses in free text are not found.
* Imported data cannot be removed through the API (by design; deleting business records is out of scope).
* Request bodies of JSON endpoints have no app-level size limit (Pydantic field limits apply after parsing); put a
  reverse-proxy body limit in front in production. CSV uploads are capped by the app.
* The 0005 downgrade with `allow_data_loss` deletes the Task 04 audit events before its (non-transactional) DDL; take a
  backup first. Offline (`--sql`) downgrades skip the data check, as in 0003/0004.
* Access requests are the engine's `data_access` decisions; there is no request/approval workflow, incident detection or
  export endpoint, and the overview says so instead of showing numbers.

---

## 0.2 Task 03 — Privacy protection services

### Verification (Windows 11, Python 3.12.5, MySQL 8.0.40, Node 22.6.0, npm 10.8.2)

| Check | Result |
|---|---|
| Baseline before Task 03 (commit `a09f800`) | backend `pytest --require-mysql` **581 passed**. Frontend `npm test` **70 passed, 1 failed**: the known flaky `App.routing.test.tsx` › `%s is kept out of admin pages and lands on /workspace` (`App.routing.test.tsx:45`, F-18) on code that Task 03 does not touch. Typecheck and build pass |
| Backend `pytest --require-mysql` after Task 03 | **780 passed**, 0 failed, no warnings (581 existing + 199 new: 138 unit, 61 MySQL) |
| Final confirmation re-run (after docstring-only edits) | **Incomplete: environment outage.** The MySQL80 Windows service stopped during the run (cause unknown: its error log needs administrator rights, and this session could not restart the service). 667 passed (603 unit + 64 MySQL), then 115 errors, all `2003 Can't connect to MySQL server`. The unit suite passes (603) on the final code. **Re-run `python -m pytest --require-mysql` after starting MySQL80** |
| All 581 Task 02 test IDs still present | 581/581 (collected from a worktree of `a09f800` and compared) |
| Mutation check (7 planted defects): record scope ignored; filter-visibility check skipped; `sanitize` returning raw text; `SELECT` of every column; validation errors echoing input; plaintext instead of mask; service permission check skipped | **All 7 caught** |
| Migration 0004 on the test DB: upgrade, `alembic check`, guarded downgrade, re-upgrade | Pass |
| Development DB `nishjay_dev` | **0002 → 0003 → 0004 (head)**, `alembic check`: no drift. Before each step: `mysqldump` backup, restored into the disposable test DB, row counts compared, migration rehearsed on the copy. All existing rows kept (users 1, roles 5, sessions 4, login attempts 6, audit events 10; business tables were and are empty). Backups are outside the repository in `D:\nishjay-task01C-auth-foundation\backups\` |
| Real server against the dev DB | Starts; `/health/db` ok; data endpoints return 401 without a session; OpenAPI lists the 12 data routes |
| Frontend after Task 03 (frontend byte-identical to `c36f7dc`) | Full `npm test` **71/71** (one run). Reruns of the F-18 test group alone (`-t "kept out of admin pages"`): run 1, made while the backend suite was running, had **1 failure** (`fraud is kept out of admin pages and lands on /workspace`); run 2 passed 4/4. Still pre-existing load-dependent flakiness (F-18), not fixed. `npm run typecheck` and `npm run build` pass |

### What it is

| Piece | Where |
|---|---|
| Protected-data service: dataset permission → record scope → `PrivacyEngine.protect_query` (decide, `SELECT` only allowed columns, mask, one audit event) → typed result | `app/services/protected_data.py` |
| 12 read-only endpoints (list + by id for 6 resources), explicit response allowlists, strict query models (unknown parameters → 422), bounded pagination | `app/api/routes/data.py`, `app/schemas/data.py` |
| Dataset permissions per role (they grant no field) | `app/auth/permissions.py` |
| `PrivacyEngine.protect_query`; reasons `filter_not_permitted`, `data_unavailable`, `not_found` | `app/privacy/engine.py` |
| Deterministic detection (email, phone, Luhn card, Verhoeff Aadhaar, PAN, account-like runs, `CUS-` refs) and the `sanitize` strategy | `app/privacy/detection.py`, `strategies.py`, `catalog.py` |
| Migration 0004: `sanitize` strategy (column widened, CHECK replaced) | `alembic/versions/20261029_0004_sanitize_strategy.py` |
| DEMO policies for local development (refuses production and non-empty tables) | `app/privacy/demo_policies.py` |
| Luhn/Verhoeff moved out of the seed module so the detector can reuse them | `app/core/checksums.py` |

**Protected resources:** customers, transactions, support tickets, loans, KYC documents and CRM notes. These are
all six business tables, and no other route reads them. They are protected **at the API**; the UI does not use them yet.

| Dataset | Roles with access (`*:read`) | Record scope |
|---|---|---|
| customers | admin, support, analyst, fraud, loan | all rows |
| transactions | support, analyst, fraud | all rows |
| support_tickets | support | assigned to the caller, or unassigned |
| loans | loan, analyst | loan: assigned to the caller, or unassigned; analyst: all rows |
| kyc_documents | admin, fraud, loan | all rows |
| crm_notes | support | all rows |

**Fields:** none by default. `privacy_policy_rules` is empty after migration, so every data request returns 403 until a
data owner adds rules (`backend/README.md` › *Policies*). The development-only DEMO rule set (152 read rules, every
field of each permitted pair, with no export rules and no unmasked account, card or document numbers or notes) is **not
loaded** in `nishjay_dev`. No production policy exists.

**How it connects:**
1. The session identifies the user and their database role.
2. The dataset permission (`require_permission`) admits the role to the endpoint.
3. The record scope filters rows in SQL. Out-of-scope ids get the same 404 as missing ones.
4. The privacy engine decides each field (default deny), and the SQL selects only the allowed columns.
5. Values are masked per rule; free text under `sanitize` has detected identifiers replaced.
6. One `data_access` audit event is written per request.

If the policy store, database or audit write fails, the response is 503 with no data. If one value fails to mask,
that value becomes `[REDACTED]`. A filter on a field the caller cannot see unmasked returns 403, and a lookup by id is
treated as a filter on `id`. Export is always denied.

### Test expectation updates (intentional)

- **Permission matrix:** `test_role_permission_matrix` and the analyst login body now expect the new `*:read`
  permissions as exact sets.
- **Head revision:** 0003 → 0004 (3 tests).
- **Offline SQL:** `ck_privacy_policy_rules_strategy` is now created twice (0003, then 0004), so 25 unique plus 3
  re-created CHECKs.
- **Free-text strategies:** the free-text strategy set gains `sanitize`; the test still asserts "never `partial`" and
  that `sanitize` is limited to text kinds.

No test was deleted, skipped or weakened.

### Limitations (real)

- The UI still shows bundled mock data with browser-side masking (S-4, F-11). Connecting pages to the API is a later task.
- Detection is regex plus checksums, **not NER**. Names, addresses and other unstructured personal data inside notes are
  **not** detected, so `sanitize` leaves them visible (F-19).
- Policies are managed with SQL or the DEMO loader. There is no policy administration API or UI, and rule changes are
  not audited (F-17).
- No export, unmask or two-person approval endpoint exists.
- Offset pagination is capped at offset 10 000.
- The `fields` metadata reports the configured strategy even when one value fell back to `[REDACTED]`.

---

## 0.3 Task 02 — Deterministic privacy engine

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
| GET | `/api/v1/{customers,transactions,support-tickets,loans,kyc-documents,crm-notes}[/{id}]` | `<resource>:read` + record scope + field policy (Task 03, §0.2) |

Admin: `session:read`, `overview:view`, `agents:view`, `audit:read`, `sessions:revoke`, `customers:read`, `kyc_documents:read`.
Support: `session:read`, `workspace:view`, `customers:read`, `transactions:read`, `support_tickets:read`, `crm_notes:read`.
Analyst: `session:read`, `workspace:view`, `customers:read`, `transactions:read`, `loans:read`.
Fraud: `session:read`, `workspace:view`, `customers:read`, `transactions:read`, `kyc_documents:read`.
Loan: `session:read`, `workspace:view`, `customers:read`, `loans:read`, `kyc_documents:read`.
Dataset permissions grant no field: each field still needs an explicit policy rule.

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
| S-4 | Raw synthetic records in the bundle; masking in the browser | **Partly addressed.** The API now serves all business data only through the privacy engine (Task 03), but the UI does not call it yet and still masks bundled mock data in the browser |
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
| S-19 | **New (Task 03):** free-text `sanitize` relies on pattern detection; names and other unstructured personal data in notes pass through | Open: use `redact` or no rule where that matters; an NER detector can be added behind `Detector` |
| S-20 | **New (Task 03):** policy rules are edited with SQL (no admin API); rule changes are not audited, and the runtime account can change them (see S-10) | Open (policy administration task) |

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
- **F-19:** detection covers fixed-shape identifiers only (see `backend/README.md` › *Free text*). Ambiguous digit runs are labelled with a best-guess category and `requires_review`.
- **F-20:** the frontend still uses `src/data/mock.ts` and `services/masking.ts`; no page calls the Task 03 endpoints.
- **F-18 (new, pre-existing):** `App.routing.test.tsx` › `<role> is kept out of admin pages…` (seen for `loan` and `fraud`) fails intermittently under full-suite load on Windows (seen in 1–2 of 5 full runs; 6/6 when run alone). The test asserts the path right after `settled()`. Frontend code is unchanged since Task 01C.
