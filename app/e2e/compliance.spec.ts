/**
 * Browser-level smoke test for the static export (see playwright.config.ts).
 *
 * Covers the three user journeys the unit tests cannot reach: upload a CSV and
 * read the multi-market compliance matrix (plus CSV and PDF export), browse the
 * parsed regulation tables, and render the cross-market comparison. Verdicts
 * are asserted for the EU column, where the fixture ingredients exercise every
 * branch of the checker: banned, restricted within the limit, a product-type
 * band (insufficient_info / verify_product_type_limit), not listed (not_listed),
 * and a limit-bearing ingredient with a blank concentration (insufficient_info).
 */
import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type ConsoleMessage, type Download, type Page } from '@playwright/test'
import { BASE_PATH } from './playwright.config'

const HOME = `${BASE_PATH}/`
const FIXTURE_CSV = path.join(__dirname, 'fixtures', 'sample-formulation.csv')
// The market order the page uses (UploadSection default markets = result keys)
const MARKETS = ['EU', 'JP', 'CN', 'CA', 'ASEAN']
const FIXTURE_INGREDIENTS = ['Formaldehyde', 'Salicylic Acid', 'Benzophenone-3', 'Aqua', 'Phenoxyethanol']
// Where the screenshot of the rendered matrix goes (outside the repo when the
// caller says so; test-results/ is gitignored otherwise).
const MATRIX_SCREENSHOT =
  process.env.E2E_MATRIX_SCREENSHOT || path.join(__dirname, '..', 'test-results', 'matrix.png')

type TabId = 'tab-ingredient' | 'tab-regulation' | 'tab-browser' | 'tab-comparison'

/**
 * Console errors the static export produces by design, and nothing else:
 *   - lib/dataFetcher.fetchParsedTables probes the Vercel API route
 *     (/api/parsed-tables) before falling back to the static JSON files. The
 *     static site has no API, so Chromium logs the 404 as "Failed to load
 *     resource". The fallback is the production path on GitHub Pages, so this
 *     error carries no information about the page.
 */
function isHarmlessConsoleError(message: ConsoleMessage): boolean {
  const url = message.location().url || ''
  return url.includes('/api/parsed-tables')
}

/** Collects console errors and uncaught exceptions for the whole page lifetime. */
function trackPageErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('console', message => {
    if (message.type() !== 'error' || isHarmlessConsoleError(message)) return
    errors.push(`console.error: ${message.text()} @ ${message.location().url}:${message.location().lineNumber}`)
  })
  page.on('pageerror', error => errors.push(`pageerror: ${error.message}`))
  return errors
}

/**
 * Switch tabs. The export is static HTML that React hydrates once the page's
 * scripts have run, and a click delivered before hydration is simply lost, so
 * the click is retried until the tab reports itself active.
 */
async function openTab(page: Page, tab: TabId): Promise<void> {
  await expect(async () => {
    await page.getByTestId(tab).click()
    await expect(page.getByTestId(tab)).toHaveAttribute('data-active', 'true', { timeout: 1_000 })
  }).toPass({ timeout: 20_000 })
}

/** Load the page, prove it is interactive, and land on the Ingredient Check tab. */
async function gotoIngredientCheck(page: Page): Promise<void> {
  const response = await page.goto(HOME)
  expect(response?.status()).toBe(200)
  await openTab(page, 'tab-regulation')
  await expect(page.getByTestId('upload-section')).toBeHidden()
  await openTab(page, 'tab-ingredient')
  await expect(page.getByTestId('upload-section')).toBeVisible()
}

/** Upload the fixture CSV and wait for the compliance matrix. */
async function uploadFixture(page: Page) {
  await page.locator('#file-upload').setInputFiles(FIXTURE_CSV)
  const matrix = page.getByTestId('compliance-matrix')
  // Five markets x six rule files are fetched and indexed before the first verdict
  await expect(matrix).toBeVisible({ timeout: 30_000 })
  await expect(matrix.getByTestId('market-summary')).toHaveCount(MARKETS.length)
  return matrix
}

function verdictCell(page: Page, market: string, ingredient: string) {
  return page.locator(`[data-testid="verdict-cell"][data-market="${market}"][data-ingredient="${ingredient}"]`)
}

async function readDownload(download: Download): Promise<Buffer> {
  expect(await download.failure()).toBeNull()
  return fs.readFileSync(await download.path())
}

/** Split one line of the exported CSV, which quotes every field ("" escapes a quote). */
function parseQuotedCsvLine(line: string): string[] {
  const fields: string[] = []
  const field = /"((?:[^"]|"")*)"(,|$)/g
  let position = 0
  for (;;) {
    field.lastIndex = position
    const match = field.exec(line)
    if (!match || match.index !== position) {
      throw new Error(`field at offset ${position} is not quoted: ${JSON.stringify(line)}`)
    }
    fields.push(match[1].replace(/""/g, '"'))
    position = field.lastIndex
    if (match[2] === '') return fields
  }
}

