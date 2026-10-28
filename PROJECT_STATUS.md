# NISHJAY — Project Status

_Last updated: 2026-10-28 · Task 01A (safe development baseline)_

NISHJAY is currently a **frontend-only demo**: React 18 + TypeScript + Vite + React Router.
There is **no backend, no database, no API and no LLM**. Authentication, data, the agent and the
assistant are simulated in the browser. Nothing in this repository should be treated as production
security.

Approved target stack for later tasks: FastAPI · MySQL 8 · SQLAlchemy 2.x · Alembic · pytest
(frontend: existing React/TS/Vite/React Router, Vitest + React Testing Library). None of the
backend stack exists yet.

---

## 1. How to run

Requires Node **22.6.0+** and npm **10.8.2+** (declared in `package.json → engines` and `.nvmrc`).
No environment variables or services are needed.

```bash
npm ci            # installs exactly what package-lock.json records
npm run dev       # dev server (http://localhost:5173)
npm test          # Vitest, single run
npm run test:watch
npm run typecheck # tsc --noEmit
npm run build     # tsc --noEmit && vite build
npm run preview   # serve the production build
```

### Verification record

| Check | Environment | Result |
|---|---|---|
| `npm ci` | Linux x64, Node 22.6.0, npm 10.8.2 | Pass |
| `npm test` (run 3× for flakiness) | same | 6 files, 55 tests, all pass every run |
| `npm run typecheck` | same | Pass |
| `npm run build` | same | Pass; bundle hashes identical to the original ZIP's build |
| Browser smoke test of login, guards, Overview, Agent Center (Task 00) | Linux, headless Chromium | Pass |
| **Windows 11 (your machine)** | — | **Not yet verified.** Run the commands above on Windows and record the result here. |

Windows notes:
- The npm scripts use only `vite`, `vitest` and `tsc`, with no shell-specific syntax, so they are expected to work in PowerShell and cmd. This has not been tested on Windows.
- `.gitattributes` forces LF line endings so Windows and Linux commits match.
- The lockfile contains `@napi-rs/lzma-linux-x64-gnu` (an optional, Linux-only dependency of Rollup) that declares Node `^22.20`. npm skips it on Windows and on Node 22.6. It was already in the original lockfile, and the build does not need it.

---

## 2. Feature status

| Feature | Status | Notes |
|---|---|---|
| Login UI (role picker, admin tab, validation, caps-lock, animations) | Working (demo) | Covered by `Login.test.tsx` |
| Authentication | **Simulated** | Plain-text credentials compared in the browser (`services/auth.tsx`, `data/roles.ts`) |
| Session | Partial | Role id in `sessionStorage`; survives reload; cleared on sign-out; never expires |
| Role-based routing | Working (client-side only) | `Guard` in `App.tsx`; covered by `App.routing.test.tsx` |
| Masking engine `services/masking.ts` | Working (demo) | Role × field policy; covered by `masking.test.ts` |
| Admin Overview | **Simulated data** | Calculated from fixed arrays in `data/mock.ts`; read-only; "Active policies" is a hard-coded 14 |
| Agent Activity Center | **Simulated** | Scripted scenarios; Run, Pause, Resume and Reset work; covered by `AgentCenter.test.tsx` |
| Two-key emergency approval | Missing (display only) | No approve action, no timer |
| Assistant panel | **Simulated** | Keyword-matched canned replies (`services/assistant.ts`) |
| Global search | Partial | Matches page names and customer IDs only |
| Notifications | Simulated | Static list; unread dot always shown |
| Role dashboards (Support, Analyst, Fraud, Loan, Compliance, DBA) | Missing | Only the shared `/workspace` page |
| Admin modules (policy editor, scanner, audit log, users, schema explorer) | Missing | |
| Backend / MySQL / API / LLM / real cryptography | Missing | |

---

## 3. Known security problems

These are demo-acceptable today but **must be fixed before any real data or deployment**.

