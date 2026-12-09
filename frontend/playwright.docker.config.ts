// Runs the E2E specs against the Docker stack (docker compose up) instead of starting dev servers.
//   BANKGUARD_ADMIN_TOKEN must be the E2E token in the stack;  npx playwright test -c playwright.docker.config.ts
import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  testIgnore: ['screens.spec.ts'],
  grepInvert: /customer token cannot read admin APIs/, // calls the backend directly; it is not published by compose
  timeout: 60_000,
  expect: { timeout: 15_000 },
  workers: 1,
  reporter: 'list',
  use: { baseURL: process.env.BANKGUARD_DOCKER_URL ?? 'http://localhost:8080' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
})
