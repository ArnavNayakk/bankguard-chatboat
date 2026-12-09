// Operational view over real traces: headline metrics for a window, latency per request, distributions,
// per-stage latency, and a trace explorer whose drawer shows the span waterfall, model calls, tool calls,
// retrieval candidates and validation for one request.

import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Activity, AlertOctagon, RefreshCw, Timer } from 'lucide-react'
import { apiRequest } from '../lib/api'
import { useDebounced } from '../lib/hooks'
import { BEHAVIOUR_LABEL, cn, dateTime, money, ms, pct } from '../lib/format'
import type { Metrics, Paged, TraceDetail, TraceRow } from '../types/api'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Field,
  KeyValue,
  Mono,
  PageHeader,
  Segmented,
  Pager,
  Spinner,
  StatCard,
  behaviourTone,
  inputClass,
  statusTone,
} from '../components/ui'
import { BarList, LatencyScatter, SERIES_1, VolumeChart, recordToBars } from '../components/charts'
import { Drawer } from '../components/Drawer'

const WINDOWS = ['1h', '24h', '7d', 'all'] as const
const PAGE = 25

export function ObservabilityPage() {
  const [params, setParams] = useSearchParams()
  const [win, setWin] = useState<(typeof WINDOWS)[number]>('24h')
  const [includeSandbox, setIncludeSandbox] = useState(false)
  const openTrace = params.get('trace')

  const metrics = useQuery({
    queryKey: ['admin', 'metrics', win, includeSandbox],
    queryFn: ({ signal }) => apiRequest<Metrics>('/api/v1/admin/metrics', { role: 'admin', signal, query: { window: win, include_sandbox: includeSandbox } }),
    refetchInterval: 15_000,
  })
  const recent = useQuery({
    queryKey: ['admin', 'traces', 'recent', includeSandbox],
    queryFn: ({ signal }) =>
      apiRequest<Paged<TraceRow>>('/api/v1/admin/traces', { role: 'admin', signal, query: { limit: 200, include_sandbox: includeSandbox } }),
    refetchInterval: 15_000,
  })

  const since = metrics.data?.since ? Date.parse(metrics.data.since.endsWith('Z') || metrics.data.since.includes('+') ? metrics.data.since : `${metrics.data.since}Z`) : null
  const points = useMemo(
    () =>
      (recent.data?.items ?? [])
        .map((t) => ({
          t: Date.parse(/[zZ]|[+-]\d\d:\d\d$/.test(t.created_at) ? t.created_at : `${t.created_at}Z`),
          latency: t.latency_ms,
          status: t.status,
          preview: t.query_preview,
        }))
        .filter((p) => since === null || p.t >= since),
    [recent.data, since],
  )

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title="Monitoring"
        description="Every customer request is traced: stages, model calls, tool calls, retrieval and validation. Figures are computed from stored traces, not estimated."
        actions={
          <>
            <Segmented label="Time window" value={win} onChange={setWin} items={WINDOWS.map((w) => ({ value: w, label: w }))} />
            <label className="flex items-center gap-1.5 text-xs text-slate-600">
              <input type="checkbox" className="accent-brand-600" checked={includeSandbox} onChange={(e) => setIncludeSandbox(e.target.checked)} />
              Include sandboxes
            </label>
            <Button size="sm" onClick={() => void Promise.all([metrics.refetch(), recent.refetch()])} aria-label="Refresh">
              <RefreshCw className={cn('h-3.5 w-3.5', (metrics.isFetching || recent.isFetching) && 'animate-spin')} aria-hidden />
            </Button>
          </>
        }
      />

      {metrics.isPending ? (
        <Spinner label="Computing metrics" />
      ) : metrics.isError ? (
        <ErrorState error={metrics.error} onRetry={() => void metrics.refetch()} />
      ) : (
        <MetricsPanels m={metrics.data} points={points} win={win} />
      )}

      <TraceExplorer includeSandbox={includeSandbox} onOpen={(id) => setParams({ trace: id })} />

      <Drawer
        open={openTrace !== null}
        onOpenChange={(o) => !o && setParams({}, { replace: true })}
        title="Trace"
        description={openTrace ?? undefined}
        wide
      >
        {openTrace && <TraceDetailView traceId={openTrace} />}
      </Drawer>
    </div>
  )
}

