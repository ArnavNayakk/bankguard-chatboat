import { useMemo, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, KeyRound } from 'lucide-react'
import { apiRequest, errorMessage } from '../lib/api'
import { useSession } from '../lib/session'
import type { CustomerEntry } from '../types/api'
import { Avatar, Badge, Button, ErrorState, SearchField, Skeleton, inputClass } from './ui'
import { cn } from '../lib/format'

export function CustomerPicker({ onDone, compact = false }: { onDone?: () => void; compact?: boolean }) {
  const { customer, signInCustomer } = useSession()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const list = useQuery({
    queryKey: ['public', 'customers'],
    queryFn: ({ signal }) => apiRequest<{ customers: CustomerEntry[]; synthetic: boolean }>('/api/v1/customers', { signal }),
    staleTime: 5 * 60_000,
  })
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    return (list.data?.customers ?? []).filter(
      (c) => !q || c.name.toLowerCase().includes(q) || c.customer_id.toLowerCase().includes(q) || c.card_product.toLowerCase().includes(q),
    )
  }, [list.data, filter])

  async function choose(entry: CustomerEntry) {
    setBusy(entry.customer_id)
    setError(null)
    try {
      await signInCustomer(entry.customer_id, entry.name, entry.card_product)
      onDone?.()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  if (list.isPending) return <Skeleton rows={5} />
  if (list.isError) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />
  return (
    <div className="flex flex-col gap-3">
      <SearchField value={filter} onChange={setFilter} label="Search customers" placeholder="Search by name, ID or card" />
      <ul className={cn('scroll-thin flex flex-col gap-1.5 overflow-y-auto', compact ? 'max-h-72' : 'max-h-[26rem]')} aria-label="Demo customers">
        {shown.map((c) => {
          const active = customer?.customerId === c.customer_id
          return (
            <li key={c.customer_id}>
              <button
                type="button"
                onClick={() => void choose(c)}
                disabled={busy !== null}
                className={cn(
                  'flex w-full items-center gap-3 rounded-lg border px-3 py-2.5 text-left text-sm transition-colors disabled:opacity-60',
                  active ? 'border-brand-500 bg-brand-50/60' : 'border-slate-200 bg-white hover:border-brand-200 hover:bg-slate-50',
                )}
              >
                <Avatar name={c.name} size="sm" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium text-slate-800">{c.name}</span>
                  <span className="block text-xs text-slate-500">{c.customer_id}</span>
                </span>
                <Badge tone={c.card_product === 'Signature' ? 'violet' : 'neutral'}>{c.card_product}</Badge>
                {active && <Check className="h-4 w-4 text-brand-600" aria-label="current customer" />}
                {busy === c.customer_id && <span className="text-xs text-slate-500">Opening...</span>}
              </button>
            </li>
          )
        })}
        {shown.length === 0 && <li className="px-2 py-4 text-center text-xs text-slate-500">No customer matches.</li>}
      </ul>
      {error && (
        <p role="alert" className="text-sm text-rose-600">
          {error}
        </p>
      )}
    </div>
  )
}

export function AdminSignIn({ onDone }: { onDone?: () => void }) {
  const { signInAdmin } = useSession()
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!token.trim()) return
    setBusy(true)
    setError(null)
    try {
      await signInAdmin(token.trim())
      setToken('') // the admin token itself is never stored; only the short-lived session token is
      onDone?.()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
      <label htmlFor="admin-token" className="text-xs font-medium text-slate-600">
        Admin token
      </label>
      <div className="flex gap-2">
        <input
          id="admin-token"
          type="password"
          autoComplete="off"
          className={cn(inputClass, 'min-w-0 flex-1')}
          placeholder="BANKGUARD_ADMIN_TOKEN from .env"
          value={token}
          onChange={(e) => setToken(e.target.value)}
        />
        <Button type="submit" variant="primary" loading={busy} disabled={!token.trim()}>
          <KeyRound className="h-4 w-4" aria-hidden /> Sign in
        </Button>
      </div>
      <p className="text-xs leading-relaxed text-slate-500">
        Exchanged for a short-lived session; the token itself is not kept in the browser.
      </p>
      {error && (
        <p role="alert" className="text-sm text-rose-600">
          {error}
        </p>
      )}
    </form>
  )
}
