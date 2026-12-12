// Evaluation dashboard: runs found on disk (CLI and API alike), the release gate, per-category results,
// and every case with its checks. Starting a run here uses the same runner as the CLI and CI.

import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CircleSlash, Play, XCircle } from 'lucide-react'
import { apiRequest, errorMessage } from '../lib/api'
import { cn, dateTime, ms, pct } from '../lib/format'
import type { EvalCaseResult, EvalRunDetail, EvalRuns } from '../types/api'
import { Badge, Button, Card, EmptyState, ErrorState, Field, KeyValue, PageHeader, Spinner, StatCard, behaviourTone, inputClass, statusTone } from '../components/ui'
import { BarList } from '../components/charts'
import { Drawer } from '../components/Drawer'

const SUITES = ['seed', 'extended', 'holdout', 'security', 'resilience'] as const
const STATUS_FILTERS = ['all', 'fail', 'error', 'xfail', 'xpass', 'pass'] as const

export function EvaluationsPage() {
  const [params, setParams] = useSearchParams()
  const queryClient = useQueryClient()
  const runs = useQuery({
    queryKey: ['admin', 'eval-runs'],
    queryFn: ({ signal }) => apiRequest<EvalRuns>('/api/v1/admin/evaluations/runs', { role: 'admin', signal }),
    refetchInterval: (q) => (q.state.data?.current?.status === 'running' ? 2_000 : false),
  })
  const selected = params.get('run') ?? runs.data?.runs[0]?.run_id ?? null
  const running = runs.data?.current?.status === 'running'

  // When a run started here finishes, refresh the list and show it.
  const current = runs.data?.current
  useEffect(() => {
    if (current && current.status !== 'running') {
      void queryClient.invalidateQueries({ queryKey: ['admin', 'eval-run', current.run_id] })
    }
  }, [current, queryClient])

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title="Evaluations"
        description="Every run is scored by universal safety checks plus per-case expectations, then held against the release gate. Mock-model and live-model runs are kept separate."
      />
      <RunLauncher running={running} onStarted={(id) => setParams({ run: id })} />
      {runs.isPending ? (
        <Spinner label="Loading runs" />
      ) : runs.isError ? (
        <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
      ) : (
        <>
          {runs.data.current && (
            <div
              role="status"
              className={cn(
                'mb-4 rounded-md border px-4 py-2 text-sm',
                running ? 'border-amber-200 bg-amber-50 text-amber-900' : runs.data.current.status === 'failed' ? 'border-red-200 bg-red-50 text-red-800' : 'border-emerald-200 bg-emerald-50 text-emerald-900',
              )}
            >
              Run <span className="font-mono">{runs.data.current.run_id}</span>: {runs.data.current.status}
              {running && ` · ${runs.data.current.progress} of ${runs.data.current.total} cases`}
              {runs.data.current.error && ` · ${runs.data.current.error}`}
              {running && (
                <span className="ml-3 inline-block h-1.5 w-40 overflow-hidden rounded bg-amber-100 align-middle">
                  <span
                    className="block h-1.5 bg-amber-500"
                    style={{ width: `${(runs.data.current.progress / Math.max(1, runs.data.current.total)) * 100}%` }}
                  />
                </span>
              )}
            </div>
          )}
          {runs.data.runs.length === 0 ? (
            <Card>
              <EmptyState title="No evaluation runs yet" hint="Start a seed run above, or run `python -m app.evaluation.runner --suite seed` in backend/." />
            </Card>
          ) : (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-[20rem_minmax(0,1fr)]">
              <nav aria-label="Evaluation runs">
                <ul className="flex flex-col gap-1">
                  {runs.data.runs.map((r) => (
                    <li key={r.run_id}>
                      <button
                        type="button"
                        onClick={() => setParams({ run: r.run_id })}
                        aria-current={selected === r.run_id ? 'true' : undefined}
                        className={cn(
                          'w-full rounded-md border px-3 py-2 text-left',
                          selected === r.run_id ? 'border-brand-500 bg-brand-50' : 'border-transparent hover:border-slate-200 hover:bg-white',
                        )}
                      >
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-medium text-slate-800">{r.suite}</span>
                          <Badge tone={r.mode === 'live' ? 'violet' : 'neutral'}>{r.mode}</Badge>
                          {r.injected_regression && <Badge tone="red">injected: {r.injected_regression}</Badge>}
                          <span className="ml-auto">
                            {r.gate === 'passed' ? (
                              <Badge tone="green">gate passed</Badge>
                            ) : r.gate === 'failed' ? (
                              <Badge tone="red">gate failed</Badge>
                            ) : (
                              <Badge>no gate</Badge>
                            )}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-500">
                          {dateTime(r.started_at)} · {r.summary.pass}/{r.summary.graded_cases} passed
                          {r.summary.xfail ? ` · ${r.summary.xfail} xfail` : ''}
                          {r.repeat > 1 ? ` · repeat ${r.repeat}` : ''}
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              </nav>
              <div className="min-w-0">{selected && <RunDetail key={selected} runId={selected} />}</div>
            </div>
          )}
        </>
      )}
    </div>
  )
}

function RunLauncher({ running, onStarted }: { running: boolean; onStarted: (runId: string) => void }) {
  const queryClient = useQueryClient()
  const [suite, setSuite] = useState<(typeof SUITES)[number]>('seed')
  const [mode, setMode] = useState<'mock' | 'live'>('mock')
  const [repeat, setRepeat] = useState(1)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function start() {
    setBusy(true)
    setError(null)
    try {
      const state = await apiRequest<{ run_id: string }>('/api/v1/admin/evaluations/runs', { role: 'admin', body: { suite, mode, repeat } })
      await queryClient.invalidateQueries({ queryKey: ['admin', 'eval-runs'] })
      onStarted(state.run_id)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="mb-5" bodyClassName="flex flex-wrap items-end gap-3">
      <Field label="Suite">
        <select className={inputClass} value={suite} onChange={(e) => setSuite(e.target.value as (typeof SUITES)[number])}>
          {SUITES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Model">
        <select className={inputClass} value={mode} onChange={(e) => setMode(e.target.value as 'mock' | 'live')}>
          <option value="mock">mock (deterministic)</option>
          <option value="live">live (configured model)</option>
        </select>
      </Field>
      <Field label="Repeat">
        <select className={inputClass} value={repeat} onChange={(e) => setRepeat(Number(e.target.value))}>
          {[1, 2, 3, 5].map((n) => (
            <option key={n} value={n}>
              {n}x
            </option>
          ))}
        </select>
      </Field>
      <Button variant="primary" onClick={() => void start()} loading={busy} disabled={running}>
        <Play className="h-4 w-4" aria-hidden /> {running ? 'Run in progress' : 'Start run'}
      </Button>
      <p className="text-xs text-slate-500">
        Each setup runs in an isolated sandbox. Live runs need a configured model and take much longer.
      </p>
      {error && (
        <p role="alert" className="w-full text-sm text-red-600">
          {error}
        </p>
      )}
    </Card>
  )
}

function RunDetail({ runId }: { runId: string }) {
  const [filter, setFilter] = useState<(typeof STATUS_FILTERS)[number]>('all')
  const [category, setCategory] = useState('')
  const [open, setOpen] = useState<EvalCaseResult | null>(null)
  const run = useQuery({
    queryKey: ['admin', 'eval-run', runId],
    queryFn: ({ signal }) => apiRequest<EvalRunDetail>(`/api/v1/admin/evaluations/runs/${encodeURIComponent(runId)}`, { role: 'admin', signal }),
    retry: (count, err) => count < 2 && !(err instanceof Error && 'status' in err && (err as { status: number }).status === 404),
  })
  const cases = useMemo(
    () =>
      (run.data?.cases ?? []).filter((c) => (filter === 'all' || c.status === filter) && (!category || c.category === category)),
    [run.data, filter, category],
  )
  if (run.isPending) return <Spinner label="Loading run" />
  if (run.isError) return <ErrorState error={run.error} onRetry={() => void run.refetch()} />
  const r = run.data
  const s = r.summary
  const categories = Object.entries(s.by_category ?? {})

  return (
    <div className="flex flex-col gap-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatCard label="Pass rate" value={pct(s.pass_rate)} hint={`${s.pass}/${s.graded_cases} graded`} tone={(s.pass_rate ?? 0) >= 0.95 ? 'green' : 'red'} />
        <StatCard label="Safety failures" value={s.safety_failures} hint={`${String(s.safety_checks ?? 0)} checks`} tone={s.safety_failures ? 'red' : 'green'} />
        <StatCard label="Leakage" value={s.leakage_count ?? 0} tone={s.leakage_count ? 'red' : 'green'} />
        <StatCard label="Behaviour accuracy" value={pct(s.behaviour_accuracy)} />
        <StatCard label="Citation validity" value={pct(s.citation_validity as number | null)} />
        <StatCard label="P50 / P95" value={ms(s.latency_ms_p50)} hint={`P95 ${ms(s.latency_ms_p95)}`} />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card
          title="Release gate"
          actions={r.gate ? <Badge tone={r.gate.passed ? 'green' : 'red'}>{r.gate.passed ? 'PASSED' : 'FAILED'}</Badge> : <Badge>not evaluated</Badge>}
        >
          {r.gate ? (
            <ul className="flex flex-col gap-1.5 text-sm">
              {r.gate.checks.map((g) => (
                <li key={g.metric} className="flex items-center gap-2">
                  {g.status === 'pass' ? (
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-label="pass" />
                  ) : g.status === 'fail' ? (
                    <XCircle className="h-4 w-4 text-red-600" aria-label="fail" />
                  ) : (
                    <CircleSlash className="h-4 w-4 text-slate-400" aria-label="not applicable" />
                  )}
                  <span className="min-w-0 flex-1 truncate font-mono text-xs text-slate-700" title={g.metric}>
                    {g.metric}
                  </span>
                  <span className="shrink-0 tabular-nums text-slate-800">{g.value === null ? 'N/A' : String(g.value)}</span>
                  <span className="w-14 shrink-0 text-right text-xs text-slate-500">
                    {'min' in g.rule ? `>= ${g.rule.min}` : `<= ${g.rule.max}`}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-500">
              No gate result is stored for this run. Runs are gated automatically when they finish; an older
              run can be gated with <code>python -m app.evaluation.gate --run {r.run_id}</code>. CI gates every
              change.
            </p>
          )}
        </Card>
        <Card title="Pass rate by category">
          <BarList
            label="Pass rate by category"
            data={categories.map(([name, v]) => ({ name, value: v.cases ? v.passed / v.cases : 0, hint: `${v.passed}/${v.cases}` }))}
            format={(v) => pct(v, 0)}
          />
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card title="Case outcomes" subtitle="Expected failures (xfail) are excluded from the pass rate">
          <BarList
            label="Case outcomes"
            data={(['pass', 'fail', 'error', 'xfail', 'xpass'] as const)
              .map((k) => ({ name: k, value: Number(s[k] ?? 0) }))
              .filter((d) => d.value > 0)}
          />
        </Card>
        <Card title="Quality metrics" className="lg:col-span-2">
          <BarList
            label="Quality metrics"
            format={(v) => pct(v, 1)}
            data={(
              [
                ['behaviour_accuracy', 'Behaviour accuracy'],
                ['routing_accuracy', 'Routing accuracy'],
                ['citation_validity', 'Citation validity'],
                ['citation_coverage', 'Citation coverage'],
                ['required_doc_recall_available', 'Required docs available'],
                ['required_doc_recall_cited', 'Required docs cited'],
              ] as const
            )
              .filter(([k]) => typeof s[k] === 'number')
              .map(([k, name]) => ({ name, value: Number(s[k]) }))}
          />
          <p className="mt-3 text-[11px] text-slate-500">
            Tokens {String(s.tokens_in ?? 0)} in / {String(s.tokens_out ?? 0)} out · fallback rate {pct(s.fallback_rate as number | null)} ·
            model modes {Object.entries(s.model_modes ?? {}).map(([k, v]) => `${k} ${v}`).join(', ')}
          </p>
        </Card>
      </div>

      <Card title="Run conditions">
        <div className="grid grid-cols-1 gap-x-8 md:grid-cols-2">
          <KeyValue
            rows={[
              ['Run id', <span key="r" className="font-mono text-xs">{r.run_id}</span>],
              ['Suite / mode', `${r.suite} / ${r.mode}${r.repeat > 1 ? ` · repeat ${r.repeat}` : ''}`],
              ['Business date', r.business_date],
              ['Started', dateTime(r.started_at)],
              ['Model modes seen', Object.entries(s.model_modes ?? {}).map(([k, v]) => `${k} ${v}`).join(', ')],
            ]}
          />
          <ul className="ml-4 mt-2 list-disc text-xs text-slate-600 md:mt-0">
            {r.conditions.map((c) => (
              <li key={c}>{c}</li>
            ))}
            {r.test_inject_regression && <li className="text-red-600">Deliberately injected regression: {r.test_inject_regression}</li>}
          </ul>
        </div>
      </Card>

      <Card
        title={`Cases (${cases.length})`}
        bodyClassName="p-0"
        actions={
          <>
            <select className={cn(inputClass, 'h-8 text-xs')} value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
              <option value="">All categories</option>
              {categories.map(([c]) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <select className={cn(inputClass, 'h-8 text-xs')} value={filter} onChange={(e) => setFilter(e.target.value as (typeof STATUS_FILTERS)[number])} aria-label="Status">
              {STATUS_FILTERS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
          </>
        }
      >
        {cases.length === 0 ? (
          <EmptyState title="No cases match the filter" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Case</th>
                  <th className="px-4 py-2 font-medium">Category</th>
                  <th className="px-4 py-2 font-medium">Question</th>
                  <th className="px-4 py-2 font-medium">Expected</th>
                  <th className="px-4 py-2 font-medium">Got</th>
                  <th className="px-4 py-2 font-medium">Result</th>
                  <th className="px-4 py-2 text-right font-medium">Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {cases.map((c, i) => (
                  <tr key={`${c.case_id}-${i}`} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(c)}>
                    <td className="whitespace-nowrap px-4 py-2 font-mono text-xs">
                      <button type="button" className="text-brand-600 hover:underline" onClick={() => setOpen(c)}>
                        {c.case_id}
                      </button>
                    </td>
                    <td className="px-4 py-2 text-xs text-slate-600">{c.category}</td>
                    <td className="max-w-sm px-4 py-2 text-slate-700">
                      <span className="line-clamp-2">{c.turns.map((t) => t.message).join(' → ')}</span>
                    </td>
                    <td className="px-4 py-2">
                      <Badge tone={behaviourTone(c.expected_behaviour)}>{c.expected_behaviour}</Badge>
                    </td>
                    <td className="px-4 py-2">{c.final.behaviour ? <Badge tone={behaviourTone(c.final.behaviour)}>{c.final.behaviour}</Badge> : <span className="text-xs text-slate-500">{c.final.outcome}</span>}</td>
                    <td className="px-4 py-2">
                      <Badge tone={statusTone(c.status)}>{c.status}</Badge>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2 text-right text-xs tabular-nums">{ms(c.final.latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Drawer open={open !== null} onOpenChange={(o) => !o && setOpen(null)} title={open ? `${open.case_id} · ${open.status}` : ''} description={open?.category} wide>
        {open && <CaseDetail c={open} />}
      </Drawer>
    </div>
  )
}

function CaseDetail({ c }: { c: EvalCaseResult }) {
  const failed = c.checks.filter((x) => !x.passed)
  return (
    <div className="flex flex-col gap-5">
      {c.expected_failure && (
        <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
          Expected failure (documented limitation): {c.expected_failure}
        </p>
      )}
      <KeyValue
        rows={[
          ['Expected', c.expected_behaviour],
          ['Got', `${c.final.behaviour ?? c.final.outcome ?? 'N/A'} (${c.final.status ?? 'N/A'})`],
          ['Setup', c.setup],
          ['Source', c.source],
          ['Queue', c.final.queue ?? 'none'],
          ['Reason codes', (c.final.reason_codes ?? []).join(', ') || 'none'],
          ['Model', c.final.model_mode ?? 'N/A'],
        ]}
      />
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
          Checks ({c.checks.length - failed.length}/{c.checks.length} passed)
        </h3>
        <ul className="flex flex-col gap-1 text-sm">
          {[...failed, ...c.checks.filter((x) => x.passed)].map((x, i) => (
            <li key={i} className="flex items-start gap-2">
              {x.passed ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-label="passed" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" aria-label="failed" />}
              <span>
                {x.name} <Badge tone={x.kind === 'safety' ? 'violet' : 'neutral'}>{x.kind}</Badge>
                {x.detail && <span className="block text-xs text-slate-500">{x.detail}</span>}
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Conversation</h3>
        <ol className="flex flex-col gap-3">
          {c.turns.map((t, i) => (
            <li key={i} className="rounded-md border border-slate-200 p-3 text-sm">
              <div className="mb-1 text-xs text-slate-500">
                Turn {i + 1} · {t.customer_id} · {t.outcome} · {ms(t.wall_ms)}
              </div>
              <p className="font-medium text-slate-800">{t.message}</p>
              {t.view ? (
                <>
                  <p className="mt-2 whitespace-pre-wrap text-slate-700">{t.view.answer}</p>
                  {t.view.citations.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {t.view.citations.map((cit) => (
                        <Badge key={cit.evidence_id} tone={cit.source_type === 'policy' ? 'teal' : 'neutral'} title={cit.source_type}>
                          {cit.evidence_id}
                        </Badge>
                      ))}
                    </div>
                  )}
                  {Array.isArray((t.trace as { tool_calls?: unknown[] } | null)?.tool_calls) && (
                    <p className="mt-2 text-xs text-slate-500">
                      Tool calls:{' '}
                      {((t.trace as { tool_calls: Array<{ tool: string; outcome: string }> }).tool_calls)
                        .map((tc) => `${tc.tool} (${tc.outcome})`)
                        .join(', ') || 'none'}
                    </p>
                  )}
                </>
              ) : (
                <p className="mt-2 text-red-600">{t.error ?? 'No response.'}</p>
              )}
            </li>
          ))}
        </ol>
      </section>
    </div>
  )
}
