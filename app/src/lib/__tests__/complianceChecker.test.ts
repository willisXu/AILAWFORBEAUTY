/**
 * Unit tests for the browser-side compliance checker.
 *
 * Run with `npm test` (tsc -p tsconfig.test.json, then node --test). global.fetch
 * is replaced with a reader for the real data files in the repository
 * (data/rules/<J>/latest.json, data/parsed/<J>/<table>_latest.json) plus a
 * synthetic jurisdiction "SYNTH" that exercises every decision branch with
 * fixed records, so the assertions do not depend on exact record counts.
 */

import { after, before, describe, mock, test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

import { BASE_PATH } from '../basePath'
import {
  checkFormulation,
  checkIngredient,
  normalizeCas,
  normalizeInciName,
  preloadRules,
} from '../complianceChecker'

const REAL_JURISDICTIONS = ['EU', 'JP', 'CN', 'CA', 'ASEAN']
const FILES_PER_JURISDICTION = 6 // rules/latest.json + 5 parsed tables

function findRepoRoot(): string {
  let dir = process.cwd()
  for (let i = 0; i < 8; i++) {
    if (fs.existsSync(path.join(dir, 'data', 'rules'))) return dir
    const parent = path.dirname(dir)
    if (parent === dir) break
    dir = parent
  }
  throw new Error(`repository root (containing data/rules) not found above ${process.cwd()}`)
}

const repoRoot = findRepoRoot()

// ---------------------------------------------------------------------------
// Synthetic jurisdiction: one record per decision branch
// ---------------------------------------------------------------------------
const SYNTH_FILES: Record<string, unknown> = {
  '/data/rules/SYNTH/latest.json': {
    clauses: [
      // restricted, numeric limit and product type restriction
      {
        id: 'synth-r1', ingredient_ref: 'Limitol', inci: 'Limitol', cas: '1000-00-6',
        category: 'restricted', conditions: { max_pct: 2, product_type: ['rinse-off'] },
        notes: 'Rinse-off products only', warnings: '', source_ref: 'SYNTH Annex III/1',
      },
      // banned clause whose CAS has stray whitespace
      {
        id: 'synth-b1', ingredient_ref: 'Nastyol', inci: 'Nastyol', cas: ' 2000-00-2 ',
        category: 'banned', conditions: {}, source_ref: 'SYNTH Annex II/1',
      },
      // header row that leaked into the data
      { id: 'synth-h1', ingredient_ref: 'Ingredient', inci: 'Ingredient', cas: '', category: 'banned', conditions: {} },
      // listed both banned and restricted: banned must win
      {
        id: 'synth-r2', ingredient_ref: 'Nastyol', inci: 'Nastyol', cas: '',
        category: 'restricted', conditions: { max_pct: 1 }, source_ref: 'SYNTH Annex III/2',
      },
    ],
  },
  '/data/parsed/SYNTH/prohibited_latest.json': {
    records: [
      { INCI_Name: 'INCI Name', CAS_No: '', Status: 'PROHIBITED', Table_Type: 'prohibited' },
      { INCI_Name: 'Ghostol', CAS_No: '3000-00-9', Status: 'NOT_SPECIFIED', Table_Type: 'prohibited' },
    ],
  },
  '/data/parsed/SYNTH/restricted_latest.json': {
    records: [
      {
        INCI_Name: 'Vagueol', CAS_No: '4000-00-5', Status: 'RESTRICTED', Table_Type: 'restricted',
        Conditions: 'See source for conditions', Legal_Basis: 'SYNTH Annex III/3',
      },
      {
        INCI_Name: 'Commaol', CAS_No: '', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: '0,5', Legal_Basis: 'SYNTH Annex III/4',
      },
    ],
  },
  '/data/parsed/SYNTH/preservatives_latest.json': {
    records: [
      {
        INCI_Name: 'Keepol', CAS_No: '5000-00-1', Status: 'ALLOWED', Table_Type: 'preservatives',
        Legal_Basis: 'SYNTH Annex V/1',
      },
      {
        INCI_Name: 'Boundol', CAS_No: '6000-00-8', Status: 'ALLOWED', Table_Type: 'preservatives',
        Max_Conc_Percent: 0.5, Legal_Basis: 'SYNTH Annex V/2',
      },
    ],
  },
  '/data/parsed/SYNTH/uv_filters_latest.json': { records: [] },
  // colorants file deliberately missing: a partial load must still work
}

// ---------------------------------------------------------------------------
// fetch mock: repository files + synthetic jurisdiction
// ---------------------------------------------------------------------------
const fetched: string[] = []

function jsonResponse(payload: unknown) {
  return { ok: true, status: 200, json: async () => payload }
}

const fetchMock = async (input: unknown) => {
  const url = String(input)
  fetched.push(url)
  const rel = url.startsWith(BASE_PATH) ? url.slice(BASE_PATH.length) : url
  if (rel in SYNTH_FILES) return jsonResponse(SYNTH_FILES[rel])
  const file = path.join(repoRoot, rel)
  if (!fs.existsSync(file)) return { ok: false, status: 404, json: async () => ({}) }
  return jsonResponse(JSON.parse(fs.readFileSync(file, 'utf8')))
}

function fetchesFor(jurisdiction: string): string[] {
  return fetched.filter(url => url.includes(`/${jurisdiction}/`))
}

const PRODUCT = { product_type: 'leave-on' }

before(async () => {
  ;(globalThis as any).fetch = fetchMock
  // the checker warns about every missing file; keep test output readable
  mock.method(console, 'warn', () => {})
  await preloadRules([...REAL_JURISDICTIONS, 'SYNTH'])
})

after(() => {
  mock.restoreAll()
})

// ---------------------------------------------------------------------------
describe('normalisation helpers', () => {
  test('normalizeInciName lower-cases, trims and collapses whitespace', () => {
    assert.equal(normalizeInciName('  Salicylic   ACID \n'), 'salicylic acid')
    assert.equal(normalizeInciName(''), '')
    assert.equal(normalizeInciName(undefined as unknown as string), '')
  })

  test('normalizeCas accepts only well-formed CAS numbers', () => {
    assert.equal(normalizeCas(' 123-31-9 '), '123-31-9')
    assert.equal(normalizeCas('50-00-0'), '50-00-0')
    assert.equal(normalizeCas('12345678-00-0'), '')
    assert.equal(normalizeCas('not a cas'), '')
    assert.equal(normalizeCas(null), '')
    assert.equal(normalizeCas(undefined), '')
  })
})

// ---------------------------------------------------------------------------
describe('loading', () => {
  test('every file is fetched below the base path', () => {
    assert.ok(fetched.length > 0)
    for (const url of fetched) assert.ok(url.startsWith(`${BASE_PATH}/data/`), url)
  })

  test('one fetch per (jurisdiction, file) even after many checks', async () => {
    await checkFormulation([{ name: 'Glycerin', concentration: 5 }], REAL_JURISDICTIONS, PRODUCT)
    await checkFormulation([{ name: 'Formaldehyde' }], REAL_JURISDICTIONS, PRODUCT)
    for (const jurisdiction of [...REAL_JURISDICTIONS, 'SYNTH']) {
      const urls = fetchesFor(jurisdiction)
      assert.equal(urls.length, FILES_PER_JURISDICTION, `${jurisdiction}: ${urls.join(', ')}`)
      assert.equal(new Set(urls).size, FILES_PER_JURISDICTION, `${jurisdiction} fetched a file twice`)
    }
  })

  test('a jurisdiction with some missing files still loads (SYNTH lacks colorants)', async () => {
    const result = await checkIngredient({ name: 'Nastyol' }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'banned')
  })
})

// ---------------------------------------------------------------------------
describe('synthetic jurisdiction: decision branches', () => {
  test('banned by CAS only, with whitespace in both the record and the input', async () => {
    const result = await checkIngredient({ name: 'Trade name nobody lists', cas_no: ' 2000-00-2' }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'banned')
    assert.equal(result.matched_clauses.length, 1)
    assert.equal(result.matched_clauses[0].category, 'banned')
    assert.match(result.rationale, /SYNTH Annex II\/1/)
  })

  test('banned takes precedence over a restricted listing of the same name', async () => {
    const result = await checkIngredient({ name: 'nastyol', concentration: 0.1 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'banned')
  })

  test('header-like names are not rules', async () => {
    for (const name of ['Ingredient', 'INCI Name', 'inci name']) {
      const result = await checkIngredient({ name }, 'SYNTH', PRODUCT)
      assert.equal(result.status, 'compliant', name)
      assert.equal(result.matched_clauses.length, 0, name)
    }
  })

  test('NOT_SPECIFIED records are ignored', async () => {
    const result = await checkIngredient({ name: 'Ghostol', cas_no: '3000-00-9' }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'compliant')
    assert.equal(result.matched_clauses.length, 0)
  })

  test('restricted with numeric limit: within limit, over limit, unknown concentration', async () => {
    const rinse = { product_type: 'rinse-off' }
    const within = await checkIngredient({ name: 'Limitol', concentration: 2 }, 'SYNTH', rinse)
    assert.equal(within.status, 'restricted_compliant')
    assert.ok(within.warnings?.includes('Rinse-off products only'))

    const over = await checkIngredient({ name: 'Limitol', concentration: 2.5 }, 'SYNTH', rinse)
    assert.equal(over.status, 'non_compliant')
    assert.match(over.rationale, /2\.5%/)

    const unknown = await checkIngredient({ name: 'Limitol' }, 'SYNTH', rinse)
    assert.equal(unknown.status, 'insufficient_info')
    assert.deepEqual(unknown.required_fields, ['concentration'])
  })

  test('product type restrictions', async () => {
    const wrongType = await checkIngredient({ name: 'Limitol', concentration: 1 }, 'SYNTH', { product_type: 'leave-on' })
    assert.equal(wrongType.status, 'non_compliant')
    assert.match(wrongType.rationale, /Product type not allowed/)

    const noType = await checkIngredient({ name: 'Limitol', concentration: 1 }, 'SYNTH', {})
    assert.equal(noType.status, 'insufficient_info')
    assert.deepEqual(noType.required_fields, ['product_type'])
  })

  test('restricted listing without a numeric limit asks for manual verification', async () => {
    const result = await checkIngredient({ name: 'Vagueol', concentration: 1 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'insufficient_info')
    assert.deepEqual(result.required_fields, ['verify_restriction_conditions'])
    assert.match(result.rationale, /SYNTH Annex III\/3/)
  })

  test('a decimal-comma limit string is parsed as a number', async () => {
    const ok = await checkIngredient({ name: 'Commaol', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(ok.status, 'restricted_compliant')
    const over = await checkIngredient({ name: 'Commaol', concentration: 0.6 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('permitted-list match without a limit -> insufficient_info (verify_allowed_conditions)', async () => {
    const result = await checkIngredient({ name: 'Keepol', concentration: 0.1 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'insufficient_info')
    assert.deepEqual(result.required_fields, ['verify_allowed_conditions'])
    assert.match(result.rationale, /preservative/)
  })

  test('permitted-list match with a limit: compliant, over limit, unknown concentration', async () => {
    const ok = await checkIngredient({ name: 'Boundol', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(ok.status, 'compliant')

    const over = await checkIngredient({ name: 'boundol', cas_no: '6000-00-8', concentration: 0.51 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')

    const unknown = await checkIngredient({ cas_no: '6000-00-8', name: 'Something else entirely' }, 'SYNTH', PRODUCT)
    assert.equal(unknown.status, 'insufficient_info')
    assert.deepEqual(unknown.required_fields, ['concentration'])
  })

  test('unknown ingredient -> compliant with no matched clauses', async () => {
    const result = await checkIngredient({ name: 'Aqua', cas_no: '7732-18-5', concentration: 80 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'compliant')
    assert.equal(result.matched_clauses.length, 0)
  })
})

// ---------------------------------------------------------------------------
describe('real data files', () => {
  test('EU hydroquinone is banned via CAS 123-31-9 alone', async () => {
    const result = await checkIngredient({ name: 'Unknown bleaching agent', cas_no: '123-31-9', concentration: 1 }, 'EU', PRODUCT)
    assert.equal(result.status, 'banned')
  })

  test('whitespace and case are normalised before matching ("  formaldehyde  ")', async () => {
    const result = await checkIngredient({ name: '  formaldehyde  ' }, 'EU', PRODUCT)
    assert.equal(result.status, 'banned')
  })

  test('EU salicylic acid: 2% -> restricted_compliant, 5% -> non_compliant, unknown -> concentration required', async () => {
    const ok = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7', concentration: 2 }, 'EU', PRODUCT)
    assert.equal(ok.status, 'restricted_compliant')

    const over = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7', concentration: 5 }, 'EU', PRODUCT)
    assert.equal(over.status, 'non_compliant')

    const unknown = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7' }, 'EU', PRODUCT)
    assert.equal(unknown.status, 'insufficient_info')
    assert.ok(unknown.required_fields?.includes('concentration'))
  })

  test('header-like name "Ingredient" is filtered in every jurisdiction', async () => {
    const results = await checkFormulation([{ name: 'Ingredient' }], REAL_JURISDICTIONS, PRODUCT)
    for (const jurisdiction of REAL_JURISDICTIONS) {
      const result = results[jurisdiction].ingredient_results[0]
      assert.equal(result.status, 'compliant', jurisdiction)
      assert.equal(result.matched_clauses.length, 0, jurisdiction)
    }
  })

  test('every real jurisdiction knows at least one banned substance', async () => {
    const results = await checkFormulation(
      [{ name: 'Mercury', cas_no: '7439-97-6' }, { name: 'Lead', cas_no: '7439-92-1' }, { name: 'Formaldehyde', cas_no: '50-00-0' }],
      REAL_JURISDICTIONS,
      PRODUCT
    )
    for (const jurisdiction of REAL_JURISDICTIONS) {
      const statuses = results[jurisdiction].ingredient_results.map((r: any) => r.status)
      assert.ok(statuses.includes('banned'), `${jurisdiction}: ${statuses.join(', ')}`)
    }
  })
})

// ---------------------------------------------------------------------------
describe('checkFormulation', () => {
  test('summarises per jurisdiction and keeps ingredient order', async () => {
    const ingredients = [
      { name: 'Aqua', cas_no: '7732-18-5', concentration: 80 },
      { name: 'Limitol', concentration: 1 },
    ]
    const results = await checkFormulation(ingredients, ['SYNTH'], { product_type: 'rinse-off' })
    const synth = results.SYNTH
    assert.equal(synth.total_ingredients, 2)
    assert.equal(synth.overall_status, 'restricted_compliant')
    assert.deepEqual(synth.ingredient_results.map((r: any) => r.ingredient_name), ['Aqua', 'Limitol'])
    assert.equal(synth.ingredient_results[1].jurisdiction, 'SYNTH')
  })

  test('banned anywhere -> overall non_compliant; insufficient_info ranks below restricted', async () => {
    const banned = await checkFormulation([{ name: 'Nastyol' }, { name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(banned.SYNTH.overall_status, 'non_compliant')

    const unsure = await checkFormulation([{ name: 'Keepol', concentration: 0.1 }, { name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(unsure.SYNTH.overall_status, 'insufficient_info')

    const clean = await checkFormulation([{ name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(clean.SYNTH.overall_status, 'compliant')
  })

  test('an unloadable jurisdiction is reported, not skipped, and others still evaluate', async () => {
    const results = await checkFormulation(
      [{ name: 'Formaldehyde', cas_no: '50-00-0' }, { name: 'Aqua' }],
      ['XX', 'EU'],
      PRODUCT
    )
    assert.equal(results.XX.overall_status, 'insufficient_info')
    assert.equal(results.XX.total_ingredients, 2)
    assert.equal(typeof results.XX.load_error, 'string')
    assert.ok(results.XX.load_error.length > 0)
    for (const result of results.XX.ingredient_results) {
      assert.equal(result.status, 'insufficient_info')
      assert.deepEqual(result.required_fields, ['rules_data'])
      assert.match(result.rationale, /could not be loaded/)
    }
    assert.equal(results.EU.ingredient_results[0].status, 'banned')
    assert.equal(results.EU.load_error, undefined)
  })

  test('1,000 ingredients x 5 jurisdictions in under 5 seconds', async () => {
    const many = Array.from({ length: 1000 }, (_, i) => ({
      name: i % 3 === 0 ? 'Formaldehyde' : `Ingredient ${i}`,
      cas_no: i % 5 === 0 ? '123-31-9' : '',
      concentration: 1,
    }))
    const started = Date.now()
    const results = await checkFormulation(many, REAL_JURISDICTIONS, PRODUCT)
    const elapsed = Date.now() - started
    assert.ok(elapsed < 5000, `took ${elapsed}ms`)
    assert.equal(results.EU.ingredient_results.length, 1000)
    const bannedInEU = results.EU.ingredient_results.filter((r: any) => r.status === 'banned').length
    assert.ok(bannedInEU >= 334, `expected every formaldehyde row banned in EU, got ${bannedInEU}`)
  })
})
