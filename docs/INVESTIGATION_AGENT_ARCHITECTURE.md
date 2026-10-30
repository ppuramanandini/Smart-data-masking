# Investigation agent architecture (Task 08)

The investigation "agent" is a **versioned, deterministic workflow run by a backend worker**. A language model takes no part in any decision:

- no database access for the model;
- no tools;
- no ability to change a ticket.

The model is reachable only through the AI Assistant, which goes through the existing privacy gateway and can only explain.

```
browser ──POST /fraud/cases/{id}/execute──▶ API: lock case, re-check eligibility, insert execution (queued), event #1
                                                │ (one transaction; UNIQUE active_case_id; idempotency key)
worker  ──SELECT … FOR UPDATE SKIP LOCKED──▶  claim → running → evidence → knowledge → checks → evaluation → finalize
                                                │ each step: heartbeat + events in their own transaction
browser ◀──GET …/events (Server-Sent Events)── persisted events, replayed after a reconnect (Last-Event-ID)
```

## Components

| Module | Role |
|---|---|
| `app/fraud/rules.py` | Lifecycle, eligibility, configuration, checks and evaluation. Pure functions. |
| `app/fraud/cases.py` | Ticket visibility, listing with eligibility, detail and timeline, claim, decisions, admin creation and assignment, overview |
| `app/fraud/executions.py` | Run requests, idempotency, cancel, event append and replay, batches (validate, start, advance, pause / resume / cancel, summary) |
| `app/fraud/worker.py` | `InvestigationWorkflow` (the five steps) and `InvestigationWorker` (claim, run, recover, background loop) |
| `app/fraud/knowledge/*` | Knowledge Base ingestion and retrieval |
| `app/fraud/assistant.py` | Builds AI Assistant context on the server, then calls the privacy gateway |
| `app/api/routes/fraud.py`, `knowledge.py`, `admin_fraud.py` | HTTP API, including the SSE streams |

**Persistent state (migration 0009):**

- `fraud_cases`, `fraud_case_events` (timeline);
- `investigation_executions`, `investigation_events`, `investigation_checks`;
- `investigation_batches`, `investigation_batch_items`;
- `fraud_case_resolutions`;
- `knowledge_documents`, `knowledge_files`, `knowledge_chunks`;
- `temporary_access_requests.fraud_case_id`.

## Workflow `fraud-investigation/1.0`

1. **Load Case Evidence**
   - The worker acts **as the requesting investigator**, re-checked at start (active, still holds `fraud:execute`, still assigned).
   - Through `ProtectedDataService` (policy, masking, record scope and audit all apply), it loads:
     - the alert, its transaction and the customer;
     - the customer's accounts;
     - up to 300 of the customer's most recent transactions;
     - the customer's other alerts.
   - Records the evidence references (`table#id`) and any evidence that could not be loaded.
2. **Retrieve Applicable Policy**
   - Searches the Knowledge Base with the investigator's role. Access is checked at retrieval.
   - Records citations: document, version, passage, page, section and score.
   - When nothing relevant is retrieved, says exactly that.
3. **Run Approved Transaction Checks** (`CHECKS_VERSION = checks-2026.10`)
   - Each result records: name, rule version, mandatory flag, result (`pass` / `flag` / `not_applicable` / `evidence_unavailable`), severity, explanation, evidence references and timestamp.
   - A check uses only fields the investigator sees **unmasked**.
4. **Evaluate Result** (deterministic; see below)
5. **Update Ticket**, in one transaction guarded by `status = 'running'`:
   - case status, within the allowed transitions;
   - resolution record;
   - execution result;
   - timeline event;
   - `ticket.updated` and `execution.completed` events;
   - notification;
   - audit row.

### Deterministic checks and thresholds (`THRESHOLDS` in `rules.py`)

| Check | Mandatory | Flags when |
|---|---|---|
| High-value transaction threshold | yes | A debit of at least **2,00,000 INR** |
| Unusual transaction frequency | yes | At least **5** of the customer's transactions within ±60 minutes of the alerted one |
| Multiple failed transactions | yes | At least **3** failed transactions in the 24 hours up to the alert (card-testing pattern) |
| Transaction status consistency | yes | Transaction `pending` or `reversed`, or the alert raised **before** the transaction. Both are **contradictions**. |
| Merchant-category risk | no | Counterparty category in the bank's directory is `electronics` or `travel`. Unknown counterparties are `not_applicable`. |
| Unusual transaction hour | no | Transaction between 00:00 and 04:59 |
| Existing fraud-alert correlation | no | Another alert on the same customer within ±30 days |
| Account status | no | A customer account that is frozen or dormant |
| Location consistency | no | Always `not_applicable`: the system stores no location or device data, and the check says so instead of guessing |

### Evaluation and automated resolution

Weights: low 1, medium 2, high 3, critical 4.

- **Risk score** = the sum of the weights of flagged checks. It is reproducible and **not a probability**; nothing has been calibrated.
- **Evidence coverage** = checks that produced a result / checks run. It is shown as "8/9", not as confidence.

