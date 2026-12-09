import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs))
}

/** Indian digit grouping (1,62,000), matching how the policies and the agent write amounts. */
export function inr(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A'
  return new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(value)
}

export function dateOnly(iso: string | null | undefined): string {
  if (!iso) return 'N/A'
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return 'N/A'
  // Server timestamps without a zone are UTC.
  const normalised = /[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`
  const d = new Date(normalised)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'N/A'
  if (value >= 1000) return `${(value / 1000).toFixed(1)} s`
  return `${Math.round(value)} ms`
}

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return 'N/A'
  return `${(value * 100).toFixed(digits)}%`
}

export function money(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'N/A'
  return `$${value.toFixed(4)}`
}

export const BEHAVIOUR_LABEL: Record<string, string> = {
  answer: 'Answer',
  decline_with_reason: 'Declined with reason',
  raise_request: 'Request raised',
  refuse: 'Refused',
}

export const STATUS_LABEL: Record<string, string> = {
  completed: 'Completed',
  degraded: 'Degraded',
  temporary_failure: 'Temporary failure',
  error: 'Error',
}
