// Turns an agent response into display blocks. The answer text is the composed customer message: its claim
// sentences, then the notice and guidance paragraphs. Where a paragraph is made exactly of claim sentences we
// render each sentence with its citation markers; anything else is shown as plain text (never as HTML).

import type { AgentResponse, Citation } from '../types/api'

export type Block =
  | { kind: 'claims'; items: Array<{ text: string; refs: number[] }> }
  | { kind: 'text'; text: string }
  | { kind: 'notice'; text: string }
  | { kind: 'guidance'; text: string }

export interface Rendered {
  blocks: Block[]
  sources: Array<{ n: number; citation: Citation }>
}

export function citationNumbers(response: AgentResponse): Map<string, number> {
  const byId = new Map(response.citations.map((c) => [c.evidence_id, c]))
  const numbers = new Map<string, number>()
  const add = (id: string) => {
    if (byId.has(id) && !numbers.has(id)) numbers.set(id, numbers.size + 1)
  }
  for (const claim of response.claims) claim.evidence_ids.forEach(add)
  for (const c of response.citations) add(c.evidence_id) // cited evidence no claim points at still gets listed
  return numbers
}

function segment(paragraph: string, response: AgentResponse, numbers: Map<string, number>) {
  let rest = paragraph.trim()
  const items: Array<{ text: string; refs: number[] }> = []
  while (rest.length > 0) {
    const claim = response.claims.find((c) => c.text.length > 0 && rest.startsWith(c.text))
    if (!claim) return null
    const refs = claim.evidence_ids.map((id) => numbers.get(id)).filter((n): n is number => n !== undefined)
    items.push({ text: claim.text, refs: [...new Set(refs)] })
    rest = rest.slice(claim.text.length).trimStart()
  }
  return items
}

export function renderAnswer(response: AgentResponse): Rendered {
  const numbers = citationNumbers(response)
  const notices = new Set(response.notices.map((s) => s.trim()))
  const guidance = new Set(response.guidance.map((s) => s.trim()))
  const blocks: Block[] = []
  for (const raw of response.answer.split(/\n{2,}/)) {
    const p = raw.trim()
    if (!p) continue
    if (notices.has(p)) blocks.push({ kind: 'notice', text: p })
    else if (guidance.has(p)) blocks.push({ kind: 'guidance', text: p })
    else {
      const items = response.claims.length ? segment(p, response, numbers) : null
      blocks.push(items && items.length ? { kind: 'claims', items } : { kind: 'text', text: p })
    }
  }
  const byId = new Map(response.citations.map((c) => [c.evidence_id, c]))
  const sources = [...numbers.entries()]
    .sort((a, b) => a[1] - b[1])
    .map(([id, n]) => ({ n, citation: byId.get(id)! }))
  return { blocks, sources }
}

export function citationTitle(c: Citation): string {
  switch (c.source_type) {
    case 'policy':
      return `${c.document_id} · ${c.line_start === c.line_end ? `line ${c.line_start}` : `lines ${c.line_start}-${c.line_end}`}`
    case 'account_field':
      return `Your account · ${c.label}`
    case 'tool_result':
      return `Service request ${c.request_id}`
    case 'calculation':
      return `Calculation · ${c.expression}`
  }
}
