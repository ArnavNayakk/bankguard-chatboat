import { describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { SessionProvider } from '../lib/session'
import { App } from '../App'
import { disputeTicket, lateFeeAnswer } from '../test/fixtures'

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

/** Re-frames a JSON agent result as the SSE stream the server sends (CRLF framing and a ping, like sse-starlette). */
async function asSse(r: Response): Promise<Response> {
  if (!r.ok || r.headers.get('Content-Type')?.startsWith('text/event-stream')) return r
  const json = await r.text()
  const text = `: ping\r\n\r\nevent: stage\r\ndata: {"stage":"Checking your account"}\r\n\r\nevent: result\r\ndata: ${json}\r\n\r\n`
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

function signedIn(admin = false) {
  const expiresAt = new Date(Date.now() + 3_600_000).toISOString()
  sessionStorage.setItem(
    'bankguard.session.v1',
    JSON.stringify({
      customer: { token: 'cust-token', customerId: 'CUST-2001', name: 'Ishaan Chatterjee', cardProduct: 'Signature', expiresAt },
      admin: admin ? { token: 'admin-token', expiresAt } : null,
    }),
  )
}

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <SessionProvider>
          <App />
        </SessionProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** Backend double: answers the side panels and lets each test decide what /agent/query does. */
function backend(onQuery: (body: { message: string; client_request_id: string; conversation_id?: string }) => Promise<Response>) {
  const calls: Array<{ url: string; method: string; auth?: string; body?: unknown }> = []
  const fetchMock = vi.fn((url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    const body = init.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ url, method, auth: (init.headers as Record<string, string>)?.Authorization, body })
    if (url.startsWith('/api/v1/conversations')) return json(200, { conversations: [] })
    if (url.startsWith('/api/v1/me/account'))
      return json(200, {
        account: { customer_id: 'CUST-2001', name: 'Ishaan Chatterjee', card_product: 'Signature', current_limit: 250000, statement_balance: 61000 },
        source: 'get_account_state',
        attempts: 1,
        synthetic: true,
      })
    if (url.startsWith('/api/v1/service-requests')) return json(200, { total: 0, limit: 5, offset: 0, items: [] })
    if (url === '/api/v1/agent/query/stream' && method === 'POST') return onQuery(body).then(asSse)
    return json(404, { error: { code: 'NOT_FOUND', message: 'not found' } })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

describe('Assistant', () => {
  it('asks for a customer when nobody is signed in', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(200, { customers: [{ customer_id: 'CUST-2001', name: 'Ishaan Chatterjee', card_product: 'Signature' }], synthetic: true })))
    renderApp('/assistant')
    expect(await screen.findByText('Choose a demo customer to continue')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /Ishaan Chatterjee/ })).toBeInTheDocument()
  })

  it('after a reload, the first queries already carry the stored session token', async () => {
    signedIn()
    const calls = backend(() => json(200, {}))
    renderApp('/assistant')
    expect(await screen.findByText(/Read live through the account tool/)).toBeInTheDocument()
    expect(screen.queryByText('Please sign in first.')).not.toBeInTheDocument()
    expect(calls.find((c) => c.url.startsWith('/api/v1/me/account'))?.auth).toBe('Bearer cust-token')
  })

  it('shows the answer with plain-language source badges and opens the exact policy lines', async () => {
    signedIn()
    const calls = backend(() => json(200, { response: lateFeeAnswer, replayed: false }))
    renderApp('/assistant')
    const user = userEvent.setup()

    await user.type(await screen.findByLabelText('Your message'), 'What late fee would apply to me?{Enter}')
    expect(await screen.findByText(/The late payment fee is 500/)).toBeInTheDocument()
    // every request carried the customer's own token, and the account panel loaded through the API
    expect(calls.filter((c) => c.url.startsWith('/api/v1/')).every((c) => c.auth === 'Bearer cust-token')).toBe(true)
    expect((await screen.findAllByText('61,000')).length).toBeGreaterThan(0) // account panel value

    // each statement carries one plain-language badge naming the kinds of evidence behind it
    expect(screen.getByRole('button', { name: 'Show sources: bank policy, your account, a calculation' })).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Show sources: bank policy' })[0])
    const drawer = await screen.findByRole('dialog')
    expect(within(drawer).getByText('| Late payment, balance up to 10,000 | 500 |')).toBeInTheDocument()
    expect(within(drawer).getAllByText(/POL-FEE-007 · Fees and Charges Schedule/)).toHaveLength(2) // both policy lines of that statement
    expect(within(drawer).getByText(/The late payment fee is 500 for a balance up to 10,000/)).toBeInTheDocument() // the statement itself
    expect(within(drawer).getAllByText('Approved, in force')).toHaveLength(2)
  })

  it('shows a raised ticket with its queue and service level, and the notices separately', async () => {
    signedIn()
    backend(() => json(200, { response: disputeTicket, replayed: false }))
    renderApp('/assistant')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Your message'), 'I do not recognise a charge{Enter}')
    expect(await screen.findByRole('region', { name: 'Service request SR-R42F7Q8Y2K' })).toBeInTheDocument()
    expect(screen.getByText('2 working days')).toBeInTheDocument()
    expect(screen.getByText('transaction date and amount')).toBeInTheDocument()
    expect(screen.getByText(/This is a simulated service request/)).toBeInTheDocument()
  })

  it('retries a failed send with the SAME client_request_id (no duplicate answer or ticket)', async () => {
    signedIn()
    let attempt = 0
    const calls = backend(() => {
      attempt += 1
      if (attempt === 1) return Promise.reject(new TypeError('network down'))
      return json(200, { response: disputeTicket, replayed: true })
    })
    renderApp('/assistant')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Your message'), 'Dispute a charge please{Enter}')

    expect(await screen.findByRole('alert')).toHaveTextContent('The service could not be reached')
    await user.click(screen.getByRole('button', { name: /Retry/ }))
    expect(await screen.findByRole('region', { name: 'Service request SR-R42F7Q8Y2K' })).toBeInTheDocument()
    expect(screen.getByText('Replayed')).toBeInTheDocument()

    const posts = calls.filter((c) => c.url === '/api/v1/agent/query/stream')
    expect(posts).toHaveLength(2)
    const [first, second] = posts.map((p) => p.body as { client_request_id: string; message: string })
    expect(first.client_request_id).toBeTruthy()
    expect(second.client_request_id).toBe(first.client_request_id)
    expect(second.message).toBe(first.message)
  })

  it('shows the live stage while the turn runs, and the answer only once it is complete', async () => {
    signedIn()
    let finish: (() => void) | null = null
    const encoder = new TextEncoder()
    backend(() => {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode('event: stage\ndata: {"stage":"Searching the bank\'s policies"}\n\n'))
          finish = () => {
            controller.enqueue(encoder.encode(`event: result\ndata: ${JSON.stringify({ response: lateFeeAnswer, replayed: false })}\n\n`))
            controller.close()
          }
        },
      })
      return Promise.resolve(new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
    })
    renderApp('/assistant')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Your message'), 'Late fee?{Enter}')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent("Searching the bank's policies..."))
    expect(screen.queryByText(/The late payment fee is 500/)).not.toBeInTheDocument()
    await waitFor(() => expect(finish).not.toBeNull())
    finish!()
    expect(await screen.findByText(/The late payment fee is 500/)).toBeInTheDocument()
  })

  it('offers follow-up chips after an answer, hides them while typing, and sends the chip text', async () => {
    signedIn()
    const calls = backend(() => json(200, { response: lateFeeAnswer, replayed: false }))
    renderApp('/assistant')
    const user = userEvent.setup()
    const box = await screen.findByLabelText('Your message')
    await user.type(box, 'Late fee?{Enter}')
    const group = await screen.findByRole('group', { name: 'Suggested questions' })
    expect(within(group).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'What is my minimum amount due?',
      "What interest applies if I don't pay in full?",
    ])
    await user.type(box, 'x')
    expect(screen.queryByRole('group', { name: 'Suggested questions' })).not.toBeInTheDocument()
    await user.clear(box)
    await user.click(within(await screen.findByRole('group', { name: 'Suggested questions' })).getByRole('button', { name: 'What is my minimum amount due?' }))
    await waitFor(() => expect(calls.filter((c) => c.url === '/api/v1/agent/query/stream')).toHaveLength(2))
    const second = calls.filter((c) => c.url === '/api/v1/agent/query/stream')[1].body as { message: string; conversation_id?: string }
    expect(second.message).toBe('What is my minimum amount due?')
    expect(second.conversation_id).toBe('conv-1') // stays in the same conversation
  })

  it('marks a chip that raises a request', async () => {
    signedIn()
    backend(() => json(200, { response: disputeTicket, replayed: false }))
    renderApp('/assistant')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Your message'), 'A charge I did not make{Enter}')
    const chip = await screen.findByRole('button', { name: 'Yes, please block my card too' })
    expect(chip).toHaveAttribute('title', "This raises a request with the bank's team")
  })

  it('only offers the trace link when an admin session is open', async () => {
    signedIn(true)
    backend(() => json(200, { response: lateFeeAnswer, replayed: false }))
    renderApp('/assistant')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Your message'), 'Late fee?{Enter}')
    const link = await screen.findByRole('link', { name: 'View trace (admin)' })
    expect(link).toHaveAttribute('href', '/admin/observability?trace=trace-1')
  })

  it('keeps admin pages behind an admin sign-in', async () => {
    signedIn(false)
    backend(() => json(200, {}))
    renderApp('/admin/observability')
    expect(await screen.findByText('Admin sign-in required')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Admin token')).toHaveAttribute('type', 'password'))
  })
})
