# BankGuard AI: frontend

React 19 + TypeScript (strict) + Vite + Tailwind 4 + TanStack Query. Every page reads the real backend API;
nothing is mocked in the running app.

## Run

```bash
# backend first (from backend/): .venv/Scripts/python -m uvicorn app.main:create_app --factory --port 8000
npm install
npm run dev          # http://localhost:5173  (/api and /health are proxied to 127.0.0.1:8000)
```

`BANKGUARD_API_TARGET` points the proxy at another backend. The browser only ever talks to its own origin,
so no API URL or key is built into the bundle.

## Workspaces and pages

The sidebar shows only the pages of the current workspace; switch at the top of the sidebar.

| Workspace | Route | What it shows |
|---|---|---|
| (entry) | `/` | Sign-in: choose a synthetic customer, or open the operations console with the admin token |
| Customer channel | `/assistant` | Guided actions, rich answer, decline, refusal and ticket cards, plain-language source badges with a source drawer, suggested follow-up chips, live stage progress, copy, stop/retry, history, Customer 360 |
| Customer channel | `/requests` | The customer's own service requests (search, queue filter, detail drawer) |
| Operations console | `/admin/observability` | Monitoring: KPIs, request volume, tool calls, latency, outcomes, stage latency, trace explorer with span waterfall |
| Operations console | `/admin/evaluations` | Runs, release gate, pass rate by category, outcomes, quality metrics, every case with its checks; start a run |
| Operations console | `/admin/policies` | Search and trust filter, precedence-conflict badges, line-numbered text, pinned values, dependencies |
| Operations console | `/admin/security-lab` | Attack and fault scenarios run in sandboxes, with assertions and what the customer saw |
| Operations console | `/admin/requests` | Every customer's requests |
| Operations console | `/admin/settings` | Readiness, versions, cache stats, non-secret configuration (sidebar footer) |

Design: dark navy chrome, white/slate content, a single teal accent (validated for contrast), Inter (bundled
locally, so the CSP needs no external font host). Status colours always come with a text label.

## Security notes

- Session tokens live in `sessionStorage` (this tab only). The admin token is exchanged for a short-lived
  session and is not kept.
- Model output is rendered as text, never as HTML.
- Switching customer remounts the assistant and drops cached customer queries, so one customer's data
  never renders under another.
- A failed send can be retried with the same `client_request_id`, so the server replays the stored result
  instead of answering twice or raising a duplicate ticket.

## Tests

```bash
npm run typecheck    # tsc, strict
npm test             # vitest + Testing Library (answer rendering, API client, session, Assistant flows)
npm run e2e          # Playwright: starts its own backend (mock model, isolated state dir) and UI
                     # includes e2e/layout.spec.ts: every page and drawer at 1440/1024/390 px with real
                     # seeded data; fails on any text or box overflowing its container, page-level
                     # horizontal scroll, or console errors
```

E2E uses ports 18765 (API) and 15174 (UI) by default. Override them with `BANKGUARD_E2E_API_PORT` and
`BANKGUARD_E2E_UI_PORT`. The first run needs `npx playwright install chromium`.
`BANKGUARD_SCREENSHOTS=<dir> npx playwright test e2e/screens.spec.ts` captures every page.
