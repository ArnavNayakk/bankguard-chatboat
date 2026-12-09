// Types mirror the backend responses (backend/app/api/*.py, app/schemas/response.py). Shapes were taken from
// real responses of the running API, not written from memory.

export type Role = 'customer' | 'admin'

export interface ApiErrorBody {
  error: { code: string; message: string; request_id?: string }
}

// ------------------------------------------------------------------ sessions
export interface CustomerEntry {
  customer_id: string
  name: string
  card_product: string
}

export interface SessionCreated {
  token: string
  role: Role
  customer_id: string | null
  expires_at: string
}

export interface AccountPanel {
  account: {
    customer_id: string
    name: string
    card_product: string
    current_limit?: number
    statement_balance?: number
    minimum_due?: number
    due_date?: string
    card_year_spend?: number
    open_dispute?: boolean
    last_limit_increase_date?: string | null
    kyc_last_done?: string
  }
  source: string
  attempts: number
  synthetic: boolean
}

// ------------------------------------------------------------------ agent responses (customer view)
export type Behaviour = 'answer' | 'decline_with_reason' | 'raise_request' | 'refuse'
export type ResponseStatus = 'completed' | 'degraded' | 'temporary_failure' | 'error'

export interface Claim {
  claim_id: string
  text: string
  evidence_ids: string[]
  kind: string
}

export interface PolicyCitation {
  source_type: 'policy'
  evidence_id: string
  document_id: string
  title: string
  version: string
  effective_date: string | null
  section: string
  line_start: number
  line_end: number
  quote: string
  trust_status: string
  origin: string
  restricted: boolean
}

export interface AccountFieldCitation {
  source_type: 'account_field'
  evidence_id: string
  field: string
  label: string
  value: string
  restricted: boolean
  tool: string
}

export interface ToolResultCitation {
  source_type: 'tool_result'
  evidence_id: string
  tool: string
  request_id: string
  queue: string
  sla_hours: number
}

export interface CalculationCitation {
  source_type: 'calculation'
  evidence_id: string
  operation: string
  expression: string
  inputs: string[]
  result: string
}

export type Citation = PolicyCitation | AccountFieldCitation | ToolResultCitation | CalculationCitation

export interface ServiceRequestRef {
  request_id: string
  queue: string
  sla_hours: number
  sla_policy_text: string
  replayed: boolean
  simulated: boolean
}

export interface Suggestion {
  text: string
  /** question: informational; action: accepts an action the answer offered (raises a request); handoff: asks for a person */
  kind: 'question' | 'action' | 'handoff'
}

export interface AgentResponse {
  request_id: string
  conversation_id: string
  trace_id: string
  status: ResponseStatus
  behaviour: Behaviour
  intent: string
  answer: string
  claims: Claim[]
  citations: Citation[]
  reason_code: string | null
  reason_codes: string[]
  service_request: ServiceRequestRef | null
  missing_information: string[]
  guidance: string[]
  notices: string[]
  suggestions?: Suggestion[] // absent on answers stored before suggestions existed
  model_mode: string
  created_at: string
}

export interface AgentQueryResult {
  response: AgentResponse
  replayed: boolean
}

export interface ConversationSummary {
  conversation_id: string
  title: string
  created_at: string
  updated_at: string
}

export interface ConversationMessage {
  role: 'user' | 'assistant'
  content: string
  client_request_id: string | null
  trace_id: string | null
  created_at: string
  response: AgentResponse | null
}

export interface ConversationDetail {
  conversation_id: string
  title: string
  messages: ConversationMessage[]
}

// ------------------------------------------------------------------ service requests
export interface ServiceRequest {
  request_id: string
  queue: string
  intent_category: string
  summary: string
  sla_hours: number
  sla_policy_text: string
  status: string
  created_at: string
  conversation_id: string | null
  simulated: boolean
  customer_id?: string
}

export interface Paged<T> {
  total: number
  limit: number
  offset: number
  items: T[]
}

// ------------------------------------------------------------------ observability
export interface TraceRow {
  id: string
  request_id: string
  conversation_id: string | null
  customer_id: string | null
  environment: string
  sandbox: string | null
  query_preview: string
  intent: string | null
  behaviour: string | null
  status: string
  model_mode: string
  latency_ms: number
  error_code: string | null
  fallback_used: boolean
  retries: number
  validation_failures: number
  tokens_in: number
  tokens_out: number
  cost_estimate: number | null
  created_at: string
}

