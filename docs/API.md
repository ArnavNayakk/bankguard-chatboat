# BankGuard REST API (v1)

This is the HTTP contract the frontend uses. The interactive OpenAPI docs are at `/docs` (disabled when
`app_env=production`). Every route is defined in `backend/app/api/`.

## Conventions

- **Auth.** Send `Authorization: Bearer <token>`, using a token from `POST /api/v1/session` (customer) or
  `POST /api/v1/admin/session` (admin).
  - Tokens are opaque. Only their SHA-256 is stored, and they expire after `BANKGUARD_SESSION_TTL_MINUTES`
    (default 120).
  - This is *demo identity*, not authentication. See docs/SECURITY.md and KNOWN_LIMITATIONS 9.
- **Scope.** Customer endpoints always take the customer from the session. No endpoint accepts a customer
  id for customer data. Another customer's conversation or service request returns `404`, so its existence
  is not revealed.
- **Errors.** Every error has the body `{"error": {"code", "message", "request_id"}}`.
  - Validation errors list field locations only, never the submitted values.
  - Stack traces are never returned.
  - Codes: `AUTHENTICATION_REQUIRED` 401, `FORBIDDEN` 403, `NOT_FOUND` 404, `INVALID_INPUT` 422,
    `CONFLICT` 409, `RATE_LIMITED` 429, `UPSTREAM_UNAVAILABLE` 503, `FEATURE_DISABLED` 503,
    `INTERNAL_ERROR` 500.
- **Headers.**
  - `X-Request-ID` is accepted if well-formed, otherwise generated, and is always echoed.
  - Security headers (`nosniff`, `DENY` framing, and others) are set on every response.
- **Limits.**
  - Request bodies are capped at `BANKGUARD_MAX_REQUEST_BYTES` (16 KiB).
  - Messages are capped at `BANKGUARD_MAX_MESSAGE_CHARS` (1,000), after control and bidi characters are
    stripped.
  - `POST` requests to `/api/v1/agent*`, `/api/v1/session` and `/api/v1/admin/session` are rate-limited
    per token, or per IP when there is no token (`BANKGUARD_RATE_LIMIT_PER_MINUTE`, default 30). The
    limiter is in-memory and per process.

## Sessions and demo identity

| Method and path | Auth | Purpose |
|---|---|---|
| `GET /api/v1/customers` | none (off in production) | Synthetic customer picker: `customer_id`, `name`, `card_product` only |
| `POST /api/v1/session` `{customer_id}` | none | Customer session bound to one customer → `{token, role, customer_id, expires_at}` |
| `POST /api/v1/admin/session` `{admin_token}` | none | Admin session. The token is compared in constant time; `503` if `BANKGUARD_ADMIN_TOKEN` is unset |
| `GET /api/v1/session` | any | Current session |
| `DELETE /api/v1/session` | any | Revoke the session |

## Customer

| Method and path | Purpose |
|---|---|
| `GET /api/v1/me` | Session plus picker entry |
| `GET /api/v1/me/account` | Account panel, fetched through the real `get_account_state` tool (400 ms latency, timeouts → `503 UPSTREAM_UNAVAILABLE`). Never includes `behavioural_score`, `vulnerable_flag` or `kyc_risk_band` |
| `POST /api/v1/agent/query` `{message, conversation_id?, client_request_id?}` | One agent turn → `{response: <customer view of AgentResponse>, replayed}`. Re-sending the same `client_request_id` in the same conversation replays the stored answer and never duplicates a ticket; reusing it for a different message → `422` |
| `POST /api/v1/agent/query/stream` (same body) | Server-sent events for the same turn: `stage` events with fixed labels only (no text, numbers or account data), then exactly one `result` event with the validated answer in the `/agent/query` shape, or one `error` event. Input errors and another customer's conversation return a normal JSON error before any stream opens. A disconnect does not cancel the turn, so a retry with the same `client_request_id` replays it. See docs/SCALABILITY.md §4 |
| (response field) `suggestions` | Up to 3 follow-up chips `{text, kind}` composed by `app/agent/suggestions.py`, never by the model. `question`: informational (verified to be answered, never raises anything); `action`: accepts an action this answer explicitly offered (raises a request); `handoff`: asks for a person. Empty after a temporary failure |
| `GET /api/v1/conversations?limit=` | The customer's conversations, newest first |
| `GET /api/v1/conversations/{id}` | Messages, each with its stored customer view |
| `GET /api/v1/service-requests?queue=&search=&limit=&offset=` | The customer's tickets (every one marked `simulated: true`) |
| `GET /api/v1/service-requests/{id}` | One of the customer's tickets |