The outcome is decided in this order:

1. Required evidence missing or masked → **awaiting_evidence**.
2. Risk score ≥ **6**, or any critical flag → **escalated**.
3. A contradiction or any risk indicator → **human_review**.
4. **agent_resolved** only if **all six** conditions hold. Each one is recorded with the run and shown in the panel:
   1. the workflow is authorised for automated resolution: alert type `high_value`, `velocity`, `card_testing` or `merchant_risk`, **and** severity low or medium;
   2. the required evidence is available;
   3. every mandatory check passed;
   4. there is no unresolved contradiction;
   5. an applicable policy passage was retrieved and cited (category: fraud policy, investigation SOP, escalation guideline, card-transaction policy or risk procedure);
   6. no mandatory human approval is required (no risk indicator).
5. Otherwise → **human_review**, with the reasons and outstanding questions.

The resolution summary is built from the deterministic result (`rules.summary_text`), never from model output.

## Live progress: Server-Sent Events

`GET /api/v1/fraud/executions/{id}/events?after=<seq>` (or the `Last-Event-ID` header) streams `text/event-stream`. The stream:

- replays persisted events, then follows new ones until a terminal event;
- sends a keep-alive every 15 seconds;
- ends after 5 minutes, and the browser's EventSource reconnects with `Last-Event-ID`.

Visibility is re-checked on every poll: another investigator gets 404, other roles get 403.

`GET /api/v1/fraud/batches/{id}/events` sends a `batch` snapshot whenever the persisted batch changes.

Events:

- `execution.queued`, `execution.started`;
- `evidence.loading`, `evidence.loaded`;
- `knowledge.retrieval.started`, `knowledge.retrieval.completed`;
- `check.started`, `check.completed`;
- `evaluation.started`, `evaluation.completed`;
- `human_review.required`, `ticket.updated`;
- `execution.cancel_requested`;
- `execution.completed`, `execution.failed`, `execution.cancelled`.

Each event carries: id, execution id, ticket id, type, timestamp (`created_at`), step, a safe message (references, counts and rule names, never personal data) and optional safe data such as references and results. **No model reasoning exists, so none is exposed.**

The browser executes nothing. Where EventSource is unavailable (jsdom tests), the panels poll the persisted state.

## Idempotency, concurrency, cancellation, timeouts, recovery

- **Idempotency:**
  - `(requested_by_user_id, idempotency_key)` is UNIQUE for executions and for batches.
  - Repeating a request returns the original (`replayed: true`).
  - Reusing a key for another ticket returns 409.
- **One active run per ticket:** `active_case_id` is UNIQUE. A CHECK constraint ties it to the queued and running statuses. Requests also lock the case row.
- **Several workers:** work is claimed with `FOR UPDATE SKIP LOCKED`, highest priority first, then oldest.
- **Cancellation:**
  - A queued run is cancelled at once.
  - A running run is flagged, and the worker stops at the next step boundary, never inside the final transaction.
  - The ticket returns to its previous status.
- **Timeout:** each run has a deadline, checked at every step. Exceeding it records `failed` / `timeout`.
- **Failure:** any exception records `failed` with a safe code (`internal_error`), increments `retry_count` and notifies the investigator. Internal messages are never stored.
- **Retry:** allowed until `INVESTIGATION_MAX_RETRIES`; then the ticket is blocked with `retry_limit`.
- **Restart recovery:** on start, and periodically, the worker:
  - marks running executions whose heartbeat is older than `INVESTIGATION_STALE_SECONDS` as `failed` / `interrupted` (retry is allowed);
  - re-queues documents stuck in processing;
  - resumes stalled batches.

  A late finalize by a dead worker is ignored, because finalization requires `status = 'running'`.

## Batches

1. **Validate.** `POST /fraud/batches/validate` re-checks every selected ticket (authorisation, assignment, status, evidence, workflow eligibility). It returns the eligible tickets in execution order (priority, then id; priority never overrides eligibility) and every exclusion with its reason.
2. **Start.** `POST /fraud/batches` is idempotent. Only one batch per investigator may be running or paused (409 otherwise).
3. **Run.** The worker runs **one item at a time**. After each item, `advance_batch`:
   - **re-validates** the next ticket and queues it, or skips it with `revalidated:<reason>`;
   - honours a pause (after the current item) and a cancel (pending items cancelled; the running item finishes safely).
   - One failure never stops the batch.
4. **Summary.** Computed from the execution records: selected, executed, agent resolved, human review, awaiting evidence, escalated, failed, blocked, skipped, cancelled.

## Worker deployment

- **API process (default).** The worker runs inside the API process (`INVESTIGATION_WORKER=auto`). It starts lazily on the first Fraud or Knowledge API request, so an app that never serves those routes never touches the database. The lifespan stops it.
- **Separate process.** For several API processes, or production, set `INVESTIGATION_WORKER=external` and run one or more `python -m app.fraud` workers.

All state is in MySQL, so stopping either kind of process loses nothing that was queued.
