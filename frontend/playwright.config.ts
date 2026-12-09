// End-to-end tests against the REAL backend (mock model, deterministic account tool) and the real UI.
// Both servers are started here on their own ports with an isolated state directory, so a developer's
// running instance and data are never touched.

import { defineConfig, devices } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ADMIN_TOKEN, API_PORT, UI_PORT } from './e2e/env'

const backendDir = resolve(fileURLToPath(new URL('.', import.meta.url)), '..', 'backend')
const python =
  process.env.BANKGUARD_PYTHON ?? join(backendDir, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const stateDir = process.env.BANKGUARD_E2E_STATE ?? mkdtempSync(join(tmpdir(), 'bankguard-e2e-'))

export default defineConfig({
  testDir: './e2e',
  testIgnore: ['.state/**'], // local scratch specs never run in the suite
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: `"${python}" -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port ${API_PORT}`,
      cwd: backendDir,
      url: `http://127.0.0.1:${API_PORT}/health/ready`,
      timeout: 180_000,
      reuseExistingServer: false,
      env: {
        BANKGUARD_APP_ENV: 'demo',
        BANKGUARD_ADMIN_TOKEN: ADMIN_TOKEN,
        BANKGUARD_VAR_DIR: join(stateDir, 'var'),
        BANKGUARD_EVAL_RUNS_DIR: join(stateDir, 'eval_runs'),
        BANKGUARD_ACCOUNT_TOOL_TIMEOUT_RATE: '0',
        BANKGUARD_LLM_PRIMARY_PROVIDER: 'mock',
        BANKGUARD_LLM_SECONDARY_PROVIDER: 'none',
        BANKGUARD_RATE_LIMIT_PER_MINUTE: '120',
      },
    },
    {
      // --bypass-lock: E2E runs its own isolated UI even while a developer dev server is running.
      command: `npx vite --host 127.0.0.1 --port ${UI_PORT} --strictPort --bypass-lock`,
      url: `http://127.0.0.1:${UI_PORT}`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: { BANKGUARD_API_TARGET: `http://127.0.0.1:${API_PORT}`, BANKGUARD_UI_PORT: String(UI_PORT) },
    },
  ],
})