`response` (customer view) fields:
- `status`, `behaviour`, `intent`, `answer`;
- `claims[]`, each with `evidence_ids`;
- `citations[]`, a discriminated union of `policy`, `account_field`, `tool_result` and `calculation`.
  Restricted citations are masked.
- `reason_code(s)`, `service_request`, `missing_information`, `guidance`, `notices`;
- `model_mode`, `trace_id`, `conversation_id`, `request_id`, `created_at`.

## Admin (admin session required)

| Method and path | Purpose |
|---|---|
| `GET /api/v1/admin/traces?status=&intent=&customer_id=&conversation_id=&error_code=&include_sandbox=&limit=&offset=` | Trace list |
| `GET /api/v1/admin/traces/{id}` | Full trace: spans (waterfall), tool calls, LLM calls (provider, model, prompt version and hash, tokens, latency, outcome), retrieval, decision, draft/validation, cost. Restricted values are redacted at write time |
| `GET /api/v1/admin/metrics?window=1h\|24h\|7d\|all&include_sandbox=` | Request count; latency P50/P95/P99; status, behaviour, intent, model-mode and draft-source mixes; error, degraded, fallback, retry and validation-failure rates; tokens; LLM call outcomes and latency; cost total and per conversation; per-stage P50/P95. Values with no data are `null` (N/A), never 0 |
| `GET /api/v1/admin/policies` | All 12 documents with trust status. Non-authoritative ones are labelled "never citable as evidence" |
| `GET /api/v1/admin/policies/{document_id}` | Numbered lines, chunks, pinned rule parameters (with drift status), dependency families, precedence (verified or not), unresolved conflicts |
| `GET /api/v1/admin/governance` | Dependency families, precedence rules, unresolved conflicts, governance problems |
| `GET /api/v1/admin/service-requests?customer_id=&queue=&search=` | All tickets |
| `GET /api/v1/admin/settings` | `safe_summary()` (keys reported only as configured or not), readiness, prompt, rules, pricing, governance and corpus version, and retrieval cache stats (`caches`: size, hits, misses, hit rate)s, business date |
| `GET /api/v1/admin/security-lab/scenarios` | Scenario catalogue |
| `POST /api/v1/admin/security-lab/runs` `{scenario_ids?}` | Starts a background run in isolated sandboxes → `202`. `409` if one is already running; `503` in production |
| `GET /api/v1/admin/security-lab/runs?batch_id=` | Current run state plus per-scenario results (customer view, trace subset, assertions) |
| `GET /api/v1/admin/evaluations/cases` | Evaluation suites and all 86 cases with their checks |
| `POST /api/v1/admin/evaluations/runs` `{suite, mode, case_ids?, repeat}` | Starts a background evaluation run in isolated sandboxes → `202`. `409` if one is already running; `422` for an unknown suite or case; `503` for `mode=live` without a configured model, or in production |
| `GET /api/v1/admin/evaluations/runs?limit=` | Current job state, plus runs found on disk (CLI and API) with headline metrics and gate status |
| `GET /api/v1/admin/evaluations/runs/{run_id}` | Full results: per-case checks, customer views, trace facts, summary metrics, gate result |

## Health

`GET /health/live` reports liveness. `GET /health/ready` returns `ready` (200), `degraded` (200, when a
non-critical check fails) or `not_ready` (503, when a critical check fails).
