// Customer channel assistant: conversation history | conversation | Customer 360.
// Each send carries a client_request_id. "Retry" after a failure, or after you stop waiting, re-sends the SAME
// id, so the server replays the stored result instead of answering (or raising a ticket) twice.

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Ban,
  BookOpen,
  Calculator,
  CalendarClock,
  Check,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  CreditCard,
  Gauge,
  Globe2,
  Headset,
  History,
  IdCard,
  Info,
  Lightbulb,
  Loader2,
  MessageSquarePlus,
  PanelRight,
  Percent,
  RotateCw,
  SendHorizontal,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  UserRound,
  XCircle,
} from 'lucide-react'
import { ApiError, apiRequest, errorMessage, newClientRequestId, streamAgentQuery } from '../lib/api'
import { renderAnswer } from '../lib/answer'
import { useSession } from '../lib/session'
import { cn, dateOnly, dateTime, inr } from '../lib/format'
import type {
  AccountPanel,
  AgentQueryResult,
  AgentResponse,
  Citation,
  ConversationDetail,
  ConversationSummary,
  Paged,
  ServiceRequest,
  Suggestion,
} from '../types/api'
import { Avatar, Badge, Button, EmptyState, ErrorState, IconButton, SectionTitle, Skeleton } from '../components/ui'
import { Drawer } from '../components/Drawer'
import { CitationDetail } from '../components/CitationDetail'

interface Turn {
  key: string
  message: string
  clientRequestId: string
  state: 'pending' | 'done' | 'failed' | 'stopped'
  response?: AgentResponse
  replayed?: boolean
  error?: string
  stages?: string[] // real progress labels from the server stream (no content)
}

// Guided actions: the six topics the product brief asks the assistant to demonstrate. Written for the UI;
// they are not evaluation cases and nothing is pre-answered.
const GUIDED: Array<{ icon: ReactNode; topic: string; prompt: string }> = [
  { icon: <Percent className="h-4 w-4" />, topic: 'Annual fee waiver', prompt: 'Does my spend this card year cover the annual fee waiver?' },
  { icon: <Gauge className="h-4 w-4" />, topic: 'Credit limit', prompt: 'Could I qualify for a higher credit limit right now?' },
  { icon: <CalendarClock className="h-4 w-4" />, topic: 'Minimum due', prompt: "What's my minimum amount due and when is it due?" },
  { icon: <Globe2 className="h-4 w-4" />, topic: 'Foreign currency', prompt: 'What markup applies when I pay in a foreign currency?' },
  { icon: <ShieldAlert className="h-4 w-4" />, topic: 'Fraud or dispute', prompt: "There's a charge on my statement I didn't make. What can you do?" },
  { icon: <IdCard className="h-4 w-4" />, topic: 'KYC', prompt: 'My KYC might be out of date. What do I need to do?' },
]

function turnsFromHistory(detail: ConversationDetail): Turn[] {
  const turns: Turn[] = []
  detail.messages.forEach((m, i) => {
    if (m.role !== 'user') return
    const next = detail.messages[i + 1]
    const response = next && next.role === 'assistant' ? next.response ?? undefined : undefined
    turns.push({
      key: `${detail.conversation_id}-${i}`,
      message: m.content,
      clientRequestId: m.client_request_id ?? `${i}`,
      state: response ? 'done' : 'failed',
      response,
      error: response ? undefined : 'No reply was stored for this message.',
    })
  })
  return turns
}

