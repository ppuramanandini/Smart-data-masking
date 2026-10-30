# NISHJAY — Frontend

React + TypeScript + Vite. Plain CSS design tokens (ivory / forest / copper palette), React Router, Recharts, Framer Motion, Lucide.

**Status (Task 04, Stage B Prompt 2):** sign-in is real (FastAPI backend in `backend/`: Argon2id passwords,
HttpOnly session cookies, CSRF protection, rate limiting, server-side permissions). **The Admin dashboard is fully
integrated with the backend and MySQL**: every Admin page (Overview, Datasets, PII Discovery, Policy Studio, Users &
Roles, Access Requests, Audit History) reads and writes through `/api/v1/admin`, and the server enforces every
permission. **Task 05: the Customer Support Agent workspace is fully integrated** (six sections under `/support/*`,
same green design tokens as the Admin dashboard since Task 06): assignments, notes, masked records, blind checks, dual-approval temporary
access (with the Admin pages Access Approvals and Support Assignments) and a privacy-preserving AI assistant, all
through `/api/v1/support`. Still synthetic or simulated: the **Agent Activity Center**, the admin's mock assistant
panel and the fraud / loan workspaces. **Task 06: the Data Analyst workspace is fully integrated** (five sections under
`/analyst/*`): validated read-only SQL and natural-language queries, server-side masking, small-group protection, charts,
CSV/Excel exports, saved queries, temporary access and the AI assistant, all through `/api/v1/analyst`. **Task 08: the Fraud
Investigator workspace is fully integrated** (seven sections under `/fraud/*`): investigation tickets with server-computed
eligibility, individual and sequential batch runs of a deterministic investigation workflow executed by a backend worker, live
progress over Server-Sent Events, human decisions, a Knowledge Base (PDF / DOCX / TXT ingestion and cited retrieval), dual-approval
evidence access and the AI assistant, all through `/api/v1/fraud` and `/api/v1/knowledge` (admin oversight: Fraud Oversight and
Knowledge Base pages). See `docs/FRAUD_INVESTIGATOR.md` and `PROJECT_STATUS.md`. Only the loan workspace is still a placeholder.

## Tests

```bash
npm test             # unit/component tests (Vitest + RTL); in-memory API fakes in src/test/fakeAdmin.ts, fakeSupport.ts, fakeAnalyst.ts, fakeFraud.ts
npm run typecheck
npm run build
npm run test:e2e     # LIVE: the frontend's API client against real FastAPI + the MySQL *_test database (see below)
```

The live e2e checks (`src/e2e/admin.e2e.ts`, `analyst.e2e.ts`, `fraud.e2e.ts`, `support.e2e.ts`) need three terminals and NEVER use `nishjay_dev`
(the e2e backend also runs the in-process investigation worker, `INVESTIGATION_WORKER=embedded`):

```bash
# backend/ : reset the *_test database, create synthetic e2e accounts, then serve it on 127.0.0.1:8010 (APP_ENV=test)
E2E_PASSWORD=<12+ chars> python scripts/e2e_server.py prepare
python scripts/e2e_server.py serve
# project root : Vite proxied to that backend
NISHJAY_API_URL=http://127.0.0.1:8010 npm run dev -- --host 127.0.0.1 --port 5199 --strictPort
# project root : the test (refuses to run unless the backend reports environment "test")
E2E_BASE_URL=http://127.0.0.1:5199 E2E_BACKEND_URL=http://127.0.0.1:8010 E2E_PASSWORD=<same> npm run test:e2e
```

## Run (development)

Start the backend first (see `backend/README.md`), create an account with `python -m app.cli create-admin`, then:

```bash
npm ci
npm run dev        # http://localhost:5173 — /api is proxied to http://127.0.0.1:8000
```

There are **no built-in passwords**. Accounts are created by an administrator with the backend CLI.

## What exists in this starter

