// Typed API client. Every request names the role whose session it uses; the server enforces authorization
// (hidden UI routes are a convenience, not a control). Errors become ApiError with the server's code and
// request id, never a raw stack or body dump.

import type { ApiErrorBody, Role } from '../types/api'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId?: string

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

type TokenSource = (role: Role) => string | null
type UnauthorizedHandler = (role: Role) => void

let tokenFor: TokenSource = () => null
let onUnauthorized: UnauthorizedHandler = () => undefined

/** Wired once by the SessionProvider so the client never reads storage itself. */
export function configureApi(source: TokenSource, unauthorized: UnauthorizedHandler): void {
  tokenFor = source
  onUnauthorized = unauthorized
}

export interface RequestOptions {
  role?: Role
  method?: 'GET' | 'POST' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
  query?: Record<string, string | number | boolean | undefined | null>
}

export function buildUrl(path: string, query?: RequestOptions['query']): string {
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  const token = opts.role ? tokenFor(opts.role) : null
  if (opts.role && !token) throw new ApiError(401, 'AUTHENTICATION_REQUIRED', 'Please sign in first.')
  if (token) headers.Authorization = `Bearer ${token}`

  let res: Response
  try {
    res = await fetch(buildUrl(path, opts.query), {
      method: opts.method ?? (opts.body === undefined ? 'GET' : 'POST'),
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: opts.signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'NETWORK_ERROR', 'The service could not be reached. Check that the backend is running.')
  }

  if (res.status === 204) return undefined as T
  let payload: unknown = null
  try {
    payload = await res.json()
  } catch {
    payload = null
  }
  if (!res.ok) {
    const body = payload as Partial<ApiErrorBody> | null
    const code = body?.error?.code ?? `HTTP_${res.status}`
    const message = body?.error?.message ?? `Request failed (${res.status}).`
    if (res.status === 401 && opts.role) onUnauthorized(opts.role)
    throw new ApiError(res.status, code, message, body?.error?.request_id)
  }
  return payload as T
}

/** Parses a text/event-stream body into (event, data) pairs; comment lines (pings) are ignored. */
export function parseSse(chunk: string): { events: Array<{ event: string; data: string }>; rest: string } {
  const normalised = chunk.replace(/\r\n/g, '\n')
  const blocks = normalised.split('\n\n')
  const rest = blocks.pop() ?? ''
  const events: Array<{ event: string; data: string }> = []
  for (const block of blocks) {
    let event = 'message'
    const data: string[] = []
    for (const line of block.split('\n')) {
      if (line.startsWith(':')) continue
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
    }
    if (data.length) events.push({ event, data: data.join('\n') })
  }
  return { events, rest }
}

/**
 * POST a customer turn to the SSE endpoint. `onStage` receives fixed stage labels while the server works;
 * the promise resolves with the validated result (same shape as POST /agent/query). EventSource cannot send a
 * body or an Authorization header, so this reads the stream with fetch.
 */
export async function streamAgentQuery<T>(body: unknown, onStage: (stage: string) => void, signal?: AbortSignal): Promise<T> {
  const token = tokenFor('customer')
  if (!token) throw new ApiError(401, 'AUTHENTICATION_REQUIRED', 'Please sign in first.')
  let res: Response
  try {
    res = await fetch('/api/v1/agent/query/stream', {
      method: 'POST',
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
      signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'NETWORK_ERROR', 'The service could not be reached. Check that the backend is running.')
  }
  if (!res.ok || !res.body) {
    const payload = (await res.json().catch(() => null)) as Partial<ApiErrorBody> | null
    if (res.status === 401) onUnauthorized('customer')
    throw new ApiError(res.status, payload?.error?.code ?? `HTTP_${res.status}`, payload?.error?.message ?? `Request failed (${res.status}).`, payload?.error?.request_id)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const { events, rest } = parseSse(buffer)
      buffer = rest
      for (const e of events) {
        const data = JSON.parse(e.data) as Record<string, unknown>
        if (e.event === 'stage') onStage(String(data.stage))
        else if (e.event === 'result') return data as T
        else if (e.event === 'error') {
          const err = data.error as { code?: string; message?: string } | undefined
          throw new ApiError(500, err?.code ?? 'INTERNAL_ERROR', err?.message ?? 'Something went wrong.')
        }
      }
    }
  } catch (err) {
    if (err instanceof ApiError || (err instanceof DOMException && err.name === 'AbortError')) throw err
    throw new ApiError(0, 'NETWORK_ERROR', 'The connection was interrupted before the answer arrived.')
  }
  throw new ApiError(0, 'NETWORK_ERROR', 'The connection closed before the answer arrived.')
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    return err.requestId ? `${err.message} (reference ${err.requestId.slice(0, 12)})` : err.message
  }
  if (err instanceof Error) return err.message
  return 'Something went wrong.'
}

export function newClientRequestId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID().replace(/-/g, '')
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`
}
