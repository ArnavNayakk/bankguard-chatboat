// Read-only view of the running configuration and component readiness. The server never sends secrets:
// keys are reported only as configured / not configured.

import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, XCircle } from 'lucide-react'
import { apiRequest } from '../lib/api'
import type { SettingsView } from '../types/api'
import { Badge, Card, ErrorState, KeyValue, Mono, PageHeader, Spinner } from '../components/ui'

function render(value: unknown): React.ReactNode {
  if (value === null || value === undefined) return <span className="text-slate-400">not set</span>
  if (typeof value === 'boolean') return value ? 'yes' : 'no'
  if (typeof value === 'object') return <Mono className="whitespace-pre-wrap break-all">{JSON.stringify(value)}</Mono>
  return String(value)
}

function Group({ title, data }: { title: string; data: Record<string, unknown> }) {
  return (
    <Card title={title}>
      <KeyValue rows={Object.entries(data).map(([k, v]) => [k.replace(/_/g, ' '), render(v)])} />
    </Card>
  )
}

export function SettingsPage() {
  const view = useQuery({
    queryKey: ['admin', 'settings'],
    queryFn: ({ signal }) => apiRequest<SettingsView>('/api/v1/admin/settings', { role: 'admin', signal }),
  })
  if (view.isPending) return <Spinner label="Loading settings" />
  if (view.isError) {
    return (
      <div className="px-6 py-6">
        <ErrorState error={view.error} onRetry={() => void view.refetch()} />
      </div>
    )
  }
  const v = view.data
  const s = v.settings as Record<string, unknown>
  const llm = (s.llm ?? {}) as Record<string, unknown>
  const { primary, secondary, ...llmRest } = llm
  const top = Object.fromEntries(Object.entries(s).filter(([, x]) => typeof x !== 'object' || x === null))

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title="Settings"
        description="The configuration this server is running with. Change it through environment variables and restart; nothing here is editable from the browser."
      />
      <Card title="Readiness" className="mb-5">
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {Object.entries(v.readiness).map(([name, r]) => {
            const { ok, critical, ...rest } = r
            return (
              <li key={name} className="rounded-md border border-slate-200 p-3">
                <div className="flex items-center gap-2">
                  {ok ? <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-label="ready" /> : <XCircle className="h-4 w-4 text-red-600" aria-label="not ready" />}
                  <span className="text-sm font-medium capitalize text-slate-800">{name}</span>
                  {critical && <Badge className="ml-auto">critical</Badge>}
                </div>
                <dl className="mt-2 flex flex-col gap-0.5 text-xs text-slate-600">
                  {Object.entries(rest).map(([k, x]) => (
                    <div key={k} className="flex gap-1">
                      <dt className="text-slate-400">{k}:</dt>
                      <dd className="min-w-0 [overflow-wrap:anywhere]">{typeof x === 'object' ? JSON.stringify(x) : String(x)}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            )
          })}
        </ul>
      </Card>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card title="Versions">
          <KeyValue
            rows={[
              ['Business date', v.business_date],
              ['Rules', <Mono key="r">{v.rules_version}</Mono>],
              ['Governance', <Mono key="g">{v.governance_version}</Mono>],
              ['Corpus', <Mono key="c">{v.corpus_version}</Mono>],
              ['Pricing', <Mono key="p">{v.pricing_version}</Mono>],
              ...Object.entries(v.prompts).map(([k, x]) => [`Prompt: ${k}`, <Mono key={k}>{x}</Mono>] as [string, React.ReactNode]),
            ]}
          />
        </Card>
        <Group title="Environment" data={top} />
        {v.caches && (
          <Card title="Caches (this process)">
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="pb-1 font-medium">Cache</th>
                  <th className="pb-1 text-right font-medium">Entries</th>
                  <th className="pb-1 text-right font-medium">Hits</th>
                  <th className="pb-1 text-right font-medium">Misses</th>
                  <th className="pb-1 text-right font-medium">Hit rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {Object.entries(v.caches).map(([name, c]) => (
                  <tr key={name}>
                    <td className="py-1.5">{name.replace(/_/g, ' ')}</td>
                    <td className="py-1.5 text-right">{c.size}</td>
                    <td className="py-1.5 text-right">{c.hits}</td>
                    <td className="py-1.5 text-right">{c.misses}</td>
                    <td className="py-1.5 text-right">{(c.hit_rate * 100).toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">
              Policy retrieval only. Keys include tenant, corpus and trust version, embedding model and retrieval settings, so a
              policy change can never serve an old result. Account data and actions are never cached.
            </p>
          </Card>
        )}
        <Card title="Language model">
          <div className="flex flex-col gap-4">
            {[
              ['Primary', primary],
              ['Secondary', secondary],
            ].map(([label, p]) => {
              const provider = (p ?? {}) as Record<string, unknown>
              return (
                <div key={String(label)}>
                  <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{String(label)}</div>
                  <KeyValue
                    rows={[
                      ['Provider', render(provider.provider)],
                      ['Model', render(provider.model)],
                      ['API key', provider.api_key_configured ? <Badge key="k" tone="green">configured</Badge> : <Badge key="k">not configured</Badge>],
                    ]}
                  />
                </div>
              )
            })}
            <KeyValue rows={Object.entries(llmRest).map(([k, x]) => [k.replace(/_/g, ' '), render(x)])} />
          </div>
        </Card>
        {Object.entries(s)
          .filter(([k, x]) => typeof x === 'object' && x !== null && k !== 'llm')
          .map(([k, x]) => (
            <Group key={k} title={k.replace(/_/g, ' ')} data={x as Record<string, unknown>} />
          ))}
      </div>
    </div>
  )
}
