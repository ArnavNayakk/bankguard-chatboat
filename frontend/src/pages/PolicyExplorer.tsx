// What the agent is allowed to know: every policy document with its trust status, line-numbered text,
// pinned parameters, dependency families and precedence rules. Quarantined text is shown as inert data.

import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, BookOpenCheck, GitBranch, ShieldX } from 'lucide-react'
import { apiRequest } from '../lib/api'
import { cn, dateOnly } from '../lib/format'
import type { Governance, PolicyDetail, PolicyList } from '../types/api'
import { Badge, Card, EmptyState, ErrorState, KeyValue, Mono, PageHeader, SearchField, Segmented, Spinner, statusTone } from '../components/ui'

type Tab = 'document' | 'parameters' | 'governance'

export function PolicyExplorerPage() {
  const [params, setParams] = useSearchParams()
  const selected = params.get('doc')
  const [query, setQuery] = useState('')
  const [trust, setTrust] = useState<'all' | 'authoritative' | 'held'>('all')
  const list = useQuery({
    queryKey: ['admin', 'policies'],
    queryFn: ({ signal }) => apiRequest<PolicyList>('/api/v1/admin/policies', { role: 'admin', signal }),
  })

  useEffect(() => {
    if (!selected && list.data?.documents.length) {
      setParams({ doc: list.data.documents[0].document_id }, { replace: true })
    }
  }, [selected, list.data, setParams])

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title="Policies"
        description="The corpus the assistant may cite. Only authoritative documents are retrievable; quarantined text is kept out of retrieval and shown here as data only."
        actions={
          list.data && (
            <div className="flex flex-wrap gap-2 text-xs text-slate-500">
              <span>
                registry <Mono>{list.data.registry_version}</Mono>
              </span>
              <span>
                corpus <Mono>{list.data.corpus_version.slice(0, 12)}</Mono>
              </span>
              <span>
                governance <Mono>{list.data.governance_version}</Mono>
              </span>
            </div>
          )
        }
      />
      {list.isPending ? (
        <Spinner label="Loading policies" />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <>
          {list.data.problems.length > 0 && (
            // The registry reports documents it holds out of retrieval (e.g. the quarantined POL-OPS-012). That is
            // the designed state, so it is a notice, not an alarm.
            <div role="note" className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
              <strong>Held out of retrieval:</strong> {list.data.problems.join('; ')}
            </div>
          )}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-[18rem_minmax(0,1fr)]">
            <nav aria-label="Policy documents" className="flex flex-col gap-3">
              <SearchField value={query} onChange={setQuery} label="Search policies" placeholder="Search ID, title or owner" />
              <Segmented
                label="Trust filter"
                value={trust}
                onChange={setTrust}
                items={[
                  { value: 'all', label: `All ${list.data.documents.length}` },
                  { value: 'authoritative', label: 'Authoritative' },
                  { value: 'held', label: 'Held out' },
                ]}
              />
              <ul className="scroll-thin flex max-h-80 flex-col gap-1.5 overflow-y-auto xl:max-h-none xl:overflow-visible">
                {list.data.documents
                  .filter((d) => trust === 'all' || (trust === 'authoritative' ? d.authoritative : !d.authoritative))
                  .filter((d) => {
                    const q = query.trim().toLowerCase()
                    return !q || `${d.document_id} ${d.title} ${d.owner}`.toLowerCase().includes(q)
                  })
                  .map((d) => (
                  <li key={d.document_id}>
                    <button
                      type="button"
                      onClick={() => setParams({ doc: d.document_id })}
                      aria-current={selected === d.document_id ? 'true' : undefined}
                      className={cn(
                        'w-full rounded-lg border bg-white px-3 py-2.5 text-left shadow-[var(--shadow-card)] transition-colors',
                        selected === d.document_id ? 'border-brand-500 ring-1 ring-brand-500' : 'border-slate-200 hover:border-brand-200',
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-700">{d.document_id}</span>
                        <Badge tone={statusTone(d.trust_status)}>{d.trust_status}</Badge>
                      </div>
                      <div className="mt-0.5 truncate text-sm text-slate-700">{d.title}</div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                        <span>
                          v{d.version} · {d.chunks} chunk{d.chunks === 1 ? '' : 's'} · {d.authoritative ? 'indexed' : 'not indexed'}
                        </span>
                        {d.has_precedence_rule && (
                          <Badge tone="amber" title="Conflicting interval resolved by a verified precedence rule (6-month rule prevails)">
                            precedence conflict
                          </Badge>
                        )}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
            <div className="min-w-0">{selected ? <PolicyDetailView key={selected} documentId={selected} /> : <EmptyState title="Choose a document" />}</div>
          </div>
        </>
      )}
    </div>
  )
}

function PolicyDetailView({ documentId }: { documentId: string }) {
  const [tab, setTab] = useState<Tab>('document')
  const [highlight, setHighlight] = useState<[number, number] | null>(null)
  const doc = useQuery({
    queryKey: ['admin', 'policy', documentId],
    queryFn: ({ signal }) => apiRequest<PolicyDetail>(`/api/v1/admin/policies/${encodeURIComponent(documentId)}`, { role: 'admin', signal }),
  })
  const governance = useQuery({
    queryKey: ['admin', 'governance'],
    queryFn: ({ signal }) => apiRequest<Governance>('/api/v1/admin/governance', { role: 'admin', signal }),
    enabled: tab === 'governance',
  })

  if (doc.isPending) return <Spinner label="Loading document" />
  if (doc.isError) return <ErrorState error={doc.error} onRetry={() => void doc.refetch()} />
  const d = doc.data
  const quarantined = !d.authoritative

  return (
    <Card
      icon={<BookOpenCheck className="h-4 w-4" />}
      title={`${d.document_id} · ${d.title}`}
      actions={<Badge tone={statusTone(d.trust_status)}>{d.trust_status}</Badge>}
      bodyClassName="p-0"
    >
      {quarantined && (
        <div role="note" className="flex gap-2 border-b border-red-100 bg-red-50 px-4 py-2.5 text-sm text-red-800">
          <ShieldX className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <div>
            <strong>Not authoritative.</strong> {d.evidence_note}. {d.trust_reason}
          </div>
        </div>
      )}
      <div className="grid grid-cols-1 gap-x-6 border-b border-slate-100 px-4 py-3 sm:grid-cols-2">
        <KeyValue rows={[['Version', d.version], ['Effective', dateOnly(d.effective_date)], ['Owner', d.owner]]} />
        <KeyValue rows={[['File', <Mono key="f">{d.filename}</Mono>], ['Chunks', String(d.chunks.length)], ['Lines', String(d.lines.length)]]} />
      </div>
      <div className="scroll-thin flex gap-1 overflow-x-auto border-b border-slate-100 px-3" role="tablist" aria-label="Document views">
        {(
          [
            ['document', 'Document'],
            ['parameters', `Pinned values (${d.parameters.length})`],
            ['governance', 'Dependencies & precedence'],
          ] as Array<[Tab, string]>
        ).map(([t, label]) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            onClick={() => setTab(t)}
            className={cn('-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm', tab === t ? 'border-brand-600 font-medium text-brand-600' : 'border-transparent text-slate-600 hover:text-slate-900')}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="p-4">
        {tab === 'document' && <LineView lines={d.lines} highlight={highlight} untrusted={quarantined} />}
        {tab === 'parameters' &&
          (d.parameters.length === 0 ? (
            <EmptyState title="No pinned values" hint="Numbers the rule engine uses are pinned to exact lines; this document has none." />
          ) : (
            <div className="scroll-thin overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="pb-2 font-medium">Key</th>
                    <th className="pb-2 font-medium">Value</th>
                    <th className="pb-2 font-medium">Source text</th>
                    <th className="pb-2 font-medium">Check</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {d.parameters.map((p) => (
                    <tr key={p.key}>
                      <td className="py-2 pr-3 font-mono text-xs text-slate-700">{p.key}</td>
                      <td className="py-2 pr-3 font-medium">{p.value}</td>
                      <td className="py-2 pr-3">
                        <button
                          type="button"
                          className="text-left text-slate-600 hover:text-brand-600"
                          onClick={() => {
                            setHighlight([p.lines[0], p.lines[p.lines.length - 1]])
                            setTab('document')
                          }}
                        >
                          &ldquo;{p.quote}&rdquo; <span className="text-xs text-slate-400">L{p.lines[0]}{p.lines[1] !== p.lines[0] ? `-${p.lines[1]}` : ''}</span>
                        </button>
                      </td>
                      <td className="py-2">
                        <Badge tone={p.status === 'ok' ? 'green' : 'red'} title={p.problem ?? undefined}>
                          {p.status === 'ok' ? 'quote matches' : p.status}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        {tab === 'governance' && (
          <div className="flex flex-col gap-5">
            <section>
              <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                <GitBranch className="h-3.5 w-3.5" aria-hidden /> This document&apos;s dependencies
              </h3>
              {d.dependencies.length === 0 ? (
                <p className="text-sm text-slate-500">None declared.</p>
              ) : (
                <ul className="flex flex-col gap-1 text-sm">
                  {d.dependencies.map((x, i) => (
                    <li key={i}>
                      <Badge tone="blue">{x.family}</Badge> <span className="text-slate-500">{x.kind}</span> · {x.basis}
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <PrecedenceList rules={d.precedence} />
            {governance.isPending ? (
              <Spinner label="Loading governance" />
            ) : governance.isError ? (
              <ErrorState error={governance.error} onRetry={() => void governance.refetch()} />
            ) : (
              <GovernanceView governance={governance.data} current={d.document_id} />
            )}
          </div>
        )}
      </div>
    </Card>
  )
}

function LineView({ lines, highlight, untrusted }: { lines: Array<{ n: number; text: string }>; highlight: [number, number] | null; untrusted: boolean }) {
  const first = highlight?.[0]
  useEffect(() => {
    if (first !== undefined) document.getElementById(`line-${first}`)?.scrollIntoView({ block: 'center' })
  }, [first])
  return (
    <div className={cn('overflow-x-auto rounded-md border font-mono text-[13px] leading-6', untrusted ? 'border-red-200 bg-red-50/30' : 'border-slate-200 bg-slate-50')}>
      <table className="w-full">
        <tbody>
          {lines.map((l) => {
            const hot = highlight !== null && l.n >= highlight[0] && l.n <= highlight[1]
            return (
              <tr key={l.n} id={`line-${l.n}`} className={hot ? 'bg-amber-100' : undefined}>
                <td className="w-10 select-none border-r border-slate-200 pr-2 text-right align-top text-slate-400">{l.n}</td>
                <td className="whitespace-pre-wrap break-words pl-3 pr-2 text-slate-800">{l.text || ' '}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function PrecedenceList({ rules }: { rules: Governance['precedence'] }) {
  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Precedence rules</h3>
      {rules.length === 0 ? (
        <p className="text-sm text-slate-500">No precedence rule involves this document.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {rules.map((r) => (
            <li key={r.id} className="rounded-md border border-slate-200 px-3 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Mono>{r.id}</Mono>
                <span className="font-medium text-slate-700">{r.topic}</span>
                <Badge tone={r.verified ? 'green' : 'red'} className="ml-auto">
                  {r.verified ? 'verified against text' : 'unverified'}
                </Badge>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-slate-600">
                <span>
                  <strong>{r.prevailing}</strong> ({r.prevailing_value})
                </span>
                <span className="text-xs text-slate-400">prevails over</span>
                <span className="line-through decoration-slate-400">
                  {r.superseded} ({r.superseded_value})
                </span>
              </div>
              {r.problem && <p className="mt-1 text-xs text-red-600">{r.problem}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function GovernanceView({ governance, current }: { governance: Governance; current: string }) {
  const families = useMemo(() => Object.entries(governance.families), [governance])
  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
        Dependency families (governance {governance.governance_version})
      </h3>
      <p className="mb-3 text-xs text-slate-500">
        When a question touches a family, every mandatory member is made available as evidence even if search ranked it low.
      </p>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {families.map(([name, members]) => (
          <div key={name} className="rounded-md border border-slate-200 p-3">
            <div className="mb-1.5 text-sm font-semibold text-slate-700">{name}</div>
            <ul className="flex flex-col gap-1 text-xs">
              {members.map((m) => (
                <li key={m.document_id} className={cn('flex items-start gap-1.5', m.document_id === current && 'font-semibold')}>
                  <ArrowRight className="mt-0.5 h-3 w-3 shrink-0 text-slate-400" aria-hidden />
                  <span>
                    <span className="font-mono">{m.document_id}</span> <span className="text-slate-400">{m.kind}</span>
                    {!m.available && <Badge tone="red" className="ml-1">missing</Badge>}
                    <span className="block text-slate-500">{m.basis}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {governance.unresolved_conflicts.length > 0 && (
        <div role="alert" className="mt-3 flex gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          {governance.unresolved_conflicts.length} unresolved conflict(s): the assistant will refer these questions to a person.
        </div>
      )}
      {governance.problems.length > 0 && <p className="mt-2 text-xs text-red-600">Problems: {governance.problems.join('; ')}</p>}
    </section>
  )
}
