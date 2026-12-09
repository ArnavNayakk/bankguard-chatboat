// Service requests. /requests: the signed-in customer's own (server-scoped). /admin/requests: every customer's.

import { useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { CalendarClock, CheckCircle2, ClipboardList, Info, UserRound } from 'lucide-react'
import { apiRequest } from '../lib/api'
import { useSession } from '../lib/session'
import { dateTime } from '../lib/format'
import { useDebounced } from '../lib/hooks'
import type { Paged, ServiceRequest } from '../types/api'
import { Badge, Card, DataTable, EmptyState, ErrorState, KeyValue, Mono, PageHeader, Pager, SearchField, Skeleton, inputClass } from '../components/ui'
import { Drawer } from '../components/Drawer'

// Queues named in POL-SVC-006 (the routing policy).
const QUEUES = ['', 'CARDS_URGENT', 'DISPUTES', 'SELFSERVE', 'CREDIT_OPS', 'PAYMENTS', 'COMPLAINTS', 'GENERAL']
const PAGE = 20

export function ServiceRequestsPage({ scope }: { scope: 'customer' | 'admin' }) {
  const { customer } = useSession()
  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-8 sm:py-8">
      <PageHeader
        title={scope === 'admin' ? 'All service requests' : 'Your service requests'}
        description={
          scope === 'admin'
            ? 'Every request the assistant raised, across all synthetic customers, with the queue and service level from the routing policy.'
            : 'Requests the assistant raised for you. A person on the named team picks each one up within the stated service level.'
        }
      />
      <div className="mb-4 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-2.5 text-xs text-amber-900">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
        Simulated requests in a demo system: raising one records it for a team, it does not itself block a card, change a limit,
        reverse a fee or resolve anything.
      </div>
      <RequestTable key={`${scope}-${customer?.customerId ?? ''}`} scope={scope} customerId={customer?.customerId} />
    </div>
  )
}

function RequestTable({ scope, customerId }: { scope: 'customer' | 'admin'; customerId?: string }) {
  const [queue, setQueue] = useState('')
  const [search, setSearch] = useState('')
  const [customerFilter, setCustomerFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<ServiceRequest | null>(null)
  const debouncedSearch = useDebounced(search, 300)
  const debouncedCustomer = useDebounced(customerFilter, 300)

  const path = scope === 'admin' ? '/api/v1/admin/service-requests' : '/api/v1/service-requests'
  const query = {
    queue: queue || undefined,
    search: debouncedSearch.trim() || undefined,
    customer_id: scope === 'admin' ? debouncedCustomer.trim() || undefined : undefined,
    limit: PAGE,
    offset,
  }
  const list = useQuery({
    queryKey: scope === 'admin' ? ['admin', 'requests', query] : ['customer', customerId, 'requests', query],
    queryFn: ({ signal }) => apiRequest<Paged<ServiceRequest>>(path, { role: scope, signal, query }),
    placeholderData: keepPreviousData,
  })

  return (
    <Card bodyClassName="p-0">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3">
        <SearchField
          className="min-w-56 flex-1"
          value={search}
          onChange={(v) => {
            setSearch(v)
            setOffset(0)
          }}
          label="Search summary or request id"
          placeholder="Search summary or SR- id"
        />
        <label className="sr-only" htmlFor="queue-filter">
          Queue
        </label>
        <select
          id="queue-filter"
          className={inputClass}
          value={queue}
          onChange={(e) => {
            setQueue(e.target.value)
            setOffset(0)
          }}
        >
          {QUEUES.map((q) => (
            <option key={q} value={q}>
              {q || 'All queues'}
            </option>
          ))}
        </select>
        {scope === 'admin' && (
          <>
            <label className="sr-only" htmlFor="customer-filter">
              Customer id
            </label>
            <input
              id="customer-filter"
              className={inputClass}
              value={customerFilter}
              maxLength={32}
              onChange={(e) => {
                setCustomerFilter(e.target.value)
                setOffset(0)
              }}
              placeholder="Customer id, e.g. CUST-2001"
            />
          </>
        )}
        {list.data && <span className="ml-auto text-xs text-slate-500">{list.data.total} total</span>}
      </div>
      {list.isPending ? (
        <div className="p-5">
          <Skeleton rows={6} />
        </div>
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : list.data.items.length === 0 ? (
        <EmptyState
          icon={<ClipboardList className="h-5 w-5" aria-hidden />}
          title="No service requests found"
          hint={queue || search || customerFilter ? 'Try clearing the filters.' : 'Ask the assistant to dispute a charge, report fraud or request a review to create one.'}
        />
      ) : (
        <>
          <DataTable label="Service requests">
            <thead>
              <tr>
                <th>Request</th>
                {scope === 'admin' && <th>Customer</th>}
                <th>Queue</th>
                <th>Summary</th>
                <th>Service level</th>
                <th>Status</th>
                <th>Raised</th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.map((r) => (
                <tr key={r.request_id} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(r)}>
                  <td>
                    <button type="button" className="font-mono text-xs font-medium text-brand-700 hover:underline" onClick={() => setOpen(r)}>
                      {r.request_id}
                    </button>
                  </td>
                  {scope === 'admin' && <td className="text-xs text-slate-600">{r.customer_id}</td>}
                  <td>
                    <Badge tone="blue">{r.queue}</Badge>
                  </td>
                  <td className="max-w-md text-slate-700">
                    <span className="line-clamp-2">{r.summary}</span>
                  </td>
                  <td className="whitespace-nowrap text-slate-600">{r.sla_policy_text}</td>
                  <td>
                    <Badge dot tone={r.status === 'open' ? 'blue' : 'neutral'}>{r.status}</Badge>
                  </td>
                  <td className="whitespace-nowrap text-xs text-slate-500">{dateTime(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
          <Pager total={list.data.total} limit={PAGE} offset={offset} onChange={setOffset} />
        </>
      )}
      <Drawer open={open !== null} onOpenChange={(o) => !o && setOpen(null)} title={open?.request_id ?? ''} description="Service request">
        {open && (
          <div className="flex flex-col gap-5">
            <ol className="flex flex-col gap-3 rounded-lg border border-slate-200 p-4 text-sm">
              <li className="flex items-center gap-3">
                <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden /> Raised by the assistant · {dateTime(open.created_at)}
              </li>
              <li className="flex items-center gap-3">
                <UserRound className="h-4 w-4 text-sky-600" aria-hidden /> Routed to <Badge tone="blue">{open.queue}</Badge>
              </li>
              <li className="flex items-center gap-3">
                <CalendarClock className="h-4 w-4 text-sky-600" aria-hidden /> Service level: {open.sla_policy_text} (POL-SVC-006)
              </li>
            </ol>
            <KeyValue
              rows={[
                ['Category', open.intent_category],
                ['Status', open.status],
                ['Recorded SLA', `${open.sla_hours} h (working-day conversion, see assumptions)`],
                ...(open.customer_id ? [['Customer', open.customer_id] as [string, string]] : []),
                ...(open.conversation_id ? [['Conversation', <Mono key="c">{open.conversation_id}</Mono>] as [string, React.ReactNode]] : []),
              ]}
            />
            <div>
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wider text-slate-500">Summary</h3>
              <p className="whitespace-pre-wrap text-sm text-slate-700">{open.summary}</p>
            </div>
            {open.simulated && (
              <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">Simulated request in a demo system. It is not sent to a real team.</p>
            )}
          </div>
        )}
      </Drawer>
    </Card>
  )
}