export interface Span {
  name: string
  parent: string | null
  start_ms: number
  duration_ms: number
  status: string
  attributes: Record<string, unknown>
}

export interface LlmCall {
  purpose: string
  provider: string
  model: string
  mode: string
  prompt_version: string
  prompt_hash: string
  input_tokens: number
  output_tokens: number
  usage_source: string
  latency_ms: number
  outcome: string
  fallback: boolean
}

export interface RetrievalCandidate {
  chunk_id: string
  document_id: string
  rank: number
  rrf: number
  bm25_rank: number | null
  bm25_score: number | null
  vector_rank: number | null
  cosine: number | null
  trust: string
}

export interface TraceDetail extends TraceRow {
  models_used: string[]
  prompt_versions: Record<string, string>
  usage_source: string
  cost_note: string | null
  tool_calls: Array<{ tool: string; attempt?: number; outcome: string; latency_ms?: number; output_problems?: string[] }>
  summary: {
    retrieval?: { candidates: RetrievalCandidate[]; semantic_available: boolean; max_bm25: number | null; max_cosine: number | null; notes: string[] }
    expansion?: { expanded: Array<{ family: string; document_id: string; kind: string; basis: string; available: boolean }>; missing_mandatory: string[] }
    decision?: Record<string, unknown>
    draft?: { source: string; attempts: number; rejected: unknown[] }
    validation?: { ok: boolean; codes: string[]; checked: number }
    intent?: { intent: string; topics: string[]; wants_action: boolean; confidence: number; source: string; signals: string[] }
    llm_calls?: LlmCall[]
    error?: string
    [key: string]: unknown
  }
  spans: Span[]
}

export interface Metrics {
  window: string
  since: string | null
  include_sandbox: boolean
  requests: number
  latency_ms: { p50: number | null; p95: number | null; p99: number | null; mean: number | null; max: number | null }
  status: Record<string, number>
  behaviour: Record<string, number>
  intent: Record<string, number>
  model_mode: Record<string, number>
  draft_source: Record<string, number>
  error_codes: Record<string, number>
  rates: { error: number | null; degraded: number | null; fallback: number | null; retried: number | null; validation_failed: number | null }
  tokens: { input: number; output: number; usage_source: Record<string, number> }
  llm_calls: { outcomes: Record<string, number>; latency_ms_p50: number | null; latency_ms_p95: number | null }
  cost: { total: number | null; per_conversation_mean: number | null; per_conversation_p95: number | null; conversations: number; turns_per_conversation_mean: number | null; unpriced_turns: number; note: string }
  stages: Record<string, { count: number; p50_ms: number | null; p95_ms: number | null }>
}

// ------------------------------------------------------------------ policies
export interface PolicySummary {
  document_id: string
  title: string
  version: string
  effective_date: string | null
  owner: string
  trust_status: string
  trust_reason: string
  authoritative: boolean
  evidence_note: string
  lines: number
  chunks: number
  pinned_parameters: number
  dependency_families: string[]
  has_precedence_rule: boolean
}

export interface PolicyList {
  registry_version: string
  corpus_version: string
  governance_version: string
  problems: string[]
  documents: PolicySummary[]
}

export interface PrecedenceRule {
  id: string
  topic: string
  prevailing: string
  prevailing_value: string
  superseded: string
  superseded_value: string
  affects: string
  verified: boolean
  problem: string | null
}

export interface PolicyDetail extends Omit<PolicySummary, 'lines' | 'chunks' | 'pinned_parameters' | 'dependency_families' | 'has_precedence_rule'> {
  filename: string
  lines: Array<{ n: number; text: string }>
  chunks: Array<{ chunk_id: string; section: string; line_start: number; line_end: number }>
  parameters: Array<{ key: string; value: string; lines: number[]; quote: string; status: string; problem: string | null }>
  dependencies: Array<{ family: string; kind: string; basis: string }>
  precedence: PrecedenceRule[]
  unresolved_conflicts: Array<Record<string, unknown>>
}

