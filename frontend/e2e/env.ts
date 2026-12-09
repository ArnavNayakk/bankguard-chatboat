// Shared by playwright.config.ts and the specs. Uncommon ports by default (Docker/WSL commonly hold 8765 and
// 5174); override with BANKGUARD_E2E_API_PORT / BANKGUARD_E2E_UI_PORT. The token only exists for the
// throwaway E2E backend.
export const API_PORT = Number(process.env.BANKGUARD_E2E_API_PORT ?? 18765)
export const UI_PORT = Number(process.env.BANKGUARD_E2E_UI_PORT ?? 15174)
export const ADMIN_TOKEN = 'e2e-admin-token-not-a-secret'
