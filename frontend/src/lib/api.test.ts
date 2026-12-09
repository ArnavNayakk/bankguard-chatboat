import { describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest, buildUrl, configureApi, errorMessage, parseSse } from './api'
import { inr, ms, pct } from './format'
import { loadStored } from './session'

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('apiRequest', () => {
  it('sends the role token as a bearer header and parses JSON', async () => {
    configureApi((role) => (role === 'customer' ? 'cust-token' : null), () => undefined)
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { ok: true }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(apiRequest('/api/v1/me', { role: 'customer' })).resolves.toEqual({ ok: true })
    const [, init] = fetchMock.mock.calls[0]
    expect((init as RequestInit).headers).toMatchObject({ Authorization: 'Bearer cust-token' })
  })

  it('refuses to call a role-scoped endpoint without a session', async () => {
    configureApi(() => null, () => undefined)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(apiRequest('/api/v1/admin/traces', { role: 'admin' })).rejects.toMatchObject({ status: 401, code: 'AUTHENTICATION_REQUIRED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("maps the server's error envelope and signs the role out on 401", async () => {
    const unauthorized = vi.fn()
    configureApi(() => 'expired', unauthorized)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(401, { error: { code: 'SESSION_EXPIRED', message: 'Your session has expired.', request_id: 'abc123def456ghi' } })))
    const err = await apiRequest('/api/v1/me', { role: 'customer' }).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 401, code: 'SESSION_EXPIRED' })
    expect(errorMessage(err)).toBe('Your session has expired. (reference abc123def456)')
    expect(unauthorized).toHaveBeenCalledWith('customer')
  })

  it('reports an unreachable server without leaking the underlying error', async () => {
    configureApi(() => 't', () => undefined)
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch: ECONNREFUSED 127.0.0.1:8000')))
    const err = (await apiRequest('/api/v1/me', { role: 'customer' }).catch((e: unknown) => e)) as ApiError
    expect(err.code).toBe('NETWORK_ERROR')
    expect(err.message).not.toContain('ECONNREFUSED')
  })

  it('builds query strings without empty values', () => {
    expect(buildUrl('/x', { a: 'b', empty: '', none: undefined, n: 0, flag: false })).toBe('/x?a=b&n=0&flag=false')
  })
})

describe('parseSse', () => {
  it('reads CRLF-framed events, skips pings and keeps an incomplete tail for the next chunk', () => {
    const { events, rest } = parseSse(': ping\r\n\r\nevent: stage\r\ndata: {"stage":"A"}\r\n\r\nevent: result\r\ndata: {"x"')
    expect(events).toEqual([{ event: 'stage', data: '{"stage":"A"}' }])
    expect(rest).toBe('event: result\ndata: {"x"')
  })
})

describe('session storage', () => {
  it('drops expired sessions when loading', () => {
    const past = new Date(Date.now() - 60_000).toISOString()
    const future = new Date(Date.now() + 60_000).toISOString()
    sessionStorage.setItem(
      'bankguard.session.v1',
      JSON.stringify({ customer: { token: 't', customerId: 'CUST-1', name: 'A', cardProduct: 'Classic', expiresAt: past }, admin: { token: 'a', expiresAt: future } }),
    )
    const s = loadStored()
    expect(s.customer).toBeNull()
    expect(s.admin).toMatchObject({ token: 'a' })
  })

  it('survives corrupted storage', () => {
    sessionStorage.setItem('bankguard.session.v1', '{not json')
    expect(loadStored()).toEqual({ customer: null, admin: null })
  })
})

describe('format', () => {
  it('uses Indian digit grouping like the policies do', () => {
    expect(inr(162000)).toBe('1,62,000')
    expect(inr(null)).toBe('N/A')
  })
  it('formats durations and rates', () => {
    expect(ms(403.2)).toBe('403 ms')
    expect(ms(5875)).toBe('5.9 s')
    expect(pct(0.9868)).toBe('98.7%')
    expect(pct(null)).toBe('N/A')
  })
})