| ID | Problem | Where | Required fix |
|---|---|---|---|
| S-1 | Hard-coded demo passwords ship in the JS bundle and are displayed on the login page | `src/data/roles.ts`, `src/pages/Login.tsx` | Server-side auth with hashed passwords; demo panel only behind a dev flag |
| S-2 | Session is an unsigned role id in `sessionStorage`; setting it by hand grants any role (incl. admin) without a password (verified by a test) | `src/services/auth.tsx` | Server-issued session (httpOnly cookie), validated on every request |
| S-3 | All authorization is client-side; there is no server enforcement | `src/App.tsx` | Role checks in FastAPI dependencies on every endpoint |
| S-4 | Masking runs in the browser on raw records that ship in the bundle, so any user can read raw values in DevTools | `src/data/mock.ts`, `src/services/masking.ts` | Mask on the server; the API returns only masked values |
| S-5 | "hash" and "token" use unsalted FNV-1a (not cryptographic), so short values such as account numbers can be brute-forced | `src/services/masking.ts` | Keyed HMAC (server-held secret) or vault tokenisation |
| S-6 | No session expiry, login rate-limiting, lockout or CSRF protection | — | Add with the backend |
| S-7 | `npm audit`: 4 advisories (1 high, 3 moderate). Three affect the development server only: vite ≤6.4.3 and esbuild ≤0.24.2. react-router ≤7.17.0 has an open-redirect issue. All fixes need major-version upgrades | `package.json` | Scheduled, isolated upgrade task. Meanwhile, don't expose `npm run dev` beyond localhost |
| S-8 | No security headers or CSP (the static build has none) | hosting | Configure them when deploying |

No real secrets, API keys or `.env` files exist in the repository. `.gitignore` excludes `.env*`.

---

## 4. Known functional defects and limitations

| ID | Issue | Test coverage |
|---|---|---|
| F-1 | `maskValue('name', …, 'partial')` outputs `undefined•••` when a name has repeated spaces | `it.fails` in `masking.test.ts` |
| F-2 | `maskValue('email', …, 'partial')` outputs `…@undefined` when there's no `@` | `it.fails` in `masking.test.ts` |
| F-3 | `roleById()` is typed as always returning `RoleDef` but returns `undefined` for unknown ids. It's handled by truthiness today | `auth.test.tsx` (unknown id → signed out) |
| F-4 | Admin can open `/workspace` by URL even though it isn't in the admin nav | — (needs a product decision) |
| F-5 | The demo audit IDs are fixed strings dated 2026-10-27; "Policy engine online" is static | — |
| F-6 | Single 795 KB JS chunk (230 KB gzipped), no route-level code splitting | — |
| F-7 | Recharts 2.x is end-of-life; React Router prints v7 future-flag warnings | — |
| F-8 | `MotionConfig` is wrapped twice (`main.tsx` and `Shell.tsx`); harmless | — |
| F-9 | Fonts load from Google Fonts. Offline, the page falls back to system fonts | — |
| F-10 | Dashboards at phone width have not been checked (login at 390 px has no horizontal overflow) | — |

`it.fails` tests assert the **correct** behaviour and are expected to fail today. When a defect is
fixed, Vitest will report the test as unexpectedly passing, and the `.fails` marker should then be removed.

---

## 5. Test suite (baseline)

| File | Covers |
|---|---|
| `src/services/masking.test.ts` | every masking level; policy applied per role; source not mutated; no High-sensitivity field raw; admin gets no raw PII; F-1/F-2 |
| `src/services/auth.test.tsx` | demo credential check; email normalisation; cross-role rejection; session store/restore/clear |
| `src/App.routing.test.tsx` | signed-out redirects; admin-only routes; each non-admin role blocked from `/overview` and `/agents`; sign-out; S-2 characterisation |
| `src/pages/Login.test.tsx` | role cards; empty-field validation; wrong password; admin and role sign-in end-to-end |
| `src/pages/agent/AgentCenter.test.tsx` | Run → Pause (progress freezes) → Resume → Reset; history rows; scenario switch resets; emergency scenario grants no access |
| `src/pages/admin/Overview.test.tsx` | metric tiles match the mock dataset; incidents and approvals listed |

Test-only setup (`src/test/setup.ts`) stubs `matchMedia` to report reduced motion, so the app's own
reduced-motion code runs and timers are short. It also stubs `ResizeObserver`, `scrollIntoView` and
`scrollTo`, which jsdom lacks. No application code was changed to make the tests pass.

Expected stderr during tests: Recharts "width(0) and height(0)" (jsdom has no layout) and React
Router v7 future-flag notices. Neither is a failure.