| Route | Page |
|---|---|
| `/login` | Admin + role-based login (5 approved roles), real API sign-in, session-expiry notices |
| `/overview` | Admin overview (real data): dataset and upload status, access decisions (14-day chart), policy coverage, rules per role, health, recent audit events, explicit "not available yet" metrics |
| `/datasets` | Admin: search/filter datasets, upload a CSV (validated + scanned by the server), masked preview, PII summary, confirmed import / discard, problems with recovery guidance |
| `/pii` | Admin: PII scan results per dataset/column/category (counts only), detector limits (pattern-based, not NER), scan errors |
| `/policies` | Admin: Policy Studio, list/filter rules, create/edit (catalog values only), activate/deactivate, default-deny explanation |
| `/users` | Admin: users and roles, search, create (optional password, never stored in the browser), change role/status, end sessions, audit history |
| `/access` | Admin: access requests (`data_access` decisions) with filters, dates, pagination; alerts shown as unavailable |
| `/audit` | Admin: audit history, filter by event/result/role/dataset/user/date, keyset pagination |
| `/agents` | Agent Activity Center (**simulated**): 5 runnable scenarios, Run/Pause/Resume/Reset, timeline, risk gauge, tools, approvals |
| `/approvals` | Admin (Task 05): temporary access requests; approve / reject / revoke (two different approvers, never the requester) |
| `/assignments` | Admin (Task 05): assign call / email / follow-up / case tasks to active support agents |
| `/support/overview` | Support (Task 05): workload counts, today's queue, recent notifications, quick actions |
| `/support/customers` | Support: own assignments (date, search, filter chips, sort), drawer with notes, completion, follow-up |
| `/support/records` | Support: source/table/field chosen from the server schema, masked results, record drawer with "Why masked?", blind checks, access request |
| `/support/masking` | Support: Effective Masking (read-only) and Access Requests (form, status cards, approvals, countdown) |
| `/support/assistant` | Support: AI assistant (Explain / Analyze / Draft Email), real Privacy Processing stages, copy / edit / review; no send |
| `/support/activity` | Support: persisted notifications (read state) and My Activity (own audit events) |
| `/analyst/overview` | Analyst (Task 06): KPIs, data volume and query activity charts, distribution of an unmasked category, recent queries, Quick Analysis |
| `/analyst/records` | Analyst: schema explorer, Natural Language / SQL editor (highlighting, validate, format, run), masked result grid, Visualize, CSV / Excel, saved queries, history, record drawer |
| `/analyst/masking` | Analyst: Effective Masking (query / aggregate / export permissions) and Access Requests |
| `/analyst/assistant` | Analyst: AI assistant (Explain, Analyze, Explain SQL, Explain result) through the privacy gateway |
| `/analyst/activity` | Analyst: notifications and My Activity (date, action, source, outcome, search) |
| `/workspace` | Fraud / loan workspace: that role's masking policy + masked sample table (still synthetic) |

Shell (sidebar, search, notifications) and the AI assistant button/panel are on every authenticated page.

## Where each remaining module plugs in

| Area | Add under | Role(s) |
|---|---|---|
| CRM, tickets, NER note-masking demo, unmask request | `src/pages/support/` | Support |
| NL query, inference firewall, condition checker | `src/pages/analyst/` | Analyst |
| Cases, transaction charts, timelines | `src/pages/fraud/` | Fraud |
| Applications, repayment, decisions | `src/pages/loan/` | Loan |
| LLM privacy proxy, FPE interface | `src/pages/safe-ai/` | Shared |

Add each page's nav entry in `src/data/roles.ts` and a route in `src/App.tsx`.

## Service layer

- `src/services/api.ts` — API client: credentialed requests, in-memory CSRF token, query strings, raw (CSV) bodies, normalised `ApiError` with safe `details` (problem locations, referenced id).
- `src/services/admin.ts` — typed Admin API client (`adminApi.*`) mirroring `backend/app/schemas/admin.py`.
- `src/services/useApi.ts` — load / refresh / abort hook; drops data on any error so nothing stale stays visible.
- `src/components/admin.tsx` — shared Admin UI: load/error/empty states, problem lists, confirmation dialog, drawer, pagers, audit table.
- `src/services/auth.tsx` — session state from `GET /api/v1/auth/session`; sign-in/out via the backend. Route guards are UX only.
- `src/services/masking.ts` — role × field display policy on synthetic data (browser-side; **not** server-side masking).
- `src/services/assistant.ts` — mock assistant (`reply` → replace with LLM endpoint).
- `src/data/*.ts` — synthetic data and agent scenarios.

## Visual layer (animated build)

- **Login hero** (`src/pages/login/LoginHero.tsx`): topographic SVG artwork, tilting bank card, and a live "Customer record" that re-renders through each role's real policy from `services/masking.ts`. Hover to pause.
- **Dashboards**: the Admin Overview charts (access decisions, policy coverage, rules per role) are drawn from backend responses; the role workspaces and the Agent Center's risk-trajectory chart still use `data/mock.ts` and `POLICY` (synthetic).
- **Shared pieces**: `components/Scramble.tsx` (decode effect), `components/ShieldMark.tsx` (animated logo), `Sparkline`, `LevelChip`, `useTween` in `components/ui.tsx`.
- All motion respects `prefers-reduced-motion`.
- To use real photography on the login panel, add an `<img>` inside `.hero` and give it `position:absolute; inset:0; z-index:-3; opacity:.35; object-fit:cover`.
