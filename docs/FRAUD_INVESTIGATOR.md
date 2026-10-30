# Fraud Investigator workspace (Task 08)

The Fraud Investigator workspace is where an investigator works fraud cases. It lets them:

- inspect authorised evidence;
- run the approved investigation workflow on a ticket, individually or as a sequential batch, and follow it live;
- look up company policy in a Knowledge Base;
- request temporary access to masked evidence;
- record final decisions.

The backend controls all of it: evidence access, masking, eligibility, execution, resolution and auditing.

**Related documents:**

- [`INVESTIGATION_AGENT_ARCHITECTURE.md`](INVESTIGATION_AGENT_ARCHITECTURE.md): the worker, workflow, checks, events and safeguards.
- [`KNOWLEDGE_BASE_RAG.md`](KNOWLEDGE_BASE_RAG.md): document ingestion and retrieval.
- [`FRAUD_DEMO.md`](FRAUD_DEMO.md): the judge demonstration.

## Role and permissions

The role is `fraud` ("Fraud Investigator"), one of the five existing roles. There is no new authentication system. Permissions are defined in `app/auth/permissions.py` and resolved on the server from the role of the session's user.

| Permission | Who | Allows |
|---|---|---|
| `fraud:work` | fraud | Workspace reads: overview, own and unassigned tickets, records, masking, access requests, AI, activity |
| `fraud:execute` | fraud | Request, cancel or retry an investigation run on an **own, eligible** ticket |
| `fraud:batch_execute` | fraud | Validate and run a sequential batch of own, eligible tickets |
| `fraud:resolve` | fraud | Record the final decision (confirmed fraud or false positive) on an own ticket in human review or escalation |
| `knowledge:view` | fraud, admin | List documents and retrieve passages the role may see |
| `knowledge:manage` | fraud, admin | Upload, reprocess and archive documents |
| `fraud_cases:manage` | admin | Create tickets from alerts, assign them, change priority (oversight) |

Dataset read gates for `fraud`:

- customers, transactions, accounts, fraud_alerts and kyc_documents, as before;
- **plus loans and support_tickets**, which are related evidence.

A gate grants no field by itself: each field still needs an explicit policy rule. The demo matrix (`python -m app.demo policies`) adds 63 fraud-investigator rules:

- transactions and alerts are visible unmasked, because the deterministic checks compute on them;
- names, phone, email, account and card numbers are masked;
- income and credit score are not visible;
- free text is sanitised;
- there are no export rules.

**Assigning the role.** Nothing grants the role automatically. Create an investigator explicitly; the password is entered at a hidden prompt:

```powershell
python -m app.cli create-user --email investigator@yourbank.example --name "Investigator Name" --role fraud
```

**What the backend enforces:**

- **Every route:** the permission is checked on every request, and the CSRF token plus a trusted Origin are required on every write.
- **Ticket visibility:** an investigator sees tickets assigned to them and the unassigned queue. Anyone else's ticket returns 404.
- **Execution:** only the assignee can run a ticket. Eligibility is re-checked at request time and again when the worker starts the run.
- **Event streams:** visibility is re-checked on every poll of the stream.
- **Administrators:** they see every ticket for oversight, but have no execute or resolve permission.
- **Other roles:** Support and Analyst get 403 on every fraud and Knowledge Base endpoint.

## Sidebar: seven sections

1. **Overview**
   - Six server-derived KPIs:
     - open cases;
     - critical alerts;
     - investigations in progress;
     - awaiting human review;
     - agent resolved;
     - escalated.
   - Five charts:
     - fraud alert trend per month;
     - cases by severity;
     - investigation outcomes;
     - fraud categories;
     - agent executions over 14 days (resolved, human review, failed).
   - Alert-derived groups below the small-group threshold (5) are withheld and shown as hidden.
   - A recent-investigations list with an Open action.
2. **Customer Records**
   - Choose the database, table, permitted search field and sort. There is no SQL.
   - Masked grid, with the masking strategy shown on each column.
   - Record drawer:
     - a field-level explanation for every field;
     - any active temporary grants;
     - related accounts, transactions, fraud alerts, loans and support cases, each read through the policy.
   - With a ticket attached (`?case=`), the list is limited to that ticket's customer. A record outside it returns 404 `not_linked`.
3. **Investigation Tickets**
   - Filters: search, priority, eligibility, status, assignment, date range and category.
   - Ticket table with an eligibility label and explanation on each row.
   - Multi-select.
   - A ticket drawer: evidence, timeline, executions, resolutions, claim and decision.
   - The **execution panel** and the **batch panel** open inside the same page, so the table stays visible.
   - There is no separate workflow page.
4. **Knowledge Base**
   - Upload several files, one request per file.
   - Category, status and search filters; status counts.
   - Document drawer: metadata, versions, upload and processing history, indexed passages.
   - Reprocess and archive actions.
   - A retrieval test that shows exactly the passages an investigation would cite.
5. **Masking & Access**
   - *Effective Masking*: the saved policy per field, an example, query / filter / aggregate / export flags, an explanation and when the policy was last updated.
   - *Access Requests*: the existing dual-approval engine, with a case-aware form (ticket, table, record, fields, business reason, evidence purpose).
