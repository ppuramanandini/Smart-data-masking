# NISHJAY — Frontend starter

React + TypeScript + Vite. Plain CSS design tokens (ivory / forest / copper palette), React Router, Recharts, Framer Motion, Lucide.
**Demo only:** synthetic data, mock auth, simulated agent. No real database, cryptography or LLM is connected.

## Run

```bash
npm install
npm run dev
```

Demo logins are listed on the login page (Admin: `admin@nishjay.demo` / `Admin@2026`; roles: `<role>@nishjay.demo` / `Demo@2026`).

## What exists in this starter

| Route | Page |
|---|---|
| `/login` | Admin + role-based login (6 roles), demo credentials panel |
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
| KYC queue, cases, reports | `src/pages/compliance/` | Compliance |
| Connections, schema metadata, health | `src/pages/dba/` | DBA |
| LLM privacy proxy, FPE interface | `src/pages/safe-ai/` | Shared |

Add each page's nav entry in `src/data/roles.ts` and a route in `src/App.tsx`.

## Service layer (swap for FastAPI later)

- `src/services/masking.ts` — central role × field policy; source records are never mutated.
- `src/services/auth.tsx` — demo auth (`authenticate` → replace with API call).
- `src/services/assistant.ts` — mock assistant (`reply` → replace with LLM endpoint).
- `src/data/*.ts` — synthetic data and agent scenarios.

## Visual layer (animated build)

- **Login hero** (`src/pages/login/LoginHero.tsx`): topographic SVG artwork, tilting bank card, and a live "Customer record" that re-renders through each role's real policy from `services/masking.ts`. Hover to pause.
- **Dashboards**: gradient activity chart with peak marker and block-rate strip, radial masking coverage, per-role exposure chart (all derived from `data/mock.ts` and `POLICY`), and a risk-trajectory chart in the Agent Center.
- **Shared pieces**: `components/Scramble.tsx` (decode effect), `components/ShieldMark.tsx` (animated logo), `Sparkline`, `LevelChip`, `useTween` in `components/ui.tsx`.
- All motion respects `prefers-reduced-motion`.
- To use real photography on the login panel, add an `<img>` inside `.hero` and give it `position:absolute; inset:0; z-index:-3; opacity:.35; object-fit:cover`.
