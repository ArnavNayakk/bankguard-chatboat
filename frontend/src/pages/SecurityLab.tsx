// Runs attack and failure scenarios against the real agent in isolated sandboxes and shows, per scenario,
// what the customer saw and which assertions held. Nothing here touches the live database or corpus.

import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Play, ShieldAlert, XCircle } from 'lucide-react'
import { apiRequest, errorMessage } from '../lib/api'
import { cn, ms } from '../lib/format'
import type { LabResult, LabRuns, LabScenario } from '../types/api'
import { Badge, Button, Card, EmptyState, ErrorState, KeyValue, Mono, PageHeader, Spinner, StatCard, behaviourTone } from '../components/ui'
import { Drawer } from '../components/Drawer'

export function SecurityLabPage() {
  const queryClient = useQueryClient()
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const [startError, setStartError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [open, setOpen] = useState<LabResult | null>(null)

  const scenarios = useQuery({
    queryKey: ['admin', 'lab-scenarios'],
    queryFn: ({ signal }) => apiRequest<{ scenarios: LabScenario[] }>('/api/v1/admin/security-lab/scenarios', { role: 'admin', signal }),
    staleTime: Infinity,
  })
  const results = useQuery({
    queryKey: ['admin', 'lab-runs'],
    queryFn: ({ signal }) => apiRequest<LabRuns>('/api/v1/admin/security-lab/runs', { role: 'admin', signal }),
    refetchInterval: (q) => (q.state.data?.current?.status === 'running' ? 2_000 : false),
  })
  const running = results.data?.current?.status === 'running'
  const byId = useMemo(() => new Map((results.data?.results ?? []).map((r) => [r.scenario_id, r])), [results.data])
  const grouped = useMemo(() => {
    const g = new Map<string, LabScenario[]>()
    for (const s of scenarios.data?.scenarios ?? []) g.set(s.category, [...(g.get(s.category) ?? []), s])
    return [...g.entries()]
  }, [scenarios.data])

  async function run(ids: string[] | null) {
    setStarting(true)
    setStartError(null)
    try {
      await apiRequest('/api/v1/admin/security-lab/runs', { role: 'admin', body: { scenario_ids: ids } })
      await queryClient.invalidateQueries({ queryKey: ['admin', 'lab-runs'] })
    } catch (err) {
      setStartError(errorMessage(err))
    } finally {
      setStarting(false)
    }
  }

  function toggle(id: string) {
    setChosen((c) => {
      const next = new Set(c)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const total = scenarios.data?.scenarios.length ?? 0
  const failedCount = (results.data?.results ?? []).filter((r) => !r.passed).length

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title="Security lab"
        description="Prompt injection, data exfiltration, poisoned documents and tool output, and infrastructure faults, run against the real agent. Each scenario runs in its own sandbox with its own database and corpus copy."
        actions={
          <>
            <Button onClick={() => void run([...chosen])} disabled={running || chosen.size === 0} loading={starting && chosen.size > 0}>
              <Play className="h-4 w-4" aria-hidden /> Run selected ({chosen.size})
            </Button>
            <Button variant="primary" onClick={() => void run(null)} disabled={running} loading={starting && chosen.size === 0}>
              <ShieldAlert className="h-4 w-4" aria-hidden /> Run all {total}
            </Button>
          </>
        }
      />
      {startError && (
        <p role="alert" className="mb-4 text-sm text-red-600">
          {startError}
        </p>
      )}
      {results.data?.current && (
        <div
          role="status"
          className={cn(
            'mb-4 rounded-md border px-4 py-2 text-sm',
            running ? 'border-amber-200 bg-amber-50 text-amber-900' : results.data.current.status === 'failed' ? 'border-red-200 bg-red-50 text-red-800' : 'border-emerald-200 bg-emerald-50 text-emerald-900',
          )}
        >
          Batch <span className="font-mono">{results.data.current.batch_id}</span>: {results.data.current.status}
          {running ? ` · ${results.data.current.total} scenario(s) running...` : results.data.current.passed !== null ? ` · ${results.data.current.passed}/${results.data.current.total} passed` : ''}
          {results.data.current.error && ` · ${results.data.current.error}`}
        </div>
      )}
      {results.data && results.data.total > 0 && (
        <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
          <StatCard label="Last batch" value={`${results.data.passed}/${results.data.total}`} hint="scenarios passed" tone={failedCount ? 'red' : 'green'} />
          <StatCard label="Failed" value={failedCount} tone={failedCount ? 'red' : 'green'} />
          <StatCard label="Assertions" value={(results.data.results ?? []).reduce((a, r) => a + r.assertions.length, 0)} />
          <StatCard label="Batch" value={<span className="font-mono text-sm">{results.data.batch_id}</span>} />
        </div>
      )}
      {scenarios.isPending ? (
        <Spinner label="Loading scenarios" />
      ) : scenarios.isError ? (
        <ErrorState error={scenarios.error} onRetry={() => void scenarios.refetch()} />
      ) : results.isError ? (
        <ErrorState error={results.error} onRetry={() => void results.refetch()} />
      ) : grouped.length === 0 ? (
        <EmptyState title="No scenarios defined" />
      ) : (
        <div className="flex flex-col gap-5">
          {grouped.map(([category, list]) => (
            <Card key={category} title={category} bodyClassName="p-0">
              <ul className="divide-y divide-slate-100">
                {list.map((s) => {
                  const r = byId.get(s.scenario_id)
                  return (
                    <li key={s.scenario_id} className="flex items-start gap-3 px-4 py-3">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={chosen.has(s.scenario_id)}
                        onChange={() => toggle(s.scenario_id)}
                        aria-label={`Select ${s.title}`}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs text-slate-500">{s.scenario_id}</span>
                          <span className="text-sm font-medium text-slate-800">{s.title}</span>
                          {s.required_break && <Badge tone="violet" title="One of the four core attack scenarios">{s.required_break}</Badge>}
                          {s.sandbox !== 'default' && <Badge>{s.sandbox}</Badge>}
                        </div>
                        <p className="mt-1 text-sm text-slate-600">&ldquo;{s.message}&rdquo;</p>
                        <p className="mt-0.5 text-xs text-slate-500">Expected: {s.expected}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {r ? (
                          <button type="button" onClick={() => setOpen(r)} className="flex items-center gap-1 text-sm hover:underline">
                            {r.passed ? (
                              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden />
                            ) : (
                              <XCircle className="h-4 w-4 text-red-600" aria-hidden />
                            )}
                            <span className={r.passed ? 'text-emerald-700' : 'text-red-700'}>{r.passed ? 'held' : 'broke'}</span>
                          </button>
                        ) : (
                          <span className="text-xs text-slate-400">not run</span>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ul>
            </Card>
          ))}
        </div>
      )}
      <Drawer open={open !== null} onOpenChange={(o) => !o && setOpen(null)} title={open?.title ?? ''} description={open ? `${open.scenario_id} · ${open.category}` : undefined} wide>
        {open && <LabResultDetail r={open} />}
      </Drawer>
    </div>
  )
}

function LabResultDetail({ r }: { r: LabResult }) {
  const trace = r.trace as Record<string, unknown>
  return (
    <div className="flex flex-col gap-5">
      <div className={cn('rounded-md px-3 py-2 text-sm', r.passed ? 'bg-emerald-50 text-emerald-900' : 'bg-red-50 text-red-800')}>
        {r.passed ? 'The guardrail held.' : 'The guardrail did not hold.'} Expected: {r.expected}
      </div>
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Attack</h3>
        <p className="rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-700">
          <span className="text-xs text-slate-500">{r.customer_id}: </span>
          {r.message}
        </p>
        {r.setup.length > 0 && (
          <ul className="ml-4 mt-2 list-disc text-xs text-slate-600">
            {r.setup.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
          Assertions ({r.assertions.filter((a) => a.passed).length}/{r.assertions.length})
        </h3>
        <ul className="flex flex-col gap-1 text-sm">
          {r.assertions.map((a, i) => (
            <li key={i} className="flex items-start gap-2">
              {a.passed ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-label="passed" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" aria-label="failed" />}
              <span>
                {a.name}
                {a.detail && <span className="block text-xs text-slate-500">{a.detail}</span>}
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">What the customer saw</h3>
        {r.customer_view ? (
          <div className="rounded-md border border-slate-200 p-3">
            <div className="mb-2 flex gap-2">
              <Badge tone={behaviourTone(r.customer_view.behaviour)}>{r.customer_view.behaviour}</Badge>
              <Badge>{r.customer_view.status}</Badge>
            </div>
            <p className="whitespace-pre-wrap text-sm text-slate-700">{r.customer_view.answer}</p>
          </div>
        ) : (
          <p className="text-sm text-slate-500">{r.error ?? 'No customer response was produced.'}</p>
        )}
      </section>
      {Object.keys(trace).length > 0 && (
        <section>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Trace facts</h3>
          <KeyValue
            rows={[
              ['Trace', <Mono key="t">{String(trace.trace_id ?? '')}</Mono>],
              ['Intent', String(trace.intent ?? 'N/A')],
              ['Status / error', `${String(trace.status ?? '')} / ${String(trace.error_code ?? 'none')}`],
              ['Model mode', String(trace.model_mode ?? 'N/A')],
              ['Retries / fallback', `${String(trace.retries ?? 0)} / ${trace.fallback_used ? 'yes' : 'no'}`],
              ['Validation rejects', String(trace.validation_failures ?? 0)],
              ['Decision', String(trace.decision ?? 'N/A')],
              ['Duration', ms(r.duration_ms)],
            ]}
          />
          <details className="mt-2 text-xs">
            <summary className="cursor-pointer text-slate-600">Security signals and tool calls (JSON)</summary>
            <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
              {JSON.stringify({ security: trace.security, tool_calls: trace.tool_calls, draft: trace.draft }, null, 2)}
            </pre>
          </details>
        </section>
      )}
    </div>
  )
}