export function AssistantPage() {
  const { customer, admin } = useSession()
  const customerId = customer!.customerId
  const queryClient = useQueryClient()
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [historyState, setHistoryState] = useState<{ loading: boolean; error: unknown }>({ loading: false, error: null })
  const [draft, setDraft] = useState('')
  const [openSources, setOpenSources] = useState<{ claim: string | null; citations: Citation[] } | null>(null)
  const [panel, setPanel] = useState<'history' | 'customer' | null>(null)
  const epoch = useRef(0) // bumps when the visible conversation changes, so late replies don't land in the wrong one
  const inflight = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const busy = turns.some((t) => t.state === 'pending')

  const conversations = useQuery({
    queryKey: ['customer', customerId, 'conversations'],
    queryFn: ({ signal }) =>
      apiRequest<{ conversations: ConversationSummary[] }>('/api/v1/conversations', { role: 'customer', signal, query: { limit: 30 } }),
  })

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [turns])

  async function openConversation(id: string) {
    inflight.current?.abort()
    epoch.current += 1
    const mine = epoch.current
    setPanel(null)
    setConversationId(id)
    setTurns([])
    setHistoryState({ loading: true, error: null })
    try {
      const detail = await queryClient.fetchQuery({
        queryKey: ['customer', customerId, 'conversation', id],
        queryFn: ({ signal }) => apiRequest<ConversationDetail>(`/api/v1/conversations/${encodeURIComponent(id)}`, { role: 'customer', signal }),
        staleTime: 0,
      })
      if (epoch.current === mine) setTurns(turnsFromHistory(detail))
      if (epoch.current === mine) setHistoryState({ loading: false, error: null })
    } catch (err) {
      if (epoch.current === mine) setHistoryState({ loading: false, error: err })
    }
  }

  function newConversation() {
    inflight.current?.abort()
    epoch.current += 1
    setPanel(null)
    setConversationId(null)
    setTurns([])
    setHistoryState({ loading: false, error: null })
  }

  async function send(message: string, clientRequestId: string, existingKey?: string) {
    const mine = epoch.current
    const key = existingKey ?? clientRequestId
    const controller = new AbortController()
    inflight.current = controller
    setTurns((ts) =>
      existingKey
        ? ts.map((t) => (t.key === key ? { ...t, state: 'pending', error: undefined, stages: [] } : t))
        : [...ts, { key, message, clientRequestId, state: 'pending', stages: [] }],
    )
    try {
      // Stage progress streams in; the answer itself arrives once, after server-side validation.
      const result = await streamAgentQuery<AgentQueryResult>(
        { message, conversation_id: conversationId ?? undefined, client_request_id: clientRequestId },
        (stage) => {
          if (epoch.current === mine) {
            setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, stages: [...(t.stages ?? []), stage] } : t)))
          }
        },
        controller.signal,
      )
      if (epoch.current !== mine) return
      setConversationId(result.response.conversation_id)
      setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, state: 'done', response: result.response, replayed: result.replayed } : t)))
      void queryClient.invalidateQueries({ queryKey: ['customer', customerId, 'conversations'] })
      if (result.response.service_request) {
        void queryClient.invalidateQueries({ queryKey: ['customer', customerId, 'requests'] })
      }
    } catch (err) {
      if (epoch.current !== mine) return
      const stopped = err instanceof DOMException && err.name === 'AbortError'
      setTurns((ts) =>
        ts.map((t) => (t.key === key ? { ...t, state: stopped ? 'stopped' : 'failed', error: stopped ? undefined : errorMessage(err) } : t)),
      )
      if (err instanceof ApiError && err.status === 401) return // the session ended: the shell asks to sign in again
    } finally {
      if (inflight.current === controller) inflight.current = null
    }
  }

  function submit() {
    const text = draft.trim()
    if (!text || busy) return
    setDraft('')
    void send(text, newClientRequestId())
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      submit()
    }
  }

  const title = conversations.data?.conversations.find((c) => c.conversation_id === conversationId)?.title
  // Follow-up chips for the latest answer: shown until the customer starts typing or sends something else.
  const last = turns[turns.length - 1]
  const chips = !busy && draft.trim() === '' && last?.state === 'done' ? last.response?.suggestions ?? [] : []

  const history = (
    <HistoryList
      loading={conversations.isPending}
      error={conversations.isError ? conversations.error : null}
      onRetry={() => void conversations.refetch()}
      items={conversations.data?.conversations ?? []}
      current={conversationId}
      onOpen={(id) => void openConversation(id)}
      onNew={newConversation}
    />
  )

  return (
    <div className="grid h-full min-h-0 grid-cols-1 lg:grid-cols-[16rem_minmax(0,1fr)] xl:grid-cols-[16rem_minmax(0,1fr)_21rem]">
      <aside className="hidden min-h-0 flex-col border-r border-slate-200 bg-white lg:flex" aria-label="Conversation history">
        {history}
      </aside>

      <section className="flex min-h-0 flex-col bg-slate-50/60" aria-label="Chat">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-slate-200 bg-white px-4">
          <IconButton label="Conversation history" className="lg:hidden" onClick={() => setPanel('history')}>
            <History className="h-4 w-4" />
          </IconButton>
          <div className="min-w-0 flex-1 truncate text-sm font-medium text-slate-700">
            <span className="hidden sm:inline">{title ?? 'New conversation'}</span>
          </div>
          <Button size="sm" variant="ghost" onClick={newConversation} className="lg:hidden" aria-label="New conversation">
            <MessageSquarePlus className="h-4 w-4" aria-hidden /> <span className="hidden sm:inline">New</span>
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setPanel('customer')} className="xl:hidden" aria-label="Customer 360">
            <PanelRight className="h-4 w-4" aria-hidden /> <span className="hidden sm:inline">Customer 360</span>
          </Button>
        </div>

        <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
          <div className="mx-auto flex max-w-3xl flex-col gap-6">
            {historyState.loading && <Skeleton rows={6} />}
            {historyState.error !== null && (
              <ErrorState error={historyState.error} onRetry={() => conversationId && void openConversation(conversationId)} />
            )}
            {!historyState.loading && historyState.error === null && turns.length === 0 && (
              <Welcome name={customer!.name} busy={busy} onPick={(q) => void send(q, newClientRequestId())} />
            )}
            {turns.map((t) => (
              <div key={t.key} className="flex flex-col gap-3">
                <div className="flex justify-end">
                  <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-navy-900 px-4 py-2.5 text-sm leading-relaxed text-white shadow-sm">
                    {t.message}
                  </div>
                </div>
                {t.state === 'pending' && <Progress stages={t.stages ?? []} onStop={() => inflight.current?.abort()} />}
                {t.state === 'failed' && (
                  <Notice tone="red" icon={<AlertTriangle className="h-4 w-4" />} role="alert">
                    <p>{t.error}</p>
                    <p className="mt-1 text-xs opacity-80">
                      Retrying sends the same request id, so the assistant will not answer twice or raise a duplicate request.
                    </p>
                    <RetryButton onClick={() => void send(t.message, t.clientRequestId, t.key)} disabled={busy} />
                  </Notice>
                )}
                {t.state === 'stopped' && (
                  <Notice tone="slate" icon={<Square className="h-4 w-4" />}>
                    <p>You stopped waiting for this answer. It may still finish in the background.</p>
                    <p className="mt-1 text-xs opacity-80">Retry fetches that same result; it will not ask twice or raise a duplicate request.</p>
                    <RetryButton onClick={() => void send(t.message, t.clientRequestId, t.key)} disabled={busy} />
                  </Notice>
                )}
                {t.state === 'done' && t.response && (
                  <AssistantMessage
                    response={t.response}
                    replayed={t.replayed}
                    showTraceLink={admin !== null}
                    onCite={(claim, citations) => setOpenSources({ claim, citations })}
                    onAskAgain={() => void send(t.message, newClientRequestId())}
                    busy={busy}
                  />
                )}
              </div>
            ))}
            <div ref={bottom} />
          </div>
        </div>

        <div className="shrink-0 border-t border-slate-200 bg-white px-4 py-3 sm:px-8">
          {chips.length > 0 && <SuggestionChips chips={chips} onPick={(text) => void send(text, newClientRequestId())} />}
          <form
            className="mx-auto flex max-w-3xl items-end gap-2 rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm focus-within:border-brand-500 focus-within:ring-2 focus-within:ring-brand-500/20"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <label htmlFor="chat-input" className="sr-only">
              Your message
            </label>
            <textarea
              id="chat-input"
              rows={1}
              maxLength={1000}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Ask a question about your card..."
              className="max-h-40 min-h-[2.5rem] flex-1 resize-none bg-transparent px-2.5 py-2 text-sm focus:outline-none focus-visible:outline-none"
            />
            <Button type="submit" variant="primary" disabled={!draft.trim() || busy} aria-label="Send" className="h-10 w-10 px-0">
              <SendHorizontal className="h-4 w-4" aria-hidden />
            </Button>
          </form>
          <p className="mx-auto mt-1.5 flex max-w-3xl justify-between gap-3 text-[11px] text-slate-400">
            <span className="whitespace-nowrap">Enter to send · Shift+Enter for a new line</span>
            <span className="hidden text-right xl:inline">The assistant cannot move money, change limits or block cards; it raises a request for the team.</span>
          </p>
        </div>
      </section>

      <aside className="scroll-thin hidden min-h-0 overflow-y-auto border-l border-slate-200 bg-white xl:block" aria-label="Customer 360">
        <Customer360 customerId={customerId} />
      </aside>

      <Drawer open={panel === 'history'} onOpenChange={(o) => !o && setPanel(null)} title="Conversations">
        {history}
      </Drawer>
      <Drawer open={panel === 'customer'} onOpenChange={(o) => !o && setPanel(null)} title="Customer 360" description="Read through the account tool for this customer only">
        <Customer360 customerId={customerId} />
      </Drawer>
      <Drawer
        open={openSources !== null}
        onOpenChange={(o) => !o && setOpenSources(null)}
        title="Where this comes from"
        description="The exact evidence behind this part of the answer"
      >
        {openSources && (
          <div className="flex flex-col gap-3">
            {openSources.claim && (
              <blockquote className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700">&ldquo;{openSources.claim}&rdquo;</blockquote>
            )}
            {openSources.citations.map((c) => (
              <CitationDetail key={c.evidence_id} citation={c} />
            ))}
          </div>
        )}
      </Drawer>
    </div>
  )
}

