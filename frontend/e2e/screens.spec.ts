// Not part of the suite (skipped unless BANKGUARD_SCREENSHOTS=<dir>): captures each page for visual review/docs.
import { test } from '@playwright/test'
import { ADMIN_TOKEN } from './env'

test.skip(!process.env.BANKGUARD_SCREENSHOTS, 'screenshots only on request')

async function settle(page: import('@playwright/test').Page) {
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(400)
}

test('capture pages', async ({ page }) => {
  const out = process.env.BANKGUARD_SCREENSHOTS!
  await page.goto('/')
  await settle(page)
  await page.screenshot({ path: `${out}/01-signin.png` })
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByRole('button', { name: /Ishaan Chatterjee/ }).click()
  await settle(page)
  await page.screenshot({ path: `${out}/02-assistant-welcome.png` })
  const box = page.getByLabel('Your message')
  for (const q of ['Could I qualify for a higher credit limit right now?', "There's a charge on my statement I didn't make. What can you do?"]) {
    await box.fill(q)
    await box.press('Enter')
    await page.getByText('Stop waiting').waitFor({ state: 'detached', timeout: 30_000 })
  }
  await settle(page)
  await page.screenshot({ path: `${out}/03-assistant-answers.png` })
  await page.getByRole('link', { name: 'Service requests' }).click()
  await settle(page)
  await page.screenshot({ path: `${out}/04-requests.png` })
  await page.getByRole('tab', { name: /Operations/ }).click()
  await page.getByText('Trace explorer').waitFor()
  await settle(page)
  await page.screenshot({ path: `${out}/05-monitoring.png`, fullPage: true })
  const pages: Array<[string, string, RegExp]> = [
    ['Evaluations', '06-evaluations', /No evaluation runs yet|Release gate/],
    ['Policies', '07-policies', /Pinned values/],
    ['Security lab', '08-security-lab', /BRK-1A/],
    ['Settings', '09-settings', /Readiness/],
  ]
  for (const [name, file, ready] of pages) {
    await page.getByRole('link', { name, exact: true }).click()
    await page.getByText(ready).first().waitFor()
    await settle(page)
    await page.screenshot({ path: `${out}/${file}.png`, fullPage: true })
  }
})

test('capture assistant on a phone', async ({ browser }) => {
  const out = process.env.BANKGUARD_SCREENSHOTS!
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
  await page.goto('/')
  await page.getByRole('button', { name: /Ishaan Chatterjee/ }).click()
  const box = page.getByLabel('Your message')
  await box.fill('What markup applies when I pay in a foreign currency?')
  await box.press('Enter')
  await page.getByText('Where this answer comes from').waitFor()
  await page.screenshot({ path: `${out}/10-assistant-phone.png` })
  await page.getByRole('button', { name: 'Customer 360' }).click()
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${out}/11-customer360-phone.png` })
  await page.close()
})
