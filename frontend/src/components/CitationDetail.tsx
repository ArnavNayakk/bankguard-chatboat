import { BookOpen, Calculator, ClipboardCheck, UserRound } from 'lucide-react'
import type { Citation } from '../types/api'
import { dateOnly } from '../lib/format'
import { Badge, KeyValue, Mono } from './ui'

export function CitationDetail({ citation, n }: { citation: Citation; n?: number }) {
  const head = (icon: React.ReactNode, label: string) => (
    <div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
      {n !== undefined && <span className="rounded bg-slate-800 px-1.5 text-white">{n}</span>}
      {icon}
      {label}
    </div>
  )
  switch (citation.source_type) {
    case 'policy':
      return (
        <article className="rounded-md border border-slate-200 p-3">
          {head(<BookOpen className="h-3.5 w-3.5" aria-hidden />, 'Bank policy')}
          <h3 className="text-sm font-semibold text-slate-800">
            {citation.document_id} · {citation.title}
          </h3>
          <blockquote className="my-2 whitespace-pre-wrap border-l-2 border-brand-500 bg-brand-50/50 py-1.5 pl-3 text-sm text-slate-700">
            {citation.quote}
          </blockquote>
          <KeyValue
            rows={[
              ['Lines', citation.line_start === citation.line_end ? String(citation.line_start) : `${citation.line_start}-${citation.line_end}`],
              ['Version', citation.version],
              ['Effective', dateOnly(citation.effective_date)],
              ['Status', <Badge key="t" tone={citation.trust_status === 'authoritative' ? 'green' : 'amber'}>{citation.trust_status === 'authoritative' ? 'Approved, in force' : citation.trust_status}</Badge>],
              ...(citation.section ? [['Section', citation.section] as [string, string]] : []),
            ]}
          />
        </article>
      )
    case 'account_field':
      return (
        <article className="rounded-md border border-slate-200 p-3">
          {head(<UserRound className="h-3.5 w-3.5" aria-hidden />, 'Your account record')}
          <KeyValue
            rows={[
              [citation.label, <span key="v" className="font-medium">{citation.value}</span>],
              ['Read from', 'Your account record, at the time of your question'],
            ]}
          />
        </article>
      )
    case 'tool_result':
      return (
        <article className="rounded-md border border-slate-200 p-3">
          {head(<ClipboardCheck className="h-3.5 w-3.5" aria-hidden />, 'Service request system')}
          <KeyValue
            rows={[
              ['Request', <Mono key="r">{citation.request_id}</Mono>],
              ['Queue', citation.queue],
              ['Source', <Mono key="s">{citation.tool}</Mono>],
            ]}
          />
        </article>
      )
    case 'calculation':
      return (
        <article className="rounded-md border border-slate-200 p-3">
          {head(<Calculator className="h-3.5 w-3.5" aria-hidden />, 'Worked out for you')}
          <KeyValue
            rows={[
              ['Calculation', citation.expression],
              ['Result', <span key="r" className="font-medium">{citation.result}</span>],
            ]}
          />
          <p className="mt-2 text-xs text-slate-500">Calculated by the bank&apos;s system from the policy and account figures shown, not estimated by the AI.</p>
        </article>
      )
  }
}