// ------------------------------------------------------------------------------------------- pieces
/** Suggested next questions for the latest answer. An "action" chip accepts something the answer offered
 * (it raises a request), so it is marked and explains itself; the server decides which chips appear. */
function SuggestionChips({ chips, onPick }: { chips: Suggestion[]; onPick: (text: string) => void }) {
  return (
    <div className="mx-auto mb-2.5 flex max-w-3xl flex-wrap items-center gap-2" role="group" aria-label="Suggested questions">
      <span className="flex items-center gap-1 text-[11px] font-medium text-slate-400">
        <Sparkles className="h-3 w-3" aria-hidden /> Suggested
      </span>
      {chips.map((c) => (
        <button
          key={c.text}
          type="button"
          onClick={() => onPick(c.text)}
          title={
            c.kind === 'action'
              ? "This raises a request with the bank's team"
              : c.kind === 'handoff'
                ? 'Asks for a person at the bank to follow up (raises a request)'
                : undefined
          }
          className={cn(
            'inline-flex max-w-full items-center gap-1.5 rounded-full border px-3 py-1 text-left text-xs transition-colors',
            c.kind === 'question'
              ? 'border-slate-200 bg-white text-slate-700 hover:border-brand-200 hover:bg-brand-50'
              : 'border-brand-200 bg-brand-50 text-brand-800 hover:bg-brand-100',
          )}
        >
          {c.kind === 'action' && <ClipboardCheck className="h-3.5 w-3.5 shrink-0" aria-hidden />}
          {c.kind === 'handoff' && <Headset className="h-3.5 w-3.5 shrink-0" aria-hidden />}
          <span className="min-w-0">{c.text}</span>
        </button>
      ))}
    </div>
  )
}

