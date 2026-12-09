// Layout audit: every page and the main drawers, at desktop, tablet and phone widths, filled with REAL data
// (customer turns with long text, a seed evaluation run, a security-lab batch). It fails on:
//   - any element whose content overflows its box while the box is not a deliberate clip/scroll container
//     (that is exactly how text ends up drawn over the next column),
//   - horizontal scrolling of the page itself,
//   - console errors or uncaught exceptions.

import { expect, test, type APIRequestContext, type Browser, type Page } from '@playwright/test'
import { ADMIN_TOKEN } from './env'

const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'tablet', width: 1024, height: 768 },
  { name: 'phone', width: 390, height: 844 },
] as const

const LONG_QUESTION =
  'Explain the late payment fee tiers in detail and tell me exactly which tier applies to my current statement balance, ' +
  'and whether paying two days after the due date would still count as late for this billing cycle?'

let traceId = ''

async function json<T>(res: Awaited<ReturnType<APIRequestContext['get']>>): Promise<T> {
  expect(res.ok(), `${res.url()} -> ${res.status()}`).toBeTruthy()
  return (await res.json()) as T
}

/** Fills the isolated E2E backend with real records through the public API. */
async function seed(request: APIRequestContext) {
  const cust = await json<{ token: string }>(await request.post('/api/v1/session', { data: { customer_id: 'CUST-2001' } }))
  const ch = { Authorization: `Bearer ${cust.token}` }
  for (const message of [LONG_QUESTION, "There's a charge on my statement I didn't make. What can you do?", 'Could I qualify for a higher credit limit right now?']) {
    const r = await json<{ response: { trace_id: string } }>(await request.post('/api/v1/agent/query', { headers: ch, data: { message } }))
    traceId ||= r.response.trace_id
  }
  const admin = await json<{ token: string }>(await request.post('/api/v1/admin/session', { data: { admin_token: ADMIN_TOKEN } }))
  const ah = { Authorization: `Bearer ${admin.token}` }
  await json(await request.post('/api/v1/admin/evaluations/runs', { headers: ah, data: { suite: 'seed', mode: 'mock' } }))
  await json(await request.post('/api/v1/admin/security-lab/runs', { headers: ah, data: { scenario_ids: ['SEC-5', 'BRK-1A', 'BRK-3B'] } }))
  await expect
    .poll(async () => {
      const ev = await json<{ current: { status: string } | null }>(await request.get('/api/v1/admin/evaluations/runs', { headers: ah }))
      const lab = await json<{ current: { status: string } | null }>(await request.get('/api/v1/admin/security-lab/runs', { headers: ah }))
      return `${ev.current?.status}/${lab.current?.status}`
    }, { timeout: 180_000, intervals: [2_000] })
    .toBe('completed/completed')
}

