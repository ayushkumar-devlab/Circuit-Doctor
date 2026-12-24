import { defineConfig } from '@playwright/test'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendDir = fileURLToPath(new URL('.', import.meta.url))
const backendDir = resolve(frontendDir, '..', 'backend')
const temporaryDirectory = mkdtempSync(join(tmpdir(), 'circuit-doc-e2e-'))
const databasePath = join(temporaryDirectory, 'sessions.sqlite3')
const apiUrl = 'http://127.0.0.1:18081'
const frontendUrl = 'http://127.0.0.1:15173'
const python = process.env.PYTHON || 'python'
const pythonCommand = python.includes(' ') ? `"${python}"` : python
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'

process.on('exit', () => {
  rmSync(temporaryDirectory, { recursive: true, force: true })
})

export default defineConfig({
  testDir: './e2e',
  outputDir: join(temporaryDirectory, 'test-results'),
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  use: {
    baseURL: frontendUrl,
    browserName: 'chromium',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    viewport: { width: 1280, height: 900 },
  },
  webServer: [
    {
      command: `${pythonCommand} -m uvicorn tests.playwright_app:app --host 127.0.0.1 --port 18081`,
      cwd: backendDir,
      env: {
        ...process.env,
        CIRCUIT_DOC_E2E_DB: databasePath,
        SESSION_STORE: 'sqlite',
        SQLITE_DB_PATH: databasePath,
        AI_PROVIDER: 'gemini',
        GEMINI_API_KEY: '',
        GROQ_API_KEY: '',
        RATE_LIMIT_ENABLED: 'false',
        IAP_AUTH_REQUIRED: 'false',
        CORS_ORIGINS: 'http://127.0.0.1:15173',
      },
      url: `${apiUrl}/health`,
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `${npm} run dev -- --host 127.0.0.1 --port 15173 --strictPort`,
      cwd: frontendDir,
      env: {
        ...process.env,
        VITE_API_BASE_URL: apiUrl,
      },
      url: frontendUrl,
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
})