test.describe('static export', () => {
  test('loads under the basePath without console errors', async ({ page }) => {
    const errors = trackPageErrors(page)

    const response = await page.goto(HOME)
    expect(response?.status()).toBe(200)
    await expect(page).toHaveTitle(/Cosmetics Compliance Audit/)
    await expect(page.getByRole('heading', { level: 1 })).toContainText('跨國化妝品法規自動稽核系統')

    for (const tab of ['tab-ingredient', 'tab-regulation', 'tab-browser', 'tab-comparison'] as TabId[]) {
      await expect(page.getByTestId(tab)).toBeVisible()
    }
    await expect(page.getByTestId('upload-section')).toBeVisible()
    await expect(page.locator('#file-upload')).toBeAttached()
    await openTab(page, 'tab-regulation')
    await openTab(page, 'tab-ingredient')

    await page.waitForLoadState('networkidle')
    expect(errors).toEqual([])
  })
})

test.describe('ingredient check', () => {
  test('upload CSV -> per-market verdict matrix', async ({ page }) => {
    const errors = trackPageErrors(page)
    await gotoIngredientCheck(page)
    const matrix = await uploadFixture(page)

    // Every fixture row appears, in CSV order, against every selected market
    const nameCells = matrix.locator('tbody tr > td:first-child')
    await expect(nameCells).toHaveText(FIXTURE_INGREDIENTS)
    await expect(matrix.getByTestId('verdict-cell')).toHaveCount(FIXTURE_INGREDIENTS.length * MARKETS.length)

    // EU column: one verdict per checker branch
    await expect(verdictCell(page, 'EU', 'Formaldehyde')).toHaveAttribute('data-status', 'banned')
    await expect(verdictCell(page, 'EU', 'Formaldehyde')).toContainText('禁用 Banned')

    await expect(verdictCell(page, 'EU', 'Salicylic Acid')).toHaveAttribute('data-status', 'restricted_compliant')
    await expect(verdictCell(page, 'EU', 'Salicylic Acid')).toContainText('Restricted-Compliant')

    // Annex VI lists 6 % (face), 2.2 % (body) and 0.5 % (other): 2 % sits inside
    // the band, so the verdict depends on the product type
    const bz3 = verdictCell(page, 'EU', 'Benzophenone-3')
    await expect(bz3).toHaveAttribute('data-status', 'insufficient_info')
    await expect(bz3).toContainText('Insufficient Info')
    await expect(bz3).toContainText('0.5%–6%')
    await expect(bz3).toContainText('verify 2% against the conditions')

    await expect(verdictCell(page, 'EU', 'Aqua')).toHaveAttribute('data-status', 'not_listed')
    await expect(verdictCell(page, 'EU', 'Aqua')).toContainText('未發現限制 No Restriction Found')
    await expect(verdictCell(page, 'EU', 'Aqua')).toContainText('This is not a pass')

    // Blank "%" cell: EU Annex V caps phenoxyethanol at 1 %, so without a
    // concentration the checker must ask for it rather than pass the row
    const blank = verdictCell(page, 'EU', 'Phenoxyethanol')
    await expect(blank).toHaveAttribute('data-status', 'insufficient_info')
    await expect(blank).toContainText('Additional information required: concentration')

    // A banned ingredient makes the market summary non_compliant
    await expect(matrix.locator('[data-testid="market-summary"][data-market="EU"]')).toHaveAttribute('data-status', 'non_compliant')

    fs.mkdirSync(path.dirname(MATRIX_SCREENSHOT), { recursive: true })
    await matrix.screenshot({ path: MATRIX_SCREENSHOT })

    expect(errors).toEqual([])
  })

  test('CSV export downloads the matrix with quoted fields', async ({ page }) => {
    const errors = trackPageErrors(page)
    await gotoIngredientCheck(page)
    await uploadFixture(page)

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByTestId('export-csv').click(),
    ])
    expect(download.suggestedFilename()).toBe('compliance-matrix.csv')

    const text = (await readDownload(download)).toString('utf8')
    const lines = text.replace(/\r/g, '').trimEnd().split('\n')
    expect(lines).toHaveLength(1 + FIXTURE_INGREDIENTS.length)

    // Every field is quoted (parseQuotedCsvLine throws otherwise)
    const rows = lines.map(parseQuotedCsvLine)
    expect(rows[0]).toEqual(['Ingredient', ...MARKETS])

    const byIngredient = new Map(rows.slice(1).map(cells => [cells[0], Object.fromEntries(MARKETS.map((m, i) => [m, cells[i + 1]]))]))
    expect([...byIngredient.keys()]).toEqual(FIXTURE_INGREDIENTS)
    expect(byIngredient.get('Formaldehyde')?.EU).toBe('banned')
    expect(byIngredient.get('Salicylic Acid')?.EU).toBe('restricted_compliant')
    expect(byIngredient.get('Benzophenone-3')?.EU).toBe('insufficient_info')
    expect(byIngredient.get('Aqua')?.EU).toBe('not_listed')
    expect(byIngredient.get('Phenoxyethanol')?.EU).toBe('insufficient_info')
    // Aqua is unlisted everywhere; every other market also gets a real verdict
    for (const market of MARKETS) {
      expect(byIngredient.get('Aqua')?.[market]).toBe('not_listed')
      expect(byIngredient.get('Formaldehyde')?.[market]).toMatch(/^(banned|restricted_compliant|non_compliant|compliant|insufficient_info)$/)
    }

    expect(errors).toEqual([])
  })

  test('PDF export downloads a PDF document', async ({ page }) => {
    const errors = trackPageErrors(page)
    await gotoIngredientCheck(page)
    await uploadFixture(page)

    // jsPDF and the embedded CJK font are loaded on demand on first click
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 45_000 }),
      page.getByTestId('export-pdf').click(),
    ])
    expect(download.suggestedFilename()).toBe('compliance-report.pdf')

    const bytes = await readDownload(download)
    expect(bytes.subarray(0, 5).toString('latin1')).toBe('%PDF-')
    expect(bytes.length).toBeGreaterThan(1_000)

    // The button is usable again once the export finished
    await expect(page.getByTestId('export-pdf')).toBeEnabled()
    await expect(page.getByTestId('export-pdf')).toHaveText('匯出 PDF Export PDF')

    expect(errors).toEqual([])
  })
})

