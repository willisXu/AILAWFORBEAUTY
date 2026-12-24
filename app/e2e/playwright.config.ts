// Playwright configuration for the browser-level smoke test (npm run test:e2e).
//
// The suite runs against the static export in app/out, served by
// e2e/static-server.mjs exactly as GitHub Pages serves it (basePath
// /AILAWFORBEAUTY, data files from the repository's data/ tree). Build first:
// `npm run build`; CI does that in the same job before this runs.
//
// Locally, with a Playwright browser already on the machine, point the runner at
// it (PLAYWRIGHT_BROWSERS_PATH=<dir>) so nothing is downloaded; CI installs it
// with `npx playwright install --with-deps chromium`.
import fs from 'node:fs'
import path from 'node:path'
import { defineConfig } from '@playwright/test'

export const BASE_PATH = '/AILAWFORBEAUTY'
export const PORT = Number(process.env.E2E_PORT || 4173)

const appDir = path.resolve(__dirname, '..')
const outDir = path.join(appDir, 'out')

if (!fs.existsSync(path.join(outDir, 'index.html'))) {
  throw new Error(
    `[e2e] static export not found at ${outDir}/index.html. ` +
    'Run "npm run build" in app/ first: the e2e suite tests the built site.'
  )
}

export default defineConfig({
  testDir: __dirname,
  testMatch: /.*\.spec\.ts$/,
  outputDir: path.join(appDir, 'test-results'),
  // The whole suite is meant to finish in well under two minutes.
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  forbidOnly: !!process.env.CI,
  reporter: [
    ['list'],
    ['html', { outputFolder: path.join(appDir, 'playwright-report'), open: 'never' }],
  ],
  use: {
    browserName: 'chromium',
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1280, height: 900 },
    deviceScaleFactor: 1,
    locale: 'zh-TW',
    acceptDownloads: true,
    trace: 'off',
    video: 'off',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `node e2e/static-server.mjs --port ${PORT}`,
    cwd: appDir,
    url: `http://127.0.0.1:${PORT}${BASE_PATH}/`,
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
    stdout: 'ignore',
    stderr: 'pipe',
  },
})