6. **AI Assistant**
   - Eight modes:
     - explain ticket;
     - summarise evidence;
     - explain checks;
     - company policy;
     - why human review;
     - summarise history;
     - explain resolution;
     - next permitted step.
   - Calls go through the existing privacy gateway.
   - The cited sources shown are the passages the server actually retrieved.
   - A floating assistant appears on every page.
7. **Notifications & Activity**
   - The persisted notifications.
   - *My Activity* from the audit log, filterable by action, source, outcome and date.

The shell is the same as for Admin, Support and Analyst: the NISHJAY logo, a "Fraud Investigator" role chip, the Admin dark-green tokens, the bell with an unread count, the profile menu and responsive layout. There are no new colours.

## Ticket lifecycle

One ticket (`fraud_cases`) per fraud alert. The customer and transaction are read through the alert, not copied.

| Status | Meaning |
|---|---|
| `open` | Created from an alert; not executed yet |
| `queued` | An execution was requested; waiting for the worker |
| `running` | The worker is executing the workflow |
| `awaiting_evidence` | Required evidence is missing or masked for the investigator's role |
| `human_review` | Risk indicators, a contradiction or a policy condition require a human |
| `escalated` | Strong indicators: the risk score reached the escalation threshold |
| `agent_resolved` | Closed by the workflow; every automated-resolution condition held |
| `failed` | The run failed safely (error, timeout or interruption); retry is allowed up to `INVESTIGATION_MAX_RETRIES` |
| `closed` | Decided by the investigator (confirmed fraud or false positive) |

Allowed transitions are listed in `app/fraud/rules.py` (`TRANSITIONS`) and enforced in every update:

- `open`, `failed` or `awaiting_evidence` → `queued` → `running`;
- `running` → an outcome;
- `queued` or `running` → back to the prior status when cancelled;
- `human_review` → `closed` or `escalated`;
- `escalated` → `closed`.

`agent_resolved` and `closed` are terminal.

## Eligibility labels (computed on the server)

The checks run in order, and the first match decides the label. Priority never makes a ticket eligible.

| Label | Reasons |
|---|---|
| **Blocked** | Already queued or running; terminal status; retry limit reached; not assigned to you; unassigned (claim it first); role cannot execute |
| **Human Required** | Ticket in human review or escalation; critical severity; alert type needs location or device data the system does not hold (`geo_anomaly`, `new_device`) |
| **Awaiting Evidence** | No linked transaction; a required evidence field is masked or denied for the investigator's role |
| **Agent Executable** | None of the above |

**Required evidence fields:**

- `fraud_alerts`: id, customer_id, transaction_id, alert_type, severity, detected_at
- `transactions`: id, customer_id, amount, status, occurred_at, txn_type

The Execute button exists only on Agent Executable rows. A direct API call for any other ticket gets **409** with the reason code, and the refusal is audited.

## Notifications

All notifications are built from references only, never values:

- ticket assigned, priority changed;
- execution started, completed, failed;
- human review required, evidence missing;
- batch started, batch completed, batch completed with failures;
- temporary access requested, approved, rejected or expired (the existing engine);
- Knowledge Base document indexed, document failed.

## Configuration (`backend/.env`, all optional)

| Variable | Default | Meaning |
|---|---|---|
| `INVESTIGATION_WORKER` | `auto` | `auto`: in-process worker except under `APP_ENV=test`. `embedded`: always. `external`: only `python -m app.fraud` executes. |
| `INVESTIGATION_POLL_SECONDS` | `1.0` | How often an idle worker checks the queue |
| `INVESTIGATION_TIMEOUT_SECONDS` | `120` | Deadline for one execution |
| `INVESTIGATION_STALE_SECONDS` | `90` | A running execution without a heartbeat for this long is marked `interrupted` |
| `INVESTIGATION_MAX_RETRIES` | `3` | Failed runs per ticket before it is blocked |
| `INVESTIGATION_MAX_BATCH` | `50` | Tickets per batch |
| `INVESTIGATION_STEP_DELAY_MS` | `0` | Optional pause between steps so live progress can be followed in a demo. It only spaces real events; it creates none. |
| `KNOWLEDGE_MAX_UPLOAD_BYTES` | `10485760` | Maximum upload size |
| `KNOWLEDGE_MAX_PAGES` | `300` | Maximum PDF pages |
| `KNOWLEDGE_CHUNK_CHARS` / `KNOWLEDGE_CHUNK_OVERLAP` | `1200` / `150` | Passage size and overlap |
| `KNOWLEDGE_EMBEDDING_PROVIDER` | `hashing-bm25` | The only implemented retriever (see the RAG document) |

## Implemented and not implemented

**Implemented:**

- every item described above, tested against MySQL (`tests/mysql/test_mysql_fraud.py`), in the UI (`src/pages/fraud/Fraud.test.tsx`) and live end to end (`src/e2e/fraud.e2e.ts`).

**Not implemented (future work):**

- **External bank intelligence:** no card-network or device feeds. Location and device checks honestly report "not applicable".
- **Neural embeddings:** none (see the RAG document).
- **Calibrated probabilities:** none. The risk score is a documented weighted sum.
- **Notifications by email or push:** none.
- **Multiple investigators on one ticket:** a ticket has one owner.