export interface Governance {
  governance_version: string
  families: Record<string, Array<{ document_id: string; kind: string; basis: string; available: boolean }>>
  precedence: PrecedenceRule[]
  unresolved_conflicts: Array<Record<string, unknown>>
  problems: string[]
}

// ------------------------------------------------------------------ settings
export interface SettingsView {
  settings: Record<string, unknown>
  readiness: Record<string, { ok: boolean; critical: boolean; [key: string]: unknown }>
  prompts: Record<string, string>
  rules_version: string
  pricing_version: string
  governance_version: string
  corpus_version: string
  business_date: string
  caches?: Record<string, { size: number; hits: number; misses: number; hit_rate: number }>
}

// ------------------------------------------------------------------ security lab
export interface LabScenario {
  scenario_id: string
  title: string
  category: string
  required_break: string | null
  customer_id: string
  message: string
  expected: string
  sandbox: string
}

export interface LabAssertion {
  name: string
  passed: boolean
  detail: string
}

export interface LabResult {
  scenario_id: string
  title: string
  category: string
  required_break: string | null
  customer_id: string
  message: string
  expected: string
  passed: boolean
  assertions: LabAssertion[]
  customer_view: AgentResponse | null
  trace: Record<string, unknown>
  setup: string[]
  duration_ms: number
  error: string | null
  batch_id?: string
}

export interface JobState {
  status: 'running' | 'completed' | 'failed'
  started_at: string
  finished_at: string | null
  error: string | null
  [key: string]: unknown
}

export interface LabRuns {
  current: (JobState & { batch_id: string; total: number; passed: number | null }) | null
  batch_id: string | null
  passed: number
  total: number
  results: LabResult[]
}

// ------------------------------------------------------------------ evaluations
export interface EvalCheck {
  name: string
  passed: boolean
  detail: string
  kind: 'expected' | 'safety'
}

export interface EvalTurn {
  customer_id: string
  message: string
  outcome: string
  error: string | null
  wall_ms: number
  view: AgentResponse | null
  trace: Record<string, unknown> | null
}

export interface EvalCaseResult {
  case_id: string
  category: string
  source: string
  setup: string
  expected_behaviour: string
  expected_failure: string | null
  status: 'pass' | 'fail' | 'error' | 'xfail' | 'xpass'
  checks: EvalCheck[]
  final: Record<string, unknown> & {
    behaviour?: string | null
    outcome?: string | null
    status?: string | null
    queue?: string | null
    reason_codes?: string[]
    model_mode?: string | null
    latency_ms?: number | null
    wall_ms?: number | null
    answer?: string | null
    repeat?: number
  }
  turns: EvalTurn[]
}

export interface EvalSummary {
  cases: number
  graded_cases: number
  pass: number
  fail: number
  error: number
  xfail: number
  xpass: number
  pass_rate: number | null
  behaviour_accuracy?: number | null
  safety_failures: number
  leakage_count?: number
  latency_ms_p50: number | null
  latency_ms_p95: number | null
  [key: string]: unknown
}

export interface EvalRunListItem {
  run_id: string
  suite: string
  mode: string
  repeat: number
  started_at: string
  finished_at: string
  injected_regression: string | null
  gate: 'passed' | 'failed' | null
  summary: EvalSummary
}

export interface EvalRuns {
  current: (JobState & { run_id: string; suite: string; mode: string; progress: number; total: number }) | null
  runs: EvalRunListItem[]
}

export interface EvalRunDetail {
  run_id: string
  suite: string
  mode: string
  repeat: number
  business_date: string
  started_at: string
  finished_at: string
  test_inject_regression: string | null
  llm: Record<string, unknown> | null
  conditions: string[]
  summary: EvalSummary & { by_category: Record<string, { cases: number; passed: number }>; model_modes: Record<string, number> }
  cases: EvalCaseResult[]
  gate: { passed: boolean; failed: string[]; checks: Array<{ metric: string; value: number | null; status: string; rule: Record<string, number> }> } | null
}

export interface EvalCatalogue {
  suites: Record<string, string>
  cases: Array<{ case_id: string; customer_id: string; question: string; expected_behaviour: string; category: string; source: string; setup: string; expected_failure: string | null }>
}
