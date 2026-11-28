import { defineConfig, devices } from '@playwright/test'
import path from 'node:path'

const backendDir = path.resolve(process.cwd(), '..')
const runId = `${Date.now()}-${process.pid}`
const port = Number(process.env.AUTOPSY_E2E_PORT || 8080)

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${port}/ui/`,
    trace: 'retain-on-failure',
    ...devices['Desktop Chrome'],
  },
  webServer: {
    command: `python -m uvicorn autopsy.main:app --host 127.0.0.1 --port ${port}`,
    cwd: backendDir,
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
    env: {
      ...process.env,
      AUTOPSY_DATABASE_URL: `sqlite:///./ui-playwright-${runId}.db`,
      AUTOPSY_BLOB_DIR: `./ui-playwright-blobs-${runId}`,
      AUTOPSY_API_KEY: 'autopsy-playwright-local-key',
      AUTOPSY_SETTLE_SECONDS: '5',
      AUTOPSY_RECORD_DIR: '',
    },
  },
})
