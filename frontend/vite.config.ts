/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The browser talks only to this origin; /api is proxied to the backend (no CORS, no API URL in the bundle).
const api = process.env.BANKGUARD_API_TARGET ?? 'http://127.0.0.1:8000'
const proxy = { '/api': api, '/health': api }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: Number(process.env.BANKGUARD_UI_PORT ?? 5173), strictPort: true, proxy },
  preview: { port: 4173, proxy },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
  },
})