test.describe('regulations browser', () => {
  test('shows a parsed table with records for a market', async ({ page }) => {
    const errors = trackPageErrors(page)
    await page.goto(HOME)
    await openTab(page, 'tab-browser')

    // EU is selected by default; its prohibited list is the first table
    await expect(page.getByText('EU 法規解析結果 Parsed Regulations')).toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('parsed-table-error')).toHaveCount(0)
    const table = page.getByTestId('parsed-table')
    await expect(table).toBeVisible()
    await expect(table).toHaveAttribute('data-table-type', 'prohibited')
    const euRows = table.getByTestId('parsed-record')
    await expect(euRows.first()).toBeVisible()
    expect(await euRows.count()).toBeGreaterThan(0)
    await expect(table.locator('thead')).toContainText('INCI Name')

    // The search box filters the rows shown
    await page.getByPlaceholder(/Search/).fill('formaldehyde')
    await expect(euRows.first()).toContainText(/formaldehyde/i)
    expect(await euRows.count()).toBeGreaterThan(0)

    // Switching market reloads the tables for that market
    await page.getByTestId('browser-jurisdiction-CN').click()
    await expect(page.getByText('CN 法規解析結果 Parsed Regulations')).toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('parsed-table-error')).toHaveCount(0)
    await expect(page.getByTestId('parsed-table').getByTestId('parsed-record').first()).toBeVisible()

    expect(errors).toEqual([])
  })
})

test.describe('cross-market comparison', () => {
  test('renders the comparison table across all markets', async ({ page }) => {
    const errors = trackPageErrors(page)
    await page.goto(HOME)
    await openTab(page, 'tab-comparison')

    // All five markets' tables are fetched and merged before the table renders
    await expect(page.getByText('跨市場成分比較 Cross-Market Ingredient Comparison')).toBeVisible({ timeout: 45_000 })
    const table = page.getByTestId('comparison-table')
    await expect(table).toBeVisible()
    for (const market of MARKETS) await expect(table.locator('thead')).toContainText(market)

    const count = page.getByTestId('comparison-count')
    await expect(count).not.toHaveText('0')
    const rows = table.getByTestId('comparison-row')
    await expect(rows.first()).toBeVisible()
    expect(await rows.count()).toBeGreaterThan(0)
    expect(await rows.count()).toBe(Number(await count.textContent()))

    // Narrowing to one ingredient keeps the row and shows per-market statuses
    await page.getByPlaceholder(/INCI Name, CAS No/).fill('salicylic acid')
    await expect(rows.first()).toContainText(/salicylic acid/i)
    await expect(rows.first().locator('td')).toHaveCount(2 + MARKETS.length)
    await expect(rows.first()).toContainText(/限用|禁用|允许|收录/)

    expect(errors).toEqual([])
  })
})
