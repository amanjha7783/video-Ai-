import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:4179'
export default defineConfig({
  testDir: './tests',
  use: {
    baseURL,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    locale: 'en-US',
    timezoneId: 'UTC',
    reducedMotion: 'reduce',
    viewport: { width: 1440, height: 960 },
  },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4179 --strictPort',
    env: { VITE_API_URL: baseURL, VITE_STORAGE_ORIGIN: 'https://storage.example.invalid' },
    url: baseURL,
    reuseExistingServer: false,
  },
})
