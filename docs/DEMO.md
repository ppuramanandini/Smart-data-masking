# NISHJAY — Integrated BFSI demo (Task 07)

Everything in this demo is **synthetic**. No real customer, account, card, Aadhaar or PAN data is used or downloaded.

- Every email address ends in `@example.test`.
- Card numbers use the `400000` test prefix.
- Aadhaar-shaped numbers deliberately fail the Verhoeff check.
- PAN-shaped values use `Z` as the holder type.
- Every reference carries a `D` demo marker (`CUS-D0001`, `ACC-D00001`, `TXN-D000001`, …).

## 1. Data model

| Dataset | Table | Rows generated | Notes |
|---|---|---|---|
| Customers | `customers` | 100 | name, phone, email, account and card number, balance, segment, risk level |
| Accounts | `accounts` *(new, migration 0008)* | 130 | 1–2 per customer; savings / current / salary / fixed deposit; balance ≥ 0 |
| Transactions | `transactions` | 1 500 | UPI, card, NEFT, IMPS, ATM, branch; INR; about 230 anomalous (flagged) |
| Loans | `loans` | 100 | personal / home / auto / education / business; income and credit score; officer assigned |
| Fraud alerts | `fraud_alerts` *(new, migration 0008)* | 50 | linked to a flagged transaction; risk score 0–100; severity; investigation status |
| Support cases | `support_tickets` | 100 | open cases assigned round-robin to existing support agents |
| KYC documents | `kyc_documents` | 100 | verified documents name an existing administrator as verifier |

Migration `0008` is purely additive. It does the following:

- Creates `accounts` and `fraud_alerts`. Each has foreign keys to `customers`, plus `transactions` for alerts; `ON DELETE SET NULL` applies to the alert's transaction link. Each also has CHECK constraints on balance, risk score and enums.
- Widens two existing CHECK constraints so that temporary-access requests and CSV datasets may name the two new tables.

The downgrade refuses to run while either table holds rows, or while a request or dataset references the new tables.

## 2. Seeding (operator-run, never automatic)

The seed is a deterministic generator: the same seed always produces the same 2 080 rows. Nothing runs at application start. Run these from `backend/` with the venv active:

```powershell
python -m app.demo plan                                   # preview: rows generated / already present / to insert, per table
python -m app.demo seed --actor-email admin@yourbank.example          # prints the preview, refuses without --yes (exit 2)
python -m app.demo seed --actor-email admin@yourbank.example --yes    # inserts only the missing rows
python -m app.demo policies --actor-email admin@yourbank.example      # preview of the policy matrix, refuses without --yes
python -m app.demo policies --actor-email admin@yourbank.example --yes
```

What the seed guarantees:

- **Idempotent.** It inserts only references that are not yet present, so a second run inserts 0 rows.
- **Never touches existing data.** It never updates, clears or deletes existing rows, users or policy rules.
- **Refuses unsafe targets.** It refuses `APP_ENV=production`, an unknown or inactive actor (exit 3), and a database that is not migrated to head (exit 4).
- **Audited.** Every table import is recorded as `dataset_imported` under the named administrator (reason `demo_seed:<rows>`).
- **No users created.** Cases and loans are assigned only to support agents and loan officers that already exist.
- **Targets `DATABASE_URL`.** It always prints the database name before it does anything.

The policy command creates only rule keys that do not exist. A differing existing rule is reported as "kept different" and left unchanged. Each created rule goes through the same validation as Policy Studio and is audited as `policy_changed`.

> `nishjay_dev` has **not** been seeded by Task 07. Seeding it is an explicit operator decision.

## 3. Policy matrix (one engine, translated)

| Requested permission | How the existing engine expresses it |
|---|---|
| read / query | `read` ALLOW rule with a masking strategy. No rule means the field is denied (default deny). |
| filter / sort / aggregate / group | Allowed only on fields whose read strategy is `none`; masked fields cannot be computed on. |
| export | A separate `export` ALLOW rule. Read never implies export, and unmasked export of personal data is refused by the engine. |
| temporary access | Any catalog field of a dataset the role may read. Two different administrators must approve; access lasts at most 30 minutes. |

187 rules in total. A summary of the main ones:

| Field | Admin | Support (assigned customers only) | Analyst |
|---|---|---|---|
| customers.full_name | full | full | masked (`full`) |
| customers.phone | last 4 | last 4 | **denied** |
| customers.email | first letter | first letter | **denied** |
| customers.account_number / card_number | last 4 | last 4 | masked |
| customers.balance | full | **denied** | full (aggregatable) |
| accounts.balance | full | **denied** | full |
| transactions.counterparty | full | full | masked (not exportable) |
| loans.annual_income | full | dataset denied | masked |
| fraud_alerts.* | full | dataset denied | full |
| support_tickets.description, crm_notes.note_text | sanitised | sanitised | dataset denied |
| kyc_documents.document_number | last 4 | dataset denied | dataset denied |

Analyst exports cover only the non-personal fields of these datasets:

- **transactions:** type, channel, amount, status, …
- **accounts:** type, branch, status
- **loans:** type, amount, rate, term, status
- **fraud_alerts:** type, score, severity, status
- **customers:** segment, risk level

Policy Studio shows the full live matrix under **Role comparison**:

- Each field shows the Admin, Support and Analyst read rules plus the analyst export rule.
- Each rule shows its strategy and whether it allows filtering and aggregation.
- Each cell links to its rule. Hovering a rule shows its id and last update.

A rule edited there takes effect on the next request, with no restart. The MySQL tests verify this.

## 4. Second administrator (needed for the two-approver rule)

Temporary access needs **two different** administrators to approve. Create the second one explicitly. The password is entered twice with input hidden; it is never printed, logged or stored, only its Argon2id hash:

```powershell
python -m app.cli create-admin --email second.admin@yourbank.example --name "Second Admin"
```

No administrator is created silently, and no password exists in code, docs or the ZIP.

## 5. Groq through the privacy gateway

Edit `backend/.env` locally. It is ignored by Git and excluded from the ZIP:

```
GROQ_API_KEY=<your key, typed only into this file>
GROQ_MODEL=openai/gpt-oss-20b   # optional; the default. Any chat model listed by Groq's /models works
```

Restart the backend, then run **one** synthetic check:

```powershell
python -m app.demo ai-check
```

It sends a fixed synthetic prompt (made-up name and test card number) through the gateway in this order:

1. detect
2. tokenise
3. re-scan
4. model
5. validate
6. restore

It then prints each stage and the result. The key is never printed. The model sees only placeholders such as `[PERSON_1]` and `[CARD_1]`.

| Failure | What the user sees |
|---|---|
| key missing | `model_unavailable`: nothing is sent |
| invalid key (401/403) | `invalid_api_key` |
| rate limit (429) | `rate_limited` (not retried automatically) |
| unknown model (404) | `model_not_found` |
| timeout / network | `timeout` / `network_error` |

Modes:

- **Support:** explain, analyse, draft email, and *summarise*. Summarise requires an attached task; the server adds that task's case and notes, masked.
- **Analyst:** explain SQL, generate SQL, explain results, summarise, explain charts.

The automated tests use a recording stand-in, not Groq.

## 6. Judge script (about 10 minutes)

Before starting:

1. Migrate to 0008.
2. Seed the data and policies (section 2).
3. Create the second admin (section 4).
4. Give one support agent and one analyst a password with `python -m app.cli set-password --email …`.

### Scenario 1 — Same data, different visibility

1. **Admin → Data Viewer → Customers.** Open `CUS-D0001`: the name is shown in full, the phone shows only its last 4 digits, the email shows its first letter, and the balance is shown.
2. **Admin → Support Assignments.** Assign `CUS-D0001` to the support agent.
3. **Support → Customer Records.** The same customer shows a partially masked reference, last-4 phone and **no balance**. Customers not assigned to the agent are absent; opening one by URL returns *not found*.
4. **Analyst → Customer Records.** The same customer: masked name and card, **no phone or email**, balance available for aggregation.
5. **Admin → Policy Studio → Role comparison → customers.** The three columns explain why.

### Scenario 2 — Unauthorised access

1. Support opens `/admin/...` or `/analyst/...` and is sent back to its own home.
2. Support requests a customer outside its assignments by URL: 404, indistinguishable from a missing record (nothing about the customer is revealed).
3. The analyst exports a query that includes `customer_id` or `counterparty`. The export is **denied**, because those fields have no export rule, and the denial is audited.

### Scenario 3 — Temporary access

1. **Support → Masking & Access.** Request the full phone of an assigned customer for 30 minutes, giving a reason.
2. **Admin A → Access Approvals.** Approve. The request stays pending: one approval is not enough.
3. **Admin B → Access Approvals.** Approve. The phone is now visible to that agent only, until expiry.
4. **Admin → Access Approvals.** Revoke it, or let it expire. The value is masked again.
5. **Admin → Audit History.** Every step is attributed to the right person and role.

### Scenario 4 — Analyst query and export

1. **Analyst → Overview.** Shows counts and a chart from aggregated, policy-checked data.
2. Run: `SELECT severity, COUNT(*) AS n FROM fraud_alerts GROUP BY severity`. Groups with fewer than 5 rows are suppressed and counted.
3. Export a query over exportable fields as CSV: allowed and audited. Run `SELECT txn_ref, counterparty, amount FROM transactions` (counterparty is shown as `••••••`) and export it: denied, and audited as a denied `data_export`.
4. Save `SELECT segment, AVG(balance) AS avg_balance FROM customers GROUP BY segment` and run it. Then, in **Admin → Policy Studio**, deactivate the analyst `customers.balance` rule and re-run the saved query: it is now **denied**, without any restart.

### Scenario 5 — AI privacy

1. **Support → Assigned Customers → Draft Email** for a task. Then switch to **Summarize** on the same task.
2. Open **Privacy Processing**: the sanitised text contains only placeholders. With no key configured, the result honestly says *nothing was sent*.
3. With a real key, the output is restored for the agent only. The audit entry records counts and the engine, never the prompt.

## 7. Limitations

- Name detection is pattern-based, not NER. Free-text names in unusual formats may need the sanitise strategy to be caught.
- The Analyst and Support pages show synthetic data only after an operator seeds it.
- The demo seed does not create users. Without support agents, cases stay unassigned.
- "Policy version" is shown as each rule's id and last-update time. Rules are not versioned as a set.
- Temporary access is limited to the 30-minute maximum. There is no extension: a new request needs new approvals.
