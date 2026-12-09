// Demo identity. Two independent slots, a synthetic customer and an admin, so a presenter can chat as a
// customer while watching traces as admin. Tokens are opaque and short-lived; they live in sessionStorage
// (this tab only, cleared when it closes), never localStorage. Switching or signing out a customer clears every
// cached customer-scoped query so one customer's data can never render under another.

import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiRequest, configureApi } from './api'
import type { Role, SessionCreated } from '../types/api'

const STORAGE_KEY = 'bankguard.session.v1'

export interface CustomerSlot {
  token: string
  customerId: string
  name: string
  cardProduct: string
  expiresAt: string
}

export interface AdminSlot {
  token: string
  expiresAt: string
}

interface Stored {
  customer: CustomerSlot | null
  admin: AdminSlot | null
}

interface SessionApi extends Stored {
  signInCustomer: (customerId: string, name: string, cardProduct: string) => Promise<void>
  signInAdmin: (adminToken: string) => Promise<void>
  signOut: (role: Role) => Promise<void>
}

const SessionContext = createContext<SessionApi | null>(null)

function expired(iso: string): boolean {
  return Number.isNaN(Date.parse(iso)) || Date.parse(iso) <= Date.now()
}

export function loadStored(): Stored {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return { customer: null, admin: null }
    const parsed = JSON.parse(raw) as Stored
    return {
      customer: parsed.customer && !expired(parsed.customer.expiresAt) ? parsed.customer : null,
      admin: parsed.admin && !expired(parsed.admin.expiresAt) ? parsed.admin : null,
    }
  } catch {
    return { customer: null, admin: null }
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [state, setState] = useState<Stored>(loadStored)

  useEffect(() => {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state))
  }, [state])

  const clearRole = useCallback(
    (role: Role) => {
      setState((s) => ({ ...s, [role]: null }))
      queryClient.removeQueries({ queryKey: [role] })
    },
    [queryClient],
  )

  // Layout effect, not a passive one: it runs before any child's passive effects, which is where queries
  // start fetching. With useEffect the first queries after a reload would run before the token was wired.
  useLayoutEffect(() => {
    configureApi(
      (role) => (role === 'customer' ? state.customer?.token : state.admin?.token) ?? null,
      (role) => clearRole(role),
    )
  }, [state, clearRole])

  const signInCustomer = useCallback(
    async (customerId: string, name: string, cardProduct: string) => {
      const created = await apiRequest<SessionCreated>('/api/v1/session', { body: { customer_id: customerId } })
      queryClient.removeQueries({ queryKey: ['customer'] }) // never show the previous customer's data
      setState((s) => ({
        ...s,
        customer: { token: created.token, customerId, name, cardProduct, expiresAt: created.expires_at },
      }))
    },
    [queryClient],
  )

  const signInAdmin = useCallback(async (adminToken: string) => {
    const created = await apiRequest<SessionCreated>('/api/v1/admin/session', { body: { admin_token: adminToken } })
    setState((s) => ({ ...s, admin: { token: created.token, expiresAt: created.expires_at } }))
  }, [])

  const signOut = useCallback(
    async (role: Role) => {
      try {
        await apiRequest('/api/v1/session', { role, method: 'DELETE' })
      } catch {
        // already expired or revoked: clearing locally is enough
      }
      clearRole(role)
    },
    [clearRole],
  )

  const value = useMemo(
    () => ({ ...state, signInCustomer, signInAdmin, signOut }),
    [state, signInCustomer, signInAdmin, signOut],
  )
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

export function useSession(): SessionApi {
  const ctx = useContext(SessionContext)
  if (!ctx) throw new Error('useSession must be used inside SessionProvider')
  return ctx
}
