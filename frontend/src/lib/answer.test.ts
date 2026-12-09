import { describe, expect, it } from 'vitest'
import { citationNumbers, citationTitle, renderAnswer } from './answer'
import { disputeTicket, lateFeeAnswer } from '../test/fixtures'

describe('renderAnswer', () => {
  it('numbers each cited source once, in order of first use', () => {
    const numbers = citationNumbers(lateFeeAnswer)
    expect([...numbers.entries()]).toEqual([
      ['POL-FEE-007#L8', 1],
      ['POL-FEE-007#L9', 2],
      ['ACCT:statement_balance', 3],
      ['CALC:1', 4],
    ])
  })

  it('splits a paragraph made of claims into sentences with their citation markers', () => {
    const { blocks, sources } = renderAnswer(lateFeeAnswer)
    expect(blocks).toHaveLength(1)
    expect(blocks[0]).toEqual({
      kind: 'claims',
      items: [
        { text: lateFeeAnswer.claims[0].text, refs: [1, 2] },
        { text: lateFeeAnswer.claims[1].text, refs: [3, 4, 1, 2] },
      ],
    })
    expect(sources.map((s) => s.citation.evidence_id)).toEqual(['POL-FEE-007#L8', 'POL-FEE-007#L9', 'ACCT:statement_balance', 'CALC:1'])
  })

  it('renders notice and guidance paragraphs as their own blocks', () => {
    const kinds = renderAnswer(disputeTicket).blocks.map((b) => b.kind)
    expect(kinds).toEqual(['claims', 'notice', 'guidance'])
  })

  it('falls back to plain text when the answer does not match the claims exactly', () => {
    const altered = { ...lateFeeAnswer, answer: 'Something the claims do not cover.' }
    const { blocks, sources } = renderAnswer(altered)
    expect(blocks).toEqual([{ kind: 'text', text: 'Something the claims do not cover.' }])
    expect(sources).toHaveLength(4) // sources are still listed
  })

  it('ignores evidence ids that have no citation (never invents a source)', () => {
    const withUnknown = {
      ...lateFeeAnswer,
      claims: [{ ...lateFeeAnswer.claims[0], evidence_ids: ['POL-NOPE#L1', 'POL-FEE-007#L8'] }],
      answer: lateFeeAnswer.claims[0].text,
    }
    const { blocks } = renderAnswer(withUnknown)
    expect(blocks[0]).toMatchObject({ kind: 'claims', items: [{ refs: [1] }] })
  })

  it('titles each kind of citation', () => {
    expect(citationTitle(lateFeeAnswer.citations[0])).toBe('POL-FEE-007 · line 8')
    expect(citationTitle(lateFeeAnswer.citations[2])).toBe('Your account · Statement balance')
    expect(citationTitle(disputeTicket.citations[0])).toBe('Service request SR-R42F7Q8Y2K')
  })
})