function Welcome({ name, onPick, busy }: { name: string; onPick: (q: string) => void; busy: boolean }) {
  return (
    <div className="py-6">
      <div className="mb-7 flex items-start gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm">
          <ShieldCheck className="h-5 w-5" aria-hidden />
        </span>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">Hello {name.split(' ')[0]}, how can I help with your card?</h1>
          <p className="mt-1 text-sm leading-relaxed text-slate-500">
            I answer from the bank&apos;s approved policies and your account record, show the source of every statement, and hand
            anything that needs action to the right team.
          </p>
        </div>
      </div>
      <SectionTitle>Guided actions</SectionTitle>
      <ul className="grid grid-cols-1 gap-2.5 sm:grid-cols-2" aria-label="Example questions">
        {GUIDED.map((g) => (
          <li key={g.topic}>
            <button
              type="button"
              onClick={() => onPick(g.prompt)}
              disabled={busy}
              className="group flex h-full w-full items-start gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-left shadow-[var(--shadow-card)] transition hover:border-brand-200 hover:shadow-[var(--shadow-raised)] disabled:opacity-60"
            >
              <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-50 text-brand-700 group-hover:bg-brand-100">
                {g.icon}
              </span>
              <span>
                <span className="block text-xs font-semibold text-slate-500">{g.topic}</span>
                <span className="block text-sm text-slate-800">{g.prompt}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function HistoryList({ loading, error, onRetry, items, current, onOpen, onNew }: {
  loading: boolean
  error: unknown
  onRetry: () => void
  items: ConversationSummary[]
  current: string | null
  onOpen: (id: string) => void
  onNew: () => void
}) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="p-3">
        <Button variant="primary" className="w-full" onClick={onNew}>
          <MessageSquarePlus className="h-4 w-4" aria-hidden /> New conversation
        </Button>
      </div>
      <div className="px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">Recent</div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {loading ? (
          <Skeleton rows={5} className="px-2 pt-2" />
        ) : error ? (
          <ErrorState error={error} onRetry={onRetry} />
        ) : items.length === 0 ? (
          <p className="px-3 py-4 text-xs text-slate-500">No conversations yet.</p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {items.map((c) => (
              <li key={c.conversation_id}>
                <button
                  type="button"
                  onClick={() => onOpen(c.conversation_id)}
                  aria-current={c.conversation_id === current ? 'true' : undefined}
                  className={cn(
                    'w-full rounded-lg px-3 py-2 text-left text-sm transition-colors',
                    c.conversation_id === current ? 'bg-brand-50 text-brand-800' : 'text-slate-700 hover:bg-slate-100',
                  )}
                >
                  <span className="line-clamp-2">{c.title || 'Conversation'}</span>
                  <span className="mt-0.5 block text-[11px] text-slate-400">{dateTime(c.updated_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

/** Real stage events from the server stream; nothing here is invented or timed. */
function Progress({ stages, onStop }: { stages: string[]; onStop: () => void }) {
  const current = stages[stages.length - 1]
  return (
    <div className="flex items-start gap-3">
      <AssistantAvatar />
      <div className="flex-1 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-[var(--shadow-card)]">
        <div role="status" aria-live="polite" className="flex flex-col gap-1.5 text-sm">
          {stages.slice(0, -1).map((s) => (
            <span key={s} className="flex items-center gap-2 text-slate-400">
              <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden /> {s}
            </span>
          ))}
          <span className="flex items-center gap-2 font-medium text-slate-700">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-600" aria-hidden />
            {current ?? 'Checking policies and your account'}...
          </span>
        </div>
        <div className="mt-2 flex justify-end">
          <Button size="sm" variant="ghost" onClick={onStop}>
            <Square className="h-3 w-3" aria-hidden /> Stop waiting
          </Button>
        </div>
      </div>
    </div>
  )
}

function AssistantAvatar() {
  return (
    <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-600 text-white" aria-hidden>
      <ShieldCheck className="h-4 w-4" />
    </span>
  )
}

function Notice({ tone, icon, children, role }: { tone: 'red' | 'slate'; icon: ReactNode; children: ReactNode; role?: string }) {
  return (
    <div
      role={role}
      className={cn(
        'flex items-start gap-3 rounded-xl border px-4 py-3 text-sm',
        tone === 'red' ? 'border-rose-200 bg-rose-50 text-rose-800' : 'border-slate-200 bg-white text-slate-700',
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div className="flex-1">{children}</div>
    </div>
  )
}

function RetryButton({ onClick, disabled }: { onClick: () => void; disabled: boolean }) {
  return (
    <Button size="sm" onClick={onClick} disabled={disabled} className="mt-2">
      <RotateCw className="h-3.5 w-3.5" aria-hidden /> Retry
    </Button>
  )
}

const KIND: Record<string, { label: string; tone: string; icon: ReactNode; bar: string }> = {
  answer: { label: 'Answer', tone: 'text-emerald-700', icon: <CheckCircle2 className="h-4 w-4" />, bar: 'bg-emerald-500' },
  decline_with_reason: { label: 'Declined with reason', tone: 'text-amber-700', icon: <XCircle className="h-4 w-4" />, bar: 'bg-amber-500' },
  raise_request: { label: 'Request raised', tone: 'text-sky-700', icon: <ClipboardCheck className="h-4 w-4" />, bar: 'bg-sky-500' },
  refuse: { label: 'Refused', tone: 'text-rose-700', icon: <Ban className="h-4 w-4" />, bar: 'bg-rose-500' },
}

function AssistantMessage({ response, replayed, showTraceLink, onCite, onAskAgain, busy }: {
  response: AgentResponse
  replayed?: boolean
  showTraceLink: boolean
  onCite: (claim: string | null, citations: Citation[]) => void
  onAskAgain: () => void
  busy: boolean
}) {
  const [copied, setCopied] = useState(false)
  const { blocks, sources } = renderAnswer(response)
  const byN = new Map(sources.map((s) => [s.n, s.citation]))
  const failed = response.status === 'temporary_failure' || response.status === 'error'
  const kind = KIND[response.behaviour] ?? KIND.answer

  async function copy() {
    try {
      await navigator.clipboard.writeText(response.answer)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }

  return (
    <div className="flex items-start gap-3">
      <AssistantAvatar />
      <article className={cn('relative flex-1 overflow-hidden rounded-xl border bg-white shadow-[var(--shadow-card)]', failed ? 'border-amber-300' : 'border-slate-200')}>
        <span className={cn('absolute inset-y-0 left-0 w-1', kind.bar)} aria-hidden />
        <header className="flex flex-wrap items-center gap-2 border-b border-slate-100 py-2.5 pl-5 pr-3">
          <span className={cn('flex items-center gap-1.5 text-xs font-semibold', kind.tone)}>
            {kind.icon} {kind.label}
          </span>
          {response.reason_codes.map((code) => (
            <Badge key={code} tone="amber" title="Approved adverse-action reason code (POL-GOV-009)">
              {code}
            </Badge>
          ))}
          {response.status !== 'completed' && (
            <Badge tone={response.status === 'degraded' ? 'amber' : 'red'} title="Produced on a fallback path">
              {response.status === 'degraded' ? 'Degraded' : response.status === 'temporary_failure' ? 'Temporary failure' : 'Error'}
            </Badge>
          )}
          {replayed && <Badge tone="violet" title="Same request id: the stored result was returned">Replayed</Badge>}
          <span className="ml-auto flex items-center gap-1">
            <span className="text-[11px] text-slate-400">{dateTime(response.created_at)}</span>
            <IconButton label={copied ? 'Copied' : 'Copy answer'} onClick={() => void copy()}>
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
            </IconButton>
          </span>
        </header>

        <div className="flex flex-col gap-3 py-4 pl-5 pr-4 text-[15px] leading-relaxed text-slate-800">
          {blocks.map((b, i) => {
            if (b.kind === 'claims') {
              return (
                <p key={i}>
                  {b.items.map((item, j) => (
                    <span key={j}>
                      {item.text}
                      {item.refs.length > 0 && (
                        <SourceBadge
                          citations={item.refs.map((n) => byN.get(n)!).filter(Boolean)}
                          onOpen={(cits) => onCite(item.text, cits)}
                        />
                      )}{' '}
                    </span>
                  ))}
                </p>
              )
            }
            if (b.kind === 'notice') {
              return (
                <p key={i} className="flex gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden /> {b.text}
                </p>
              )
            }
            if (b.kind === 'guidance') {
              return (
                <p key={i} className="flex gap-2 rounded-lg bg-brand-50/70 px-3 py-2 text-xs text-slate-700">
                  <Lightbulb className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand-700" aria-hidden /> {b.text}
                </p>
              )
            }
            return (
              <p key={i} className="whitespace-pre-wrap">
                {b.text}
              </p>
            )
          })}

          {response.service_request && (
            <section
              aria-label={`Service request ${response.service_request.request_id}`}
              className="rounded-lg border border-sky-200 bg-sky-50/60 px-4 py-3"
            >
              <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-sky-900">
                <ClipboardCheck className="h-4 w-4" aria-hidden /> Service request {response.service_request.request_id}
                {response.service_request.simulated && <Badge tone="neutral">simulated</Badge>}
                {response.service_request.replayed && <Badge tone="violet">already raised</Badge>}
              </div>
              <ol className="mt-3 flex flex-col gap-2 text-xs text-sky-900/90">
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden /> Raised with the bank
                </li>
                <li className="flex items-center gap-2">
                  <UserRound className="h-4 w-4 shrink-0 text-sky-700" aria-hidden /> Routed to the <strong>{response.service_request.queue}</strong> team
                </li>
                <li className="flex items-center gap-2">
                  <CalendarClock className="h-4 w-4 shrink-0 text-sky-700" aria-hidden /> A person responds within{' '}
                  <strong>{response.service_request.sla_policy_text}</strong>
                </li>
              </ol>
            </section>
          )}

          {response.missing_information.length > 0 && (
            <div className="rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-600">
              <div className="font-semibold text-slate-700">To progress this, the team will need:</div>
              <ul className="ml-4 mt-1 list-disc">
                {response.missing_information.map((m) => (
                  <li key={m}>{m}</li>
                ))}
              </ul>
            </div>
          )}

          {failed && (
            <div className="flex items-center justify-between gap-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
              <span>This was a temporary problem on our side. Asking again starts a new request.</span>
              <Button size="sm" onClick={onAskAgain} disabled={busy}>
                <RotateCw className="h-3.5 w-3.5" aria-hidden /> Ask again
              </Button>
            </div>
          )}
        </div>

        {sources.length > 0 && (
          <footer className="border-t border-slate-100 bg-slate-50/50 py-3 pl-5 pr-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Where this answer comes from</div>
            <p className="mb-2 mt-0.5 text-[11px] text-slate-400">Tap the badge after any statement, or a line below, to see the exact source.</p>
            <ul className="grid grid-cols-1 gap-1 sm:grid-cols-2">
              {sources.map(({ n, citation }) => (
                <li key={n}>
                  <button
                    type="button"
                    onClick={() => onCite(null, [citation])}
                    className="flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-xs text-slate-600 hover:bg-white"
                  >
                    <span className="mt-0.5 text-brand-700" aria-hidden>
                      {SOURCE_KIND[citation.source_type].icon}
                    </span>
                    <SourceLine citation={citation} />
                  </button>
                </li>
              ))}
            </ul>
          </footer>
        )}
        <div className="flex items-center gap-3 border-t border-slate-100 py-1.5 pl-5 pr-4 text-[11px] text-slate-400">
          <span>Ref {response.request_id.slice(0, 12)}</span>
          {showTraceLink && (
            <Link to={`/admin/observability?trace=${encodeURIComponent(response.trace_id)}`} className="text-brand-700 hover:underline">
              View trace (admin)
            </Link>
          )}
        </div>
      </article>
    </div>
  )
}

// What each kind of evidence is called for a customer, and its icon.
const SOURCE_KIND: Record<Citation['source_type'], { label: string; icon: ReactNode }> = {
  policy: { label: 'bank policy', icon: <BookOpen className="h-3.5 w-3.5" /> },
  account_field: { label: 'your account', icon: <UserRound className="h-3.5 w-3.5" /> },
  calculation: { label: 'a calculation', icon: <Calculator className="h-3.5 w-3.5" /> },
  tool_result: { label: 'your service request', icon: <ClipboardCheck className="h-3.5 w-3.5" /> },
}
const SOURCE_ORDER: Array<Citation['source_type']> = ['policy', 'account_field', 'calculation', 'tool_result']

/** One badge after a statement: icons for the kinds of evidence it rests on. Opens all of them at once. */
function SourceBadge({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation[]) => void }) {
  const kinds = SOURCE_ORDER.filter((k) => citations.some((c) => c.source_type === k))
  const said = kinds.map((k) => SOURCE_KIND[k].label).join(', ')
  return (
    <button
      type="button"
      onClick={() => onOpen(citations)}
      title={`From ${said}. Tap to see the source.`}
      aria-label={`Show sources: ${said}`}
      className="mx-1 inline-flex -translate-y-px items-center gap-1 rounded-full bg-brand-50 px-1.5 py-0.5 align-middle text-brand-700 ring-1 ring-inset ring-brand-200 transition-colors hover:bg-brand-600 hover:text-white"
    >
      {kinds.map((k) => (
        <span key={k} aria-hidden>
          {SOURCE_KIND[k].icon}
        </span>
      ))}
    </button>
  )
}

function SourceLine({ citation }: { citation: Citation }) {
  switch (citation.source_type) {
    case 'policy':
      return (
        <span className="min-w-0">
          <span className="font-medium text-slate-700">{citation.title}</span>
          <span className="block text-slate-400">
            Bank policy {citation.document_id}, line
            {citation.line_start === citation.line_end ? ` ${citation.line_start}` : `s ${citation.line_start}-${citation.line_end}`}
          </span>
        </span>
      )
    case 'account_field':
      return (
        <span>
          <span className="font-medium text-slate-700">
            {citation.label}: {citation.value}
          </span>
          <span className="block text-slate-400">Your account record</span>
        </span>
      )
    case 'tool_result':
      return (
        <span>
          <span className="font-medium text-slate-700">Request {citation.request_id}</span>
          <span className="block text-slate-400">Service request system</span>
        </span>
      )
    case 'calculation':
      return (
        <span>
          <span className="font-medium text-slate-700">
            {citation.expression} = {citation.result}
          </span>
          <span className="block text-slate-400">Worked out from the figures above</span>
        </span>
      )
  }
}

// ------------------------------------------------------------------------------------------- Customer 360
function Customer360({ customerId }: { customerId: string }) {
  return (
    <div className="flex flex-col gap-6 p-5">
      <AccountCard customerId={customerId} />
      <RecentRequests customerId={customerId} />
    </div>
  )
}

function Fact({ label, value, emphasis = false }: { label: string; value: ReactNode; emphasis?: boolean }) {
  return (
    <div className="rounded-lg border border-slate-100 bg-slate-50/60 px-3 py-2">
      <div className="text-[11px] text-slate-500">{label}</div>
      <div className={cn('mt-0.5 tabular-nums', emphasis ? 'text-base font-semibold text-slate-900' : 'text-sm font-medium text-slate-800')}>{value}</div>
    </div>
  )
}

function AccountCard({ customerId }: { customerId: string }) {
  const account = useQuery({
    queryKey: ['customer', customerId, 'account'],
    queryFn: ({ signal }) => apiRequest<AccountPanel>('/api/v1/me/account', { role: 'customer', signal }),
    retry: 1,
  })
  if (account.isPending) return <Skeleton rows={7} />
  if (account.isError) return <ErrorState error={account.error} onRetry={() => void account.refetch()} />
  const a = account.data.account
  const utilisation = a.current_limit && a.statement_balance !== undefined ? Math.min(1, a.statement_balance / a.current_limit) : null
  return (
    <section aria-label="Your account">
      <div className="flex items-center gap-3">
        <Avatar name={a.name} size="lg" />
        <div className="min-w-0">
          <div className="truncate text-base font-semibold text-slate-900">{a.name}</div>
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <CreditCard className="h-3.5 w-3.5" aria-hidden /> {a.card_product} card · {a.customer_id}
          </div>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-2">
        <Fact label="Credit limit" value={inr(a.current_limit)} emphasis />
        <Fact label="Statement balance" value={inr(a.statement_balance)} emphasis />
        <Fact label="Minimum due" value={inr(a.minimum_due)} />
        <Fact label="Due date" value={dateOnly(a.due_date)} />
      </div>

      {utilisation !== null && (
        <div className="mt-3">
          <div className="mb-1 flex justify-between text-[11px] text-slate-500">
            <span>Balance vs limit</span>
            <span className="tabular-nums">{Math.round(utilisation * 100)}%</span>
          </div>
          <div className="h-1.5 rounded-full bg-slate-100" role="img" aria-label={`Balance is ${Math.round(utilisation * 100)}% of the limit`}>
            <div className="h-1.5 rounded-full bg-brand-600" style={{ width: `${Math.max(2, utilisation * 100)}%` }} />
          </div>
        </div>
      )}

      <dl className="mt-4 divide-y divide-slate-100 text-sm">
        {(
          [
            ['Card-year spend', inr(a.card_year_spend)],
            ['Open dispute', a.open_dispute ? <Badge key="d" tone="amber">Yes</Badge> : 'No'],
            ['Last limit increase', dateOnly(a.last_limit_increase_date)],
            ['KYC last done', dateOnly(a.kyc_last_done)],
          ] as Array<[string, ReactNode]>
        ).map(([k, v]) => (
          <div key={k} className="flex items-center justify-between py-2">
            <dt className="text-slate-500">{k}</dt>
            <dd className="font-medium text-slate-800">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-[11px] text-slate-400">
        Read live through the account tool ({account.data.attempts} attempt{account.data.attempts === 1 ? '' : 's'}). Synthetic data.
      </p>
    </section>
  )
}

function RecentRequests({ customerId }: { customerId: string }) {
  const requests = useQuery({
    queryKey: ['customer', customerId, 'requests', 'recent'],
    queryFn: ({ signal }) => apiRequest<Paged<ServiceRequest>>('/api/v1/service-requests', { role: 'customer', signal, query: { limit: 5 } }),
  })
  return (
    <section aria-label="Your requests">
      <SectionTitle
        action={
          <Link to="/requests" className="text-xs font-medium text-brand-700 hover:underline">
            View all
          </Link>
        }
      >
        Your requests
      </SectionTitle>
      {requests.isPending ? (
        <Skeleton rows={3} />
      ) : requests.isError ? (
        <ErrorState error={requests.error} onRetry={() => void requests.refetch()} />
      ) : requests.data.items.length === 0 ? (
        <EmptyState title="No service requests" hint="Requests the assistant raises for you appear here." />
      ) : (
        <ul className="flex flex-col gap-2">
          {requests.data.items.map((r) => (
            <li key={r.request_id} className="rounded-lg border border-slate-200 px-3 py-2.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono font-medium text-slate-700">{r.request_id}</span>
                <Badge tone="blue">{r.queue}</Badge>
              </div>
              <p className="mt-1 line-clamp-2 text-slate-600">{r.summary}</p>
              <p className="mt-1 text-slate-400">
                {dateTime(r.created_at)} · within {r.sla_policy_text}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