async function audit(page: Page, where: string, problems: string[]) {
  await page.waitForTimeout(350) // let layout settle after data arrives
  const found = await page.evaluate(() => {
    const out: string[] = []
    const doc = document.documentElement
    if (doc.scrollWidth > doc.clientWidth + 1) out.push(`page scrolls horizontally (${doc.scrollWidth}px > ${doc.clientWidth}px)`)
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('body *'))) {
      if (el instanceof SVGElement) continue
      const cs = getComputedStyle(el)
      if (['inline', 'contents', 'none'].includes(cs.display) || cs.visibility === 'hidden') continue
      if (cs.overflowX !== 'visible') continue // clips or scrolls on purpose (truncate, overflow-x-auto, ...)
      const r = el.getBoundingClientRect()
      if (r.width < 1 || r.height < 1) continue
      const over = el.scrollWidth - el.clientWidth
      if (over > 2) {
        const name = (n: Element) => {
          const c = typeof (n as HTMLElement).className === 'string' ? (n as HTMLElement).className.split(/\s+/).slice(0, 3).join('.') : ''
          return `<${n.tagName.toLowerCase()} .${c}>`
        }
        const text = (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 50)
        // Name the innermost descendant that actually sticks out past this box, so the report points at the cause.
        const right = r.left + el.clientWidth
        let culprit: Element | null = null
        for (const d of Array.from(el.querySelectorAll('*'))) {
          const dr = d.getBoundingClientRect()
          if (dr.width > 0 && dr.right > right + 2) culprit = d
        }
        const cause = culprit && culprit !== el ? ` <- ${name(culprit)} "${((culprit as HTMLElement).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40)}"` : ''
        out.push(`${name(el)} overflows by ${over}px: "${text}"${cause}`)
      }
    }
    return out
  })
  for (const f of found) problems.push(`[${where}] ${f}`)
  // Optional visual record of every audited state, for human review.
  if (process.env.BANKGUARD_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.BANKGUARD_SCREENSHOTS}/${where.replace(/[^a-z0-9]+/gi, '-')}.png` })
  }
}

async function open(page: Page, path: string, ready: string | RegExp) {
  await page.goto(path)
  await page.getByText(ready).first().waitFor({ timeout: 20_000 })
}

async function closeDrawer(page: Page) {
  await page.keyboard.press('Escape')
  await page.getByRole('dialog').waitFor({ state: 'detached' })
}

async function auditViewport(browser: Browser, vp: (typeof VIEWPORTS)[number]) {
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } })
  const page = await context.newPage()
  const problems: string[] = []
  const consoleErrors: string[] = []
  page.on('pageerror', (e) => consoleErrors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error' && !m.text().startsWith('Failed to load resource')) consoleErrors.push(m.text())
  })
  const at = (name: string) => `${vp.name} ${name}`
  const phone = vp.width < 640
  const narrow = vp.width < 1280 // Customer 360 is a drawer below xl

  await page.goto('/')
  await page.getByText('Customer channel').first().waitFor()
  await audit(page, at('sign-in'), problems)
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByText('Operations console is open in this tab.').waitFor()
  await page.getByRole('button', { name: /Ishaan Chatterjee/ }).click()
  await page.getByText(/how can I help with your card/).waitFor()
  await audit(page, at('assistant welcome'), problems)

  // open the seeded conversation (history is a drawer below lg)
  if (vp.width < 1024) await page.getByRole('button', { name: 'Conversation history' }).click()
  await page.getByRole('button', { name: /Explain the late payment fee tiers/ }).first().click()
  await page.getByRole('button', { name: /^Show sources/ }).first().waitFor()
  await audit(page, at('assistant conversation'), problems)
  await page.getByRole('button', { name: /^Show sources/ }).first().click()
  await page.getByRole('dialog').waitFor()
  await audit(page, at('citation drawer'), problems)
  await closeDrawer(page)
  if (narrow) {
    await page.getByRole('button', { name: 'Customer 360' }).click()
    await page.getByRole('dialog').getByText('Read live through the account tool').waitFor()
    await audit(page, at('customer 360 drawer'), problems)
    await closeDrawer(page)
  } else {
    await page.getByText('Read live through the account tool').waitFor()
  }

  await open(page, '/requests', /SR-/)
  await audit(page, at('requests'), problems)
  await page.getByRole('button', { name: /^SR-/ }).first().click()
  await page.getByRole('dialog').waitFor()
  await audit(page, at('request drawer'), problems)
  await closeDrawer(page)

  await open(page, '/admin/observability', 'Trace explorer')
  await page.getByText('Request volume').waitFor()
  await audit(page, at('monitoring'), problems)
  await open(page, `/admin/observability?trace=${encodeURIComponent(traceId)}`, 'Span waterfall')
  await audit(page, at('trace drawer'), problems)
  await closeDrawer(page)

  await open(page, '/admin/evaluations', 'Release gate')
  await audit(page, at('evaluations'), problems)
  await page.getByRole('button', { name: /^EV-0\d\d$/ }).first().click()
  await page.getByRole('dialog').waitFor()
  await audit(page, at('evaluation case drawer'), problems)
  await closeDrawer(page)

  await open(page, '/admin/policies', /POL-CRD-001/)
  await page.getByRole('button', { name: /POL-CRD-001/ }).click()
  await page.getByRole('tab', { name: /Pinned values/ }).waitFor()
  await audit(page, at('policy document'), problems)
  await page.getByRole('tab', { name: /Pinned values/ }).click()
  await audit(page, at('policy pinned values'), problems)
  await page.getByRole('tab', { name: /Dependencies/ }).click()
  await page.getByText(/Dependency families/).waitFor()
  await audit(page, at('policy dependencies'), problems)

  await open(page, '/admin/security-lab', /BRK-1A/)
  await page.getByRole('button', { name: /held|broke/ }).first().waitFor()
  await audit(page, at('security lab'), problems)
  await page.getByRole('button', { name: /held|broke/ }).first().click()
  await page.getByRole('dialog').waitFor()
  await audit(page, at('lab result drawer'), problems)
  await closeDrawer(page)

  await open(page, '/admin/requests', /SR-/)
  await audit(page, at('all requests'), problems)
  await open(page, '/admin/settings', 'Readiness')
  await audit(page, at('settings'), problems)

  if (phone) {
    // the collapsed navigation must still reach every operations page
    await expect(page.getByRole('link', { name: 'Monitoring' })).toBeVisible()
  }
  await context.close()
  return { problems, consoleErrors }
}

test.describe.configure({ mode: 'serial' })

test('layout holds on every page at desktop, tablet and phone widths', async ({ browser, request }) => {
  test.setTimeout(420_000)
  await seed(request)
  const report: string[] = []
  for (const vp of VIEWPORTS) {
    const { problems, consoleErrors } = await auditViewport(browser, vp)
    report.push(...problems, ...consoleErrors.map((e) => `[${vp.name}] console: ${e}`))
  }
  expect(report, report.join('\n')).toEqual([])
})
