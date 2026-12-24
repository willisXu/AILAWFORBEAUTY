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
import { isPrintable } from '../pdfFont'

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
      // restricted, numeric limit and product type restriction; a legacy clause may carry aliases too
      {
        id: 'synth-r1', ingredient_ref: 'Limitol', inci: 'Limitol', cas: '1000-00-6',
        category: 'restricted', conditions: { max_pct: 2, product_type: ['rinse-off'] },
        notes: 'Rinse-off products only', warnings: '', source_ref: 'SYNTH Annex III/1',
        aliases: ['Limitol Trade Name'],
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
      // legacy clause without a limit for a substance whose parsed row carries one
      {
        id: 'synth-r3', ingredient_ref: 'Shadowol', inci: 'Shadowol', cas: '9000-00-3',
        category: 'restricted', conditions: {}, notes: 'Legacy note', warnings: '', source_ref: 'SYNTH legacy III/7',
      },
      // legacy clause with a stale, higher limit than the regenerated row
      {
        id: 'synth-u1', ingredient_ref: 'Staleol', inci: 'Staleol', cas: '9100-00-2',
        category: 'uv_filter', conditions: { max_pct: 10 }, source_ref: 'SYNTH legacy VI/1',
      },
      // legacy clause (no CAS) carrying the product-type list the parsed row lacks
      {
        id: 'synth-r4', ingredient_ref: 'Typeol', inci: 'Typeol', cas: '',
        category: 'restricted', conditions: { max_pct: 1, product_type: ['rinse-off'] }, source_ref: 'SYNTH legacy III/8',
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
        // not an array: must be ignored, never indexed
        Aliases: 'Commaol Stringalias',
      },
      // no CAS; the source row lists several names, carried as Aliases. The header word,
      // the two-letter entry and the non-string entries must be ignored.
      {
        INCI_Name: 'Aliasol; Sodium Aliasolate', CAS_No: '', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: 1, Legal_Basis: 'SYNTH Annex III/6',
        Aliases: ['Aliasol', 'Sodium Aliasolate', 'Ingredient', 'AL', 42, null, { name: 'Objectol' }],
      },
      // limit differs per product type: ceiling 3 % (rinse-off), floor 0.5 % (leave-on)
      {
        INCI_Name: 'Bandol', CAS_No: '7000-00-4', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: 3, Min_Conc_Percent: 0.5,
        Conditions: 'Maximum concentration: a) rinse-off 3 % b) leave-on 0.5 %', Legal_Basis: 'SYNTH Annex III/5',
      },
      // regenerated rows that a legacy clause of the same substance must not hide
      {
        INCI_Name: 'Shadowol', CAS_No: '9000-00-3', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: 2, Legal_Basis: 'SYNTH Annex III/7',
      },
      {
        INCI_Name: 'Typeol', CAS_No: '', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: 3, Min_Conc_Percent: 0.5, Conditions: 'a) rinse-off 3 % b) leave-on 0.5 %',
        Legal_Basis: 'SYNTH Annex III/8',
      },
      // listed in two tables (also a preservative row with a stricter limit)
      {
        INCI_Name: 'Dualol', CAS_No: '9200-00-1', Status: 'RESTRICTED', Table_Type: 'restricted',
        Max_Conc_Percent: 2, Legal_Basis: 'SYNTH Annex III/9',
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
      // the same rule listed twice (same category, name and CAS): deduplicated, but the
      // alias only the copy carries must still find the kept clause
      {
        INCI_Name: 'Boundol', CAS_No: '6000-00-8', Status: 'ALLOWED', Table_Type: 'preservatives',
        Max_Conc_Percent: 0.5, Legal_Basis: 'SYNTH Annex V/2 (duplicate)', Aliases: ['Boundol Copy Alias'],
      },
      // ceiling 2.5 % (rinse-off) / floor 0.5 % (leave-on)
      {
        INCI_Name: 'Rangeol', CAS_No: '8000-00-0', Status: 'ALLOWED', Table_Type: 'preservatives',
        Max_Conc_Percent: 2.5, Min_Conc_Percent: 0.5, Legal_Basis: 'SYNTH Annex V/3',
      },
      // a floor that is not below the ceiling carries no information and must be ignored
      {
        INCI_Name: 'Flatol', CAS_No: '', Status: 'ALLOWED', Table_Type: 'preservatives',
        Max_Conc_Percent: 1, Min_Conc_Percent: 1, Legal_Basis: 'SYNTH Annex V/4',
      },
      {
        INCI_Name: 'Dualol', CAS_No: '9200-00-1', Status: 'ALLOWED', Table_Type: 'preservatives',
        Max_Conc_Percent: 1, Legal_Basis: 'SYNTH Annex V/5',
      },
    ],
  },
  '/data/parsed/SYNTH/uv_filters_latest.json': {
    records: [
      {
        INCI_Name: 'Staleol', CAS_No: '9100-00-2', Status: 'ALLOWED', Table_Type: 'uv_filters',
        Max_Conc_Percent: 7.34, Legal_Basis: 'SYNTH Annex VI/1',
      },
    ],
  },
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
      assert.equal(result.status, 'not_listed', name)
      assert.equal(result.matched_clauses.length, 0, name)
    }
  })

  test('NOT_SPECIFIED records are ignored', async () => {
    const result = await checkIngredient({ name: 'Ghostol', cas_no: '3000-00-9' }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'not_listed')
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

  test('unknown ingredient -> not_listed with no matched clauses', async () => {
    const result = await checkIngredient({ name: 'Aqua', cas_no: '7732-18-5', concentration: 80 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'not_listed')
    assert.equal(result.matched_clauses.length, 0)
  })

  test('restricted limit that differs per product type: floor passes, ceiling fails, in between -> verify', async () => {
    const low = await checkIngredient({ name: 'Bandol', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(low.status, 'restricted_compliant')

    const between = await checkIngredient({ name: 'bandol', cas_no: '7000-00-4', concentration: 1 }, 'SYNTH', PRODUCT)
    assert.equal(between.status, 'insufficient_info')
    assert.deepEqual(between.required_fields, ['verify_product_type_limit'])
    assert.match(between.rationale, /0\.5%–3%/)
    assert.match(between.rationale, /SYNTH Annex III\/5/)
    assert.ok(between.warnings?.some(w => /leave-on 0\.5 %/.test(w)), 'the per-type conditions are surfaced')

    const over = await checkIngredient({ name: 'Bandol', concentration: 3.5 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('permitted-list limit that differs per product type', async () => {
    const low = await checkIngredient({ name: 'Rangeol', concentration: 0.4 }, 'SYNTH', PRODUCT)
    assert.equal(low.status, 'compliant')

    const between = await checkIngredient({ name: 'Rangeol', concentration: 2 }, 'SYNTH', PRODUCT)
    assert.equal(between.status, 'insufficient_info')
    assert.deepEqual(between.required_fields, ['verify_product_type_limit'])
    assert.match(between.rationale, /0\.5%–2\.5%/)

    const over = await checkIngredient({ name: 'Rangeol', concentration: 2.6 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('a floor equal to the ceiling does not create a verification band', async () => {
    const ok = await checkIngredient({ name: 'Flatol', concentration: 0.9 }, 'SYNTH', PRODUCT)
    assert.equal(ok.status, 'compliant')
    const over = await checkIngredient({ name: 'Flatol', concentration: 1.1 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })
})

// ---------------------------------------------------------------------------
describe('aliases', () => {
  test('a match through an alias is the same match as through the INCI name', async () => {
    const byName = await checkIngredient({ name: 'Aliasol; Sodium Aliasolate', concentration: 0.5 }, 'SYNTH', PRODUCT)
    const byAlias = await checkIngredient({ name: 'sodium  aliasolate', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(byName.status, 'restricted_compliant')
    assert.equal(byAlias.status, 'restricted_compliant')
    assert.deepEqual(byAlias.matched_clauses, byName.matched_clauses)
    assert.equal(byAlias.matched_clauses[0].id, byName.matched_clauses[0].id)
    assert.deepEqual(byAlias.matched_clauses[0].aliases, ['Aliasol', 'Sodium Aliasolate', 'Ingredient', 'AL'])

    const over = await checkIngredient({ name: 'Aliasol', concentration: 1.5 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
    assert.match(over.rationale, /SYNTH Annex III\/6/)
  })

  test('an alias equal to a header word is not indexed', async () => {
    const result = await checkIngredient({ name: 'Ingredient', concentration: 5 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'not_listed')
    assert.equal(result.matched_clauses.length, 0)
  })

  test('an alias shorter than three characters is not indexed', async () => {
    const result = await checkIngredient({ name: 'AL', concentration: 5 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'not_listed')
    assert.equal(result.matched_clauses.length, 0)
  })

  test('an Aliases field that is not an array of strings is ignored', async () => {
    const result = await checkIngredient({ name: 'Commaol Stringalias', concentration: 5 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'not_listed')
    assert.equal(result.matched_clauses.length, 0)
    const object = await checkIngredient({ name: 'Objectol', concentration: 5 }, 'SYNTH', PRODUCT)
    assert.equal(object.matched_clauses.length, 0)
  })

  test('a duplicate record is dropped but its aliases are merged into the kept clause', async () => {
    const byName = await checkIngredient({ name: 'Boundol', concentration: 0.5 }, 'SYNTH', PRODUCT)
    const byCopyAlias = await checkIngredient({ name: 'Boundol Copy Alias', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(byCopyAlias.status, 'compliant')
    assert.equal(byName.matched_clauses.length, 1, 'the duplicate does not produce a second clause')
    assert.deepEqual(byCopyAlias.matched_clauses, byName.matched_clauses)
    assert.equal(byName.matched_clauses[0].source_ref, 'SYNTH Annex V/2', 'the first copy is the one kept')
    assert.ok(byName.matched_clauses[0].aliases.includes('Boundol Copy Alias'))
  })

  test('legacy rule clauses may carry aliases as well', async () => {
    const result = await checkIngredient({ name: 'Limitol Trade Name', concentration: 2.5 }, 'SYNTH', { product_type: 'rinse-off' })
    assert.equal(result.status, 'non_compliant')
    assert.equal(result.matched_clauses[0].id, 'synth-r1')
  })

  test('CN "Phenoxyethanol" (INCI column name, no CAS): 0.5% compliant, 1.5% exceeds the 1.0% limit', async () => {
    const ok = await checkIngredient({ name: 'Phenoxyethanol', concentration: 0.5 }, 'CN', PRODUCT)
    assert.equal(ok.status, 'compliant')
    assert.equal(ok.matched_clauses[0].inci, '2-Phenoxyethanol', 'matched through the alias of the 2-Phenoxyethanol row')
    assert.ok(ok.matched_clauses[0].aliases.includes('Phenoxyethanol'))

    const over = await checkIngredient({ name: 'Phenoxyethanol', concentration: 1.5 }, 'CN', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('EU "Sodium Benzoate" name-only at 0.3% -> compliant via the "BENZOIC ACID; SODIUM BENZOATE" Annex V row', async () => {
    const result = await checkIngredient({ name: 'Sodium Benzoate', concentration: 0.3 }, 'EU', PRODUCT)
    assert.equal(result.status, 'compliant')
    assert.ok(result.matched_clauses.length > 0, 'the row is found without a CAS number')
    assert.ok(
      result.matched_clauses.every(c => normalizeInciName(c.inci) !== 'sodium benzoate'),
      'no row is named exactly "Sodium Benzoate": every match came through an alias'
    )
    assert.ok(result.matched_clauses.some(c => c.inci === 'BENZOIC ACID; SODIUM BENZOATE'))
  })

  test('ASEAN "Isopropylparaben" name-only -> banned via the Annex II parabens row Synonyms', async () => {
    const result = await checkIngredient({ name: 'Isopropylparaben' }, 'ASEAN', PRODUCT)
    assert.equal(result.status, 'banned')
    assert.notEqual(normalizeInciName(result.matched_clauses[0].inci), 'isopropylparaben')
    assert.ok(result.matched_clauses[0].aliases.includes('Isopropylparaben'))
  })

  test('EU "DDT" name-only -> banned via "Clofenotane (INN); DDT (ISO)"', async () => {
    const result = await checkIngredient({ name: 'DDT' }, 'EU', PRODUCT)
    assert.equal(result.status, 'banned')
    assert.ok(result.matched_clauses[0].aliases.includes('DDT'))
  })

  test('every Aliases array in data/parsed is well formed', () => {
    const dir = path.join(repoRoot, 'data', 'parsed')
    const problems: string[] = []
    let withAliases = 0
    for (const jurisdiction of REAL_JURISDICTIONS) {
      for (const table of ['prohibited', 'restricted', 'preservatives', 'uv_filters', 'colorants']) {
        const file = path.join(dir, jurisdiction, `${table}_latest.json`)
        if (!fs.existsSync(file)) continue
        for (const record of JSON.parse(fs.readFileSync(file, 'utf8')).records || []) {
          if (!('Aliases' in record)) continue
          const where = `${jurisdiction}/${table} ${record.INCI_Name}`
          if (!Array.isArray(record.Aliases) || record.Aliases.length === 0) {
            problems.push(`${where}: Aliases must be a non-empty array`)
            continue
          }
          withAliases++
          if (record.Aliases.length > 20) problems.push(`${where}: more than 20 aliases`)
          const seen = new Set<string>([normalizeInciName(record.INCI_Name)])
          for (const alias of record.Aliases) {
            const key = normalizeInciName(alias)
            if (typeof alias !== 'string' || alias !== alias.trim() || /\s{2}|\n/.test(alias)) problems.push(`${where}: bad whitespace in ${JSON.stringify(alias)}`)
            if (key.length < 3 || /^[\d\s.,:;/()[\]-]*$/.test(key)) problems.push(`${where}: fragment ${JSON.stringify(alias)}`)
            if (seen.has(key)) problems.push(`${where}: duplicate or INCI_Name ${JSON.stringify(alias)}`)
            seen.add(key)
          }
        }
      }
    }
    assert.deepEqual(problems, [])
    assert.ok(withAliases > 1000, `expected aliases on many records, found ${withAliases}`)
  })
})

// ---------------------------------------------------------------------------
describe('legacy clauses and parsed rows', () => {
  test('a legacy clause without a limit does not hide the parsed row that carries one', async () => {
    const result = await checkIngredient({ name: 'Shadowol', cas_no: '9000-00-3', concentration: 1 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'restricted_compliant')
    assert.ok(result.matched_clauses.some(c => c.source === 'parsed'))
    assert.ok(result.warnings?.includes('Legacy note'), 'the legacy note is carried over')

    const over = await checkIngredient({ name: 'Shadowol', concentration: 2.5 }, 'SYNTH', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('a stale legacy limit yields to the regenerated row', async () => {
    const result = await checkIngredient({ name: 'Staleol', cas_no: '9100-00-2', concentration: 9 }, 'SYNTH', PRODUCT)
    assert.equal(result.status, 'non_compliant')
    assert.match(result.rationale, /7\.34%/)
  })

  test('a legacy product-type list is kept on the parsed row matched by name', async () => {
    const wrongType = await checkIngredient({ name: 'Typeol', concentration: 0.3 }, 'SYNTH', { product_type: 'leave-on' })
    assert.equal(wrongType.status, 'non_compliant')
    assert.match(wrongType.rationale, /Product type not allowed/)

    const band = await checkIngredient({ name: 'Typeol', concentration: 2 }, 'SYNTH', { product_type: 'rinse-off' })
    assert.equal(band.status, 'insufficient_info')
    assert.deepEqual(band.required_fields, ['verify_product_type_limit'])
  })

  test('listed in two tables: both rows are reported; exceeding only one depends on the function', async () => {
    // restricted row 2 % (general use) and preservative row 1 % (as a preservative)
    const oneExceeded = await checkIngredient({ name: 'Dualol', cas_no: '9200-00-1', concentration: 1.5 }, 'SYNTH', PRODUCT)
    assert.equal(oneExceeded.status, 'insufficient_info')
    assert.ok(oneExceeded.required_fields?.includes('verify_function_limit'))
    assert.deepEqual(oneExceeded.matched_clauses.map(c => c.category).sort(), ['preservative', 'restricted'])
    assert.match(oneExceeded.rationale, /SYNTH Annex V\/5/)

    const bothExceeded = await checkIngredient({ name: 'Dualol', concentration: 2.5 }, 'SYNTH', PRODUCT)
    assert.equal(bothExceeded.status, 'non_compliant')

    const ok = await checkIngredient({ name: 'Dualol', concentration: 0.5 }, 'SYNTH', PRODUCT)
    assert.equal(ok.status, 'restricted_compliant')
    assert.equal(ok.matched_clauses.length, 2)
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

  test('EU salicylic acid (Annex III: 3 % / 2 % / 0.5 % by product type): 0.5% ok, 2% verify, 5% over, unknown -> concentration required', async () => {
    const ok = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7', concentration: 0.5 }, 'EU', PRODUCT)
    assert.equal(ok.status, 'restricted_compliant')

    // the legacy single-limit clause is folded into the regenerated row, so the band is
    // reachable; the Annex V entry (0.5 % as a preservative) makes the verdict function-dependent
    const between = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7', concentration: 2 }, 'EU', PRODUCT)
    assert.equal(between.status, 'insufficient_info')
    assert.ok(between.required_fields?.includes('verify_product_type_limit'))
    assert.ok(between.matched_clauses.some(c => c.source === 'parsed' && c.category === 'restricted'))

    const over = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7', concentration: 5 }, 'EU', PRODUCT)
    assert.equal(over.status, 'non_compliant')

    const unknown = await checkIngredient({ name: 'Salicylic Acid', cas_no: '69-72-7' }, 'EU', PRODUCT)
    assert.equal(unknown.status, 'insufficient_info')
    assert.ok(unknown.required_fields?.includes('concentration'))
  })

  test('EU benzophenone-3 (Annex VI: 6 % face, 2.2 % body, 0.5 % other): 0.3% ok, 2% verify, 7% over', async () => {
    const low = await checkIngredient({ name: 'Benzophenone-3', cas_no: '131-57-7', concentration: 0.3 }, 'EU', PRODUCT)
    assert.equal(low.status, 'compliant')

    const between = await checkIngredient({ name: 'Benzophenone-3', cas_no: '131-57-7', concentration: 2 }, 'EU', PRODUCT)
    assert.equal(between.status, 'insufficient_info')
    assert.deepEqual(between.required_fields, ['verify_product_type_limit'])
    assert.match(between.rationale, /0\.5%–6%/)

    const over = await checkIngredient({ name: 'Benzophenone-3', cas_no: '131-57-7', concentration: 7 }, 'EU', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('EU benzoic acid (Annex V: 2.5 % rinse-off, 1.7 % oral, 0.5 % leave-on): 0.3% ok, 2% verify, 3% over', async () => {
    // The legacy rules clause and the parsed Annex V row both carry the ceiling and the floor
    const low = await checkIngredient({ name: 'Benzoic Acid', cas_no: '65-85-0', concentration: 0.3 }, 'EU', PRODUCT)
    assert.equal(low.status, 'compliant')
    const between = await checkIngredient({ name: 'Benzoic Acid', cas_no: '65-85-0', concentration: 2 }, 'EU', PRODUCT)
    assert.equal(between.status, 'insufficient_info')
    assert.deepEqual(between.required_fields, ['verify_product_type_limit'])
    const over = await checkIngredient({ name: 'Benzoic Acid', cas_no: '65-85-0', concentration: 3 }, 'EU', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('CN 2-phenoxyethanol 0.5% is within the STSC 1.0% preservative limit; 1.5% exceeds it', async () => {
    const ok = await checkIngredient({ name: '2-Phenoxyethanol', cas_no: '122-99-6', concentration: 0.5 }, 'CN', PRODUCT)
    assert.equal(ok.status, 'compliant')
    const over = await checkIngredient({ name: '2-Phenoxyethanol', cas_no: '122-99-6', concentration: 1.5 }, 'CN', PRODUCT)
    assert.equal(over.status, 'non_compliant')
  })

  test('header-like name "Ingredient" is filtered in every jurisdiction', async () => {
    const results = await checkFormulation([{ name: 'Ingredient' }], REAL_JURISDICTIONS, PRODUCT)
    for (const jurisdiction of REAL_JURISDICTIONS) {
      const result = results[jurisdiction].ingredient_results[0]
      assert.equal(result.status, 'not_listed', jurisdiction)
      assert.equal(result.matched_clauses.length, 0, jurisdiction)
    }
  })

  test('a name no list mentions is not_listed in every jurisdiction, never compliant', async () => {
    const results = await checkFormulation([{ name: 'Foobarium xyz', concentration: 1 }], REAL_JURISDICTIONS, PRODUCT)
    for (const jurisdiction of REAL_JURISDICTIONS) {
      const result = results[jurisdiction].ingredient_results[0]
      assert.equal(result.status, 'not_listed', jurisdiction)
      assert.match(result.rationale, /not a pass/, jurisdiction)
      assert.equal(results[jurisdiction].overall_status, 'not_listed', jurisdiction)
    }
    // China's inventory of used ingredients is a separate requirement
    assert.match(results.CN.ingredient_results[0].rationale, /IECIC/)
    assert.doesNotMatch(results.EU.ingredient_results[0].rationale, /IECIC/)
  })

  test('CN bans substances whose common name is only printed in brackets', async () => {
    for (const name of ['Hydroquinone', 'RETINOIC ACID', 'Isobutylparaben', 'Benzylparaben', 'Catechol', 'Musk Ambrette']) {
      const result = await checkIngredient({ name, concentration: 1 }, 'CN', PRODUCT)
      assert.equal(result.status, 'banned', name)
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
// The PDF export embeds a Noto Sans TC subset (src/lib/fonts/notoSansTC.ts). Every
// string that reaches the PDF from the data or the checker must have glyphs in it,
// otherwise it prints as □. Fails when a data update introduces a new character:
// rerun app/tools/build-pdf-font.py.
describe('PDF font subset covers the data and the checker output', () => {
  function jsonFiles(dir: string, pattern: RegExp): string[] {
    if (!fs.existsSync(dir)) return []
    const out: string[] = []
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name)
      if (entry.isDirectory()) out.push(...jsonFiles(full, pattern))
      else if (pattern.test(entry.name)) out.push(full)
    }
    return out
  }

  test('every Legal_Basis / source_ref in data/parsed and data/rules is printable', () => {
    const files = [
      ...jsonFiles(path.join(repoRoot, 'data', 'parsed'), /_latest\.json$/),
      ...jsonFiles(path.join(repoRoot, 'data', 'rules'), /^latest\.json$/),
    ]
    assert.ok(files.length >= 10, `expected data files under ${repoRoot}, found ${files.length}`)
    const unprintable: string[] = []
    for (const file of files) {
      const payload = JSON.parse(fs.readFileSync(file, 'utf8'))
      const rows: any[] = [...(payload.records || []), ...(payload.clauses || [])]
      for (const row of rows) {
        const text = String(row.Legal_Basis || row.source_ref || '')
        if (!isPrintable(text)) unprintable.push(`${path.relative(repoRoot, file)}: ${text}`)
      }
    }
    assert.deepEqual(unprintable, [])
  })

  test('checker rationales for every verdict are printable', async () => {
    const cases = [
      checkIngredient({ name: 'Nastyol' }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Limitol', concentration: 2 }, 'SYNTH', { product_type: 'rinse-off' }),
      checkIngredient({ name: 'Limitol', concentration: 5 }, 'SYNTH', { product_type: 'rinse-off' }),
      checkIngredient({ name: 'Limitol', concentration: 1 }, 'SYNTH', {}),
      checkIngredient({ name: 'Vagueol', concentration: 1 }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Keepol', concentration: 0.1 }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Bandol', concentration: 1 }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Rangeol', concentration: 0.1 }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Dualol', concentration: 1.5 }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Aqua' }, 'SYNTH', PRODUCT),
      checkIngredient({ name: 'Aqua' }, 'CN', PRODUCT),
    ]
    const results = await Promise.all(cases)
    // checkIngredient throws for an unloadable jurisdiction; checkFormulation reports it
    const unavailable = await checkFormulation([{ name: 'Aqua' }], ['XX'], PRODUCT)
    results.push(unavailable.XX.ingredient_results[0])
    assert.ok(new Set(results.map(r => r.status)).size >= 4, 'the cases cover several verdicts')
    for (const result of results) {
      assert.ok(isPrintable(result.rationale), `${result.status}: ${result.rationale}`)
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

  test('banned anywhere -> overall non_compliant; an unresolved ingredient outranks restricted-compliant', async () => {
    const banned = await checkFormulation([{ name: 'Nastyol' }, { name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(banned.SYNTH.overall_status, 'non_compliant')

    const unsure = await checkFormulation([{ name: 'Keepol', concentration: 0.1 }, { name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(unsure.SYNTH.overall_status, 'insufficient_info')

    // a verification band next to a conditional pass must not read as a completed check
    const mixed = await checkFormulation(
      [{ name: 'Bandol', concentration: 1 }, { name: 'Limitol', concentration: 1 }],
      ['SYNTH'],
      { product_type: 'rinse-off' }
    )
    assert.equal(mixed.SYNTH.ingredient_results[1].status, 'restricted_compliant')
    assert.equal(mixed.SYNTH.overall_status, 'insufficient_info')

    const unlisted = await checkFormulation([{ name: 'Aqua' }], ['SYNTH'], PRODUCT)
    assert.equal(unlisted.SYNTH.overall_status, 'not_listed')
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
