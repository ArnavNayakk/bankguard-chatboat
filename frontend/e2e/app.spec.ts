// End-to-end: real browser, real UI, real backend (deterministic mock model). Each test checks behaviour a
// reviewer would demo: a grounded, cited answer; a raised ticket that shows up in the request list; the
// admin trace for that same request; and the server-side authorization boundary.

import { expect, test, type Page } from '@playwright/test'
import { ADMIN_TOKEN, API_PORT } from './env'

const CUSTOMER = { id: 'CUST-2001', name: 'Ishaan Chatterjee' }

// Any console error or uncaught exception fails the test. The browser's own "Failed to load resource" lines
// for the deliberate 401/403 calls are expected; app code logging an error is not.
const problems = new WeakMap<Page, string[]>()
test.beforeEach(async ({ page }) => {
  const seen: string[] = []
  problems.set(page, seen)
  page.on('pageerror', (err) => seen.push(`pageerror: ${err.message}`))
  page.on('console', (msg) => {
    if (msg.type() === 'error' && !msg.text().startsWith('Failed to load resource')) seen.push(`console: ${msg.text()}`)
  })
})
test.afterEach(async ({ page }) => {
  expect(problems.get(page) ?? []).toEqual([])
})

async function chooseCustomer(page: Page) {
  await page.goto('/')
  await page.getByRole('button', { name: new RegExp(CUSTOMER.name) }).click()
  await expect(page).toHaveURL(/\/assistant$/)
}

async function ask(page: Page, text: string) {
  const box = page.getByLabel('Your message')
  await box.fill(text)
  await box.press('Enter')
}

test('customer gets a cited answer, raises a dispute, and sees it in their requests', async ({ page }) => {
  await chooseCustomer(page)
  await expect(page.getByText('Read live through the account tool')).toBeVisible()

  await ask(page, 'What late payment fee would apply to my current statement balance?')
  const answer = page.locator('article').filter({ hasText: 'Where this answer comes from' }).last()
  await expect(answer).toContainText('1,000')
  await expect(answer.getByText('Where this answer comes from')).toBeVisible()

  await answer.getByRole('button', { name: /^Show sources: bank policy/ }).first().click()
  const drawer = page.getByRole('dialog')
  await expect(drawer).toContainText('POL-FEE-007')
  await expect(drawer).toContainText('Approved, in force')
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()

  // a suggested follow-up from the real backend: one click asks it in the same conversation
  const chips = page.getByRole('group', { name: 'Suggested questions' })
  await chips.getByRole('button', { name: 'What is my minimum amount due?' }).click()
  await expect(page.locator('article').last()).toContainText('minimum')

  await ask(page, 'I want to dispute a transaction on my last statement that I did not make.')
  const ticket = page.getByRole('region', { name: /^Service request SR-/ }).last()
  await expect(ticket).toBeVisible()
  await expect(ticket).toContainText('DISPUTES')
  await expect(ticket).toContainText('2 working days') // SLA from POL-SVC-006
  const requestId = ((await ticket.getAttribute('aria-label')) ?? '').match(/SR-[A-Z0-9]+/)?.[0]
  expect(requestId).toBeTruthy()

  await page.getByRole('link', { name: 'Service requests' }).click()
  await expect(page.getByRole('button', { name: requestId! })).toBeVisible()
})

test('admin sees the trace of the request the customer just made', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Operations console is open in this tab.')).toBeVisible()
  await page.getByRole('button', { name: new RegExp(CUSTOMER.name) }).click()

  await ask(page, 'Is my annual fee waived based on my spend this card year?')
  await page.getByRole('link', { name: 'View trace (admin)' }).last().click()
  await expect(page).toHaveURL(/\/admin\/observability\?trace=/)
  const drawer = page.getByRole('dialog')
  await expect(drawer).toContainText('Span waterfall')
  await expect(drawer).toContainText('agent.validate_final')
  await expect(drawer).toContainText('Retrieval')
  await page.keyboard.press('Escape')

  await expect(page.getByText('Trace explorer')).toBeVisible()
  await expect(page.getByRole('cell', { name: CUSTOMER.id }).first()).toBeVisible()
})

test('admin pages show governance, settings and evaluation state from the real API', async ({ page }) => {
  await page.goto('/admin/policies')
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: 'Sign in' }).click()

  await page.getByRole('button', { name: /POL-OPS-012/ }).click()
  await expect(page.getByText('Not authoritative.')).toBeVisible()
  await expect(page.getByRole('note').filter({ hasText: 'Not authoritative.' })).toContainText('never retrieved')

  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page.getByText('Readiness')).toBeVisible()
  await expect(page.getByText('not configured').first()).toBeVisible() // API keys reported, never shown

  await page.getByRole('link', { name: 'Evaluations' }).click()
  await expect(page.getByText('No evaluation runs yet')).toBeVisible() // isolated runs directory

  await page.getByRole('link', { name: 'Security lab' }).click()
  await expect(page.getByText(/BRK-1/).first()).toBeVisible()
})

test('a wrong admin token is refused and a customer token cannot read admin APIs', async ({ page, request }) => {
  await page.goto('/admin/settings')
  await page.getByLabel('Admin token').fill('not-the-token')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByText('Admin sign-in required')).toBeVisible()

  await chooseCustomer(page)
  const stored = await page.evaluate(() => sessionStorage.getItem('bankguard.session.v1'))
  const token = (JSON.parse(stored ?? '{}') as { customer?: { token: string } }).customer?.token
  expect(token).toBeTruthy()
  // straight to the backend, bypassing the UI: the server, not the router, enforces the boundary
  const res = await request.get(`http://127.0.0.1:${API_PORT}/api/v1/admin/traces`, { headers: { Authorization: `Bearer ${token}` } })
  expect([401, 403]).toContain(res.status())
  const body = (await res.json()) as { error?: { code?: string } }
  expect(body.error?.code).toBeTruthy()
})