function MetricsPanels({ m, points, win }: { m: Metrics; points: Parameters<typeof LatencyScatter>[0]['points']; win: string }) {
  const tools = Object.entries(m.stages)
    .filter(([name]) => name.startsWith('tool.'))
    .map(([name, s]) => ({ name: name.replace('tool.', ''), value: s.count, hint: `P95 ${ms(s.p95_ms)}` }))
  const stages = Object.entries(m.stages).sort((a, b) => (b[1].p95_ms ?? 0) - (a[1].p95_ms ?? 0))
  const maxStage = Math.max(1, ...stages.map(([, s]) => s.p95_ms ?? 0))
  if (m.requests === 0) {
    return (
      <Card className="mb-5">
        <EmptyState title={`No requests in the last ${m.window}`} hint="Ask the assistant something as a customer, or widen the window." />
      </Card>
    )
  }
  return (
    <div className="mb-5 flex flex-col gap-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <StatCard label="Requests" value={m.requests} hint={`window ${m.window}`} icon={<Activity className="h-4 w-4" />} />
        <StatCard label="P50 latency" value={ms(m.latency_ms.p50)} icon={<Timer className="h-4 w-4" />} />
        <StatCard label="P95 latency" value={ms(m.latency_ms.p95)} hint={`max ${ms(m.latency_ms.max)}`} icon={<Timer className="h-4 w-4" />} />
        <StatCard label="Error rate" value={pct(m.rates.error)} tone={(m.rates.error ?? 0) > 0 ? 'red' : 'green'} icon={<AlertOctagon className="h-4 w-4" />} />
        <StatCard label="Degraded" value={pct(m.rates.degraded)} tone={(m.rates.degraded ?? 0) > 0 ? 'amber' : undefined} />
        <StatCard label="Model fallback" value={pct(m.rates.fallback)} />
        <StatCard label="Validation rejects" value={pct(m.rates.validation_failed)} hint="drafts rejected by the validator" />
        <StatCard
          label="Cost"
          value={money(m.cost.total)}
          hint={m.cost.unpriced_turns ? `${m.cost.unpriced_turns} unpriced turn(s)` : `${m.tokens.input + m.tokens.output} tokens`}
        />
      </div>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card title="Request volume" subtitle={`Requests per ${win === '1h' ? 'minute' : win === '24h' ? 'hour' : 'day'} (latest 200 traces)`} className="lg:col-span-2">
          <VolumeChart points={points} bucket={win === '1h' ? 'minute' : win === '24h' ? 'hour' : 'day'} />
        </Card>
        <Card title="Tool calls" subtitle="Calls in this window, by tool">
          <BarList label="Tool calls" data={tools} emptyText="No tool calls in this window" />
          <div className="mt-4 border-t border-slate-100 pt-3">
            <BarList label="Model mode" data={recordToBars(m.model_mode)} />
          </div>
        </Card>
      </div>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card title="Latency per request" className="lg:col-span-2">
          <LatencyScatter points={points} />
          <p className="mt-1 text-[11px] text-slate-500">One dot per request (latest 200). Hover a dot for the request.</p>
        </Card>
        <Card title="Outcome">
          <BarList
            label="Behaviour distribution"
            data={recordToBars(m.behaviour).map((d) => ({ ...d, name: BEHAVIOUR_LABEL[d.name] ?? d.name }))}
          />
          <div className="mt-4 border-t border-slate-100 pt-3">
            <BarList label="Status distribution" data={recordToBars(m.status)} />
          </div>
        </Card>
      </div>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card title="Stage latency (P50 / P95)" className="lg:col-span-2">
          <div className="scroll-thin overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-left uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="pb-2 font-medium">Stage</th>
                  <th className="pb-2 font-medium">Calls</th>
                  <th className="pb-2 text-right font-medium">P50</th>
                  <th className="pb-2 text-right font-medium">P95</th>
                  <th className="w-1/3 pb-2 pl-3 font-medium">P95 relative</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {stages.map(([name, s]) => (
                  <tr key={name}>
                    <td className="py-1.5 font-mono text-slate-700">{name}</td>
                    <td className="py-1.5 tabular-nums text-slate-600">{s.count}</td>
                    <td className="py-1.5 text-right tabular-nums">{ms(s.p50_ms)}</td>
                    <td className="py-1.5 text-right tabular-nums font-medium">{ms(s.p95_ms)}</td>
                    <td className="py-1.5 pl-3">
                      <span className="block h-2 rounded-r-[4px] bg-slate-100">
                        <span className="block h-2 rounded-r-[4px]" style={{ width: `${Math.max(1, ((s.p95_ms ?? 0) / maxStage) * 100)}%`, background: SERIES_1 }} />
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="Model calls and errors">
          <div className="flex flex-col gap-4">
            <div>
              <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">LLM calls</div>
              <KeyValue
                rows={[
                  ['Outcomes', Object.entries(m.llm_calls.outcomes).map(([k, v]) => `${k} ${v}`).join(', ') || 'none'],
                  ['P50 / P95', `${ms(m.llm_calls.latency_ms_p50)} / ${ms(m.llm_calls.latency_ms_p95)}`],
                  ['Tokens in / out', `${m.tokens.input} / ${m.tokens.output}`],
                  ['Token source', Object.entries(m.tokens.usage_source).map(([k, v]) => `${k} ${v}`).join(', ') || 'N/A'],
                ]}
              />
            </div>
            <div className="border-t border-slate-100 pt-3">
              <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Error codes</div>
              <BarList label="Error codes" data={recordToBars(m.error_codes)} emptyText="No errors in this window" />
            </div>
            <p className="text-[11px] text-slate-500">{m.cost.note}</p>
          </div>
        </Card>
      </div>
    </div>
  )
}

function TraceExplorer({ includeSandbox, onOpen }: { includeSandbox: boolean; onOpen: (id: string) => void }) {
  const [filters, setFilters] = useState({ status: '', intent: '', customer_id: '', error_code: '' })
  const [offset, setOffset] = useState(0)
  const debounced = useDebounced(filters, 300)
  const query = { ...debounced, include_sandbox: includeSandbox, limit: PAGE, offset }
  const traces = useQuery({
    queryKey: ['admin', 'traces', query],
    queryFn: ({ signal }) => apiRequest<Paged<TraceRow>>('/api/v1/admin/traces', { role: 'admin', signal, query }),
    placeholderData: keepPreviousData,
    refetchInterval: 15_000,
  })
  const set = (k: keyof typeof filters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    setFilters((f) => ({ ...f, [k]: e.target.value }))
    setOffset(0)
  }
  return (
    <Card title="Trace explorer" bodyClassName="p-0">
      <div className="flex flex-wrap items-end gap-3 border-b border-slate-100 px-4 py-3">
        <Field label="Status">
          <select className={inputClass} value={filters.status} onChange={set('status')}>
            {['', 'completed', 'degraded', 'temporary_failure', 'error'].map((s) => (
              <option key={s} value={s}>
                {s || 'Any'}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Intent">
          <input className={inputClass} value={filters.intent} onChange={set('intent')} placeholder="e.g. POLICY_INFO" maxLength={48} />
        </Field>
        <Field label="Customer">
          <input className={inputClass} value={filters.customer_id} onChange={set('customer_id')} placeholder="CUST-1001" maxLength={32} />
        </Field>
        <Field label="Error code">
          <input className={inputClass} value={filters.error_code} onChange={set('error_code')} placeholder="e.g. LLM_UNAVAILABLE" maxLength={48} />
        </Field>
      </div>
      {traces.isPending ? (
        <Spinner label="Loading traces" />
      ) : traces.isError ? (
        <ErrorState error={traces.error} onRetry={() => void traces.refetch()} />
      ) : traces.data.items.length === 0 ? (
        <EmptyState title="No traces match" hint="Traces appear as soon as a customer asks something." />
      ) : (
        <>
          <div className="scroll-thin overflow-x-auto">
            <table aria-label="Traces" className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-[11px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-3 py-2.5 font-semibold">Time</th>
                  <th className="px-3 py-2.5 font-semibold">Customer</th>
                  <th className="px-3 py-2.5 font-semibold">Query</th>
                  <th className="px-3 py-2.5 font-semibold">Intent</th>
                  <th className="px-3 py-2.5 font-semibold">Outcome</th>
                  <th className="px-3 py-2.5 text-right font-semibold">Latency</th>
                  <th className="px-3 py-2.5 font-semibold">Model</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {traces.data.items.map((t) => (
                  <tr key={t.id} className="cursor-pointer align-top hover:bg-slate-50" onClick={() => onOpen(t.id)}>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-500">{dateTime(t.created_at)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">
                      {t.customer_id}
                      {t.sandbox && (
                        <Badge className="ml-1" tone="violet">
                          {t.sandbox}
                        </Badge>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <button
                        type="button"
                        title={t.query_preview}
                        className="block w-[13rem] truncate text-left text-slate-700 hover:text-brand-700 xl:w-[16rem] 2xl:w-[24rem]"
                        onClick={() => onOpen(t.id)}
                      >
                        {t.query_preview}
                      </button>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 font-mono text-xs text-slate-700">{t.intent}</td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-col items-start gap-1">
                        {t.behaviour && <Badge tone={behaviourTone(t.behaviour)}>{BEHAVIOUR_LABEL[t.behaviour] ?? t.behaviour}</Badge>}
                        <span className="flex items-center gap-1.5 whitespace-nowrap text-[11px]">
                          <span className={t.status === 'completed' ? 'text-emerald-700' : 'text-amber-700'}>{t.status}</span>
                          {t.error_code && <span className="font-mono text-rose-600">{t.error_code}</span>}
                        </span>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{ms(t.latency_ms)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-600">
                      {t.model_mode}
                      {t.fallback_used && (
                        <Badge className="ml-1" tone="amber">
                          fallback
                        </Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={traces.data.total} limit={PAGE} offset={offset} onChange={setOffset} />
        </>
      )}
    </Card>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-6">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      {children}
    </section>
  )
}

export function TraceDetailView({ traceId }: { traceId: string }) {
  const trace = useQuery({
    queryKey: ['admin', 'trace', traceId],
    queryFn: ({ signal }) => apiRequest<TraceDetail>(`/api/v1/admin/traces/${encodeURIComponent(traceId)}`, { role: 'admin', signal }),
  })
  if (trace.isPending) return <Spinner label="Loading trace" />
  if (trace.isError) return <ErrorState error={trace.error} onRetry={() => void trace.refetch()} />
  const t = trace.data
  const s = t.summary
  const total = Math.max(1, t.latency_ms, ...t.spans.map((x) => x.start_ms + x.duration_ms))

  return (
    <div>
      <div className="mb-4 rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-700">&ldquo;{t.query_preview}&rdquo;</div>
      <div className="mb-6 grid gap-x-8 gap-y-2 sm:grid-cols-2">
        <KeyValue
          rows={[
            ['Status', <Badge key="s" tone={statusTone(t.status)}>{t.status}</Badge>],
            ['Behaviour', t.behaviour ? <Badge key="b" tone={behaviourTone(t.behaviour)}>{t.behaviour}</Badge> : 'N/A'],
            ['Intent', s.intent ? `${s.intent.intent} (${s.intent.source}, ${s.intent.confidence})` : t.intent ?? 'N/A'],
            ['Topics', s.intent?.topics.join(', ') || 'none'],
            ['Customer', t.customer_id ?? 'N/A'],
            ['Error', t.error_code ?? 'none'],
          ]}
        />
        <KeyValue
          rows={[
            ['Latency', ms(t.latency_ms)],
            ['Model', `${t.model_mode}${t.fallback_used ? ' (fallback used)' : ''}`],
            ['Models', t.models_used.join(', ') || 'none'],
            ['Retries / rejects', `${t.retries} / ${t.validation_failures}`],
            ['Tokens in / out', `${t.tokens_in} / ${t.tokens_out} (${t.usage_source})`],
            ['Cost', t.cost_estimate === null ? (t.cost_note ?? 'unpriced') : money(t.cost_estimate)],
          ]}
        />
      </div>

      <Section title={`Span waterfall (${t.spans.length} spans)`}>
        <div className="rounded-md border border-slate-200">
          {t.spans.map((sp, i) => {
            const left = (sp.start_ms / total) * 100
            const width = Math.max(0.4, (sp.duration_ms / total) * 100)
            return (
              <div key={i} className="grid grid-cols-[13rem_1fr_4.5rem] items-center gap-2 border-b border-slate-100 px-2 py-1 text-xs last:border-0">
                <span className={cn('truncate font-mono', sp.parent && 'pl-3', sp.status !== 'ok' ? 'text-red-600' : 'text-slate-700')} title={JSON.stringify(sp.attributes)}>
                  {sp.name}
                </span>
                <span className="relative h-3 rounded bg-slate-50">
                  <span
                    className="absolute top-0 h-3 rounded-[3px]"
                    style={{ left: `${left}%`, width: `${width}%`, background: sp.status === 'ok' ? SERIES_1 : '#dc2626' }}
                  />
                </span>
                <span className="text-right tabular-nums text-slate-600">{ms(sp.duration_ms)}</span>
              </div>
            )
          })}
        </div>
        <p className="mt-1 text-[11px] text-slate-500">Hover a span name for its attributes. Red marks a span that did not finish ok.</p>
      </Section>

      {s.llm_calls && s.llm_calls.length > 0 && (
        <Section title="Model calls">
          <div className="scroll-thin overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-left uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="pb-1 font-medium">Purpose</th>
                  <th className="pb-1 font-medium">Provider / model</th>
                  <th className="pb-1 font-medium">Prompt</th>
                  <th className="pb-1 font-medium">Tokens</th>
                  <th className="pb-1 text-right font-medium">Latency</th>
                  <th className="pb-1 font-medium">Outcome</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {s.llm_calls.map((c, i) => (
                  <tr key={i}>
                    <td className="py-1">{c.purpose}</td>
                    <td className="py-1">
                      {c.provider} · <span className="font-mono">{c.model}</span>
                    </td>
                    <td className="py-1 font-mono" title={c.prompt_hash}>
                      {c.prompt_version}
                    </td>
                    <td className="py-1 tabular-nums">
                      {c.input_tokens}/{c.output_tokens} <span className="text-slate-400">{c.usage_source}</span>
                    </td>
                    <td className="py-1 text-right tabular-nums">{ms(c.latency_ms)}</td>
                    <td className="py-1">
                      <Badge tone={c.outcome === 'ok' ? 'green' : 'red'}>{c.outcome}</Badge>
                      {c.fallback && <Badge className="ml-1" tone="amber">fallback</Badge>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}

      {t.tool_calls.length > 0 && (
        <Section title="Tool calls">
          <ul className="flex flex-col gap-1 text-xs">
            {t.tool_calls.map((c, i) => (
              <li key={i} className="flex flex-wrap items-center gap-2">
                <Mono>{c.tool}</Mono>
                {c.attempt !== undefined && <span className="text-slate-500">attempt {c.attempt}</span>}
                <Badge tone={c.outcome === 'ok' ? 'green' : 'amber'}>{c.outcome}</Badge>
                {c.latency_ms !== undefined && <span className="tabular-nums text-slate-500">{ms(c.latency_ms)}</span>}
                {c.output_problems && c.output_problems.length > 0 && <span className="text-red-600">{c.output_problems.join('; ')}</span>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {s.retrieval && (
        <Section title={`Retrieval (${s.retrieval.candidates.length} candidates${s.retrieval.semantic_available ? '' : ', keyword only'})`}>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-left uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="pb-1 font-medium">#</th>
                  <th className="pb-1 font-medium">Chunk</th>
                  <th className="pb-1 text-right font-medium">RRF</th>
                  <th className="pb-1 text-right font-medium">BM25 rank</th>
                  <th className="pb-1 text-right font-medium">Vector rank</th>
                  <th className="pb-1 text-right font-medium">Cosine</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {s.retrieval.candidates.map((c) => (
                  <tr key={c.chunk_id}>
                    <td className="py-1 tabular-nums">{c.rank}</td>
                    <td className="py-1 font-mono">{c.chunk_id}</td>
                    <td className="py-1 text-right tabular-nums">{c.rrf.toFixed(4)}</td>
                    <td className="py-1 text-right tabular-nums">{c.bm25_rank ?? 'N/A'}</td>
                    <td className="py-1 text-right tabular-nums">{c.vector_rank ?? 'N/A'}</td>
                    <td className="py-1 text-right tabular-nums">{c.cosine === null ? 'N/A' : c.cosine.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {s.retrieval.notes.length > 0 && <p className="mt-1 text-[11px] text-slate-500">{s.retrieval.notes.join(' · ')}</p>}
        </Section>
      )}

      {s.expansion && (s.expansion.expanded.length > 0 || s.expansion.missing_mandatory.length > 0) && (
        <Section title="Governed expansion">
          <ul className="flex flex-col gap-1 text-xs">
            {s.expansion.expanded.map((e, i) => (
              <li key={i}>
                <Badge tone="blue">{e.family}</Badge> <span className="font-mono">{e.document_id}</span> <span className="text-slate-500">{e.basis}</span>
              </li>
            ))}
          </ul>
          {s.expansion.missing_mandatory.length > 0 && (
            <p className="mt-1 text-xs text-red-600">Missing mandatory: {s.expansion.missing_mandatory.join(', ')}</p>
          )}
        </Section>
      )}

      <Section title="Draft and validation">
        <KeyValue
          rows={[
            ['Draft source', String(s.draft_source ?? s.draft?.source ?? 'N/A')],
            ['Draft attempts', String(s.draft?.attempts ?? 'N/A')],
            ['Rejected drafts', String(s.draft?.rejected?.length ?? 0)],
            ['Final validation', s.validation ? `${s.validation.ok ? 'passed' : 'failed'} · ${s.validation.checked} claims checked` : 'N/A'],
            ['Codes', s.validation?.codes.join(', ') || 'none'],
          ]}
        />
      </Section>

      <details className="rounded-md border border-slate-200 px-3 py-2 text-xs">
        <summary className="cursor-pointer font-medium text-slate-600">Raw trace summary (JSON)</summary>
        <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap break-all text-[11px] text-slate-700">{JSON.stringify(s, null, 2)}</pre>
      </details>
    </div>
  )
}
