# NISHJAY — Frontend

React + TypeScript + Vite. Plain CSS design tokens (ivory / forest / copper palette), React Router, Recharts, Framer Motion, Lucide.

**Status (Task 01C):** sign-in is real. It goes through the FastAPI backend (`backend/`), which uses Argon2id
passwords, HttpOnly session cookies, CSRF protection, rate limiting and server-side permissions. A server-side
privacy engine (Task 02) protects read-only business-data endpoints (Task 03, `/api/v1/customers` …), but **no page
calls them yet**: dashboard data, masking, the agent and the assistant on these pages are still **synthetic or
simulated in the browser**. See `PROJECT_STATUS.md`.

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
| `/overview` | Admin overview: metrics, activity chart, masking coverage, incidents, two-key approvals |
| `/agents` | Agent Activity Center: 5 runnable scenarios, Run/Pause/Resume/Reset, timeline, risk gauge, tools, approvals |
| `/workspace` | Role workspace: that role's masking policy + masked sample table |

Shell (sidebar, search, notifications) and the AI assistant button/panel are on every authenticated page.

## Where each remaining module plugs in

| Area | Add under | Role(s) |
|---|---|---|
| Policy editor, scanner, audit log, users, schema explorer | `src/pages/admin/` | Admin |
| CRM, tickets, NER note-masking demo, unmask request | `src/pages/support/` | Support |
| NL query, inference firewall, condition checker | `src/pages/analyst/` | Analyst |
| Cases, transaction charts, timelines | `src/pages/fraud/` | Fraud |
| Applications, repayment, decisions | `src/pages/loan/` | Loan |
| LLM privacy proxy, FPE interface | `src/pages/safe-ai/` | Shared |

Add each page's nav entry in `src/data/roles.ts` and a route in `src/App.tsx`.

## Service layer

- `src/services/api.ts` — API client: credentialed requests, in-memory CSRF token, normalised `ApiError`.
- `src/services/auth.tsx` — session state from `GET /api/v1/auth/session`; sign-in/out via the backend. Route guards are UX only.
- `src/services/masking.ts` — role × field display policy on synthetic data (browser-side; **not** server-side masking).
- `src/services/assistant.ts` — mock assistant (`reply` → replace with LLM endpoint).
- `src/data/*.ts` — synthetic data and agent scenarios.

## Visual layer (animated build)

- **Login hero** (`src/pages/login/LoginHero.tsx`): topographic SVG artwork, tilting bank card, and a live "Customer record" that re-renders through each role's real policy from `services/masking.ts`. Hover to pause.
- **Dashboards**: gradient activity chart with peak marker and block-rate strip, radial masking coverage, per-role exposure chart (all derived from `data/mock.ts` and `POLICY`), and a risk-trajectory chart in the Agent Center.
- **Shared pieces**: `components/Scramble.tsx` (decode effect), `components/ShieldMark.tsx` (animated logo), `Sparkline`, `LevelChip`, `useTween` in `components/ui.tsx`.
- All motion respects `prefers-reduced-motion`.
- To use real photography on the login panel, add an `<img>` inside `.hero` and give it `position:absolute; inset:0; z-index:-3; opacity:.35; object-fit:cover`.
