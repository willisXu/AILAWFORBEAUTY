/**
 * Browser-side compliance checking library
 *
 * Rules come from two sources that are merged per jurisdiction and indexed by
 * normalised INCI name (plus every alias the record carries) and CAS number:
 *   - data/rules/<J>/latest.json          legacy clause list (carries max_pct / product_type)
 *   - data/parsed/<J>/<table>_latest.json V2 multi-table lists extracted from the official texts
 *
 * A record's Aliases array holds the other names the official row prints for the
 * same substance ("BENZOIC ACID; SODIUM BENZOATE", the CN INCI column, ASEAN/CA
 * synonyms). A match through an alias is the same match as one through INCI_Name.
 */

import { BASE_PATH } from './basePath'

export interface Ingredient {
  name: string
  concentration?: number
  role?: string
  cas_no?: string
}

export interface ComplianceResult {
  ingredient_name: string
  jurisdiction: string
  status: 'compliant' | 'not_listed' | 'restricted_compliant' | 'non_compliant' | 'banned' | 'insufficient_info'
  matched_clauses: Clause[]
  rationale: string
  required_fields?: string[]
  warnings?: string[]
}

export type ClauseCategory = 'banned' | 'restricted' | 'allowed' | 'colorant' | 'preservative' | 'uv_filter'

export interface Clause {
  id: string
  ingredient_ref: string
  inci: string
  // other names the source row lists for the same substance; indexed like inci
  aliases: string[]
  cas: string
  category: ClauseCategory
  // max_pct: ceiling (no listed product type allows more). min_pct: the strictest
  // case when the source lists several product types; between the two the
  // verdict depends on the product type and is reported as insufficient_info.
  conditions: { max_pct?: number | null; min_pct?: number | null; product_type?: string[] }
  notes: string
  warnings: string
  source_ref: string
  source: 'rules' | 'parsed'
}

interface JurisdictionIndex {
  clauses: Clause[]
  byName: Map<string, Clause[]>
  byCas: Map<string, Clause[]>
  loadedSources: number
}

const PARSED_TABLES: Record<string, ClauseCategory> = {
  prohibited: 'banned',
  restricted: 'restricted',
  preservatives: 'preservative',
  uv_filters: 'uv_filter',
  colorants: 'colorant',
}

const PARSED_TABLE_LABELS: Record<string, string> = {
  prohibited: 'prohibited substances list',
  restricted: 'restricted substances list',
  preservatives: 'allowed preservatives list',
  uv_filters: 'allowed UV filters list',
  colorants: 'allowed colorants list',
}

// Table header rows that leaked into the extracted data as records
const HEADER_LIKE_NAMES = new Set([
  'ingredient', 'ingredients', 'substance', 'substances', 'inci', 'inci name', 'name',
  'chemical name', 'chemical name/inn', 'substance name', 'cas', 'cas no', 'cas number',
])

// Aliases shorter than this are abbreviations or fragments, not names
const MIN_ALIAS_LENGTH = 3

// Index per jurisdiction; the promise is cached so concurrent callers share one load
const indexCache: Record<string, Promise<JurisdictionIndex>> = {}

export function normalizeInciName(name: string): string {
  return (name || '').toLowerCase().trim().replace(/\s+/g, ' ')
}

/** The string entries of a record's alias field; anything else is ignored. */
function readAliases(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const aliases: string[] = []
  for (const entry of value) {
    if (typeof entry !== 'string') continue
    const alias = entry.trim()
    if (alias) aliases.push(alias)
  }
  return aliases
}

export function normalizeCas(cas: string | null | undefined): string {
  const value = (cas || '').trim().replace(/\s+/g, '')
  return /^\d{2,7}-\d{2}-\d$/.test(value) ? value : ''
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string') {
    const parsed = parseFloat(value.replace(',', '.'))
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

async function fetchJson(path: string): Promise<any | null> {
  try {
    const response = await fetch(`${BASE_PATH}${path}`)
    if (!response.ok) {
      console.warn(`Failed to load ${path}: HTTP ${response.status}`)
      return null
    }
    return await response.json()
  } catch (error) {
    console.warn(`Failed to load ${path}:`, error)
    return null
  }
}

function clauseFromRule(raw: any, jurisdiction: string, position: number): Clause | null {
  const ingredientRef = String(raw?.ingredient_ref || raw?.inci || '').trim()
  if (!ingredientRef || HEADER_LIKE_NAMES.has(ingredientRef.toLowerCase())) return null

  const rawConditions = raw.conditions
  const conditions = rawConditions && typeof rawConditions === 'object' ? rawConditions : {}
  const stringConditions = typeof rawConditions === 'string' ? rawConditions : ''

  return {
    id: String(raw.id || `${jurisdiction}-rule-${position}`),
    ingredient_ref: ingredientRef,
    inci: String(raw.inci || ingredientRef),
    aliases: readAliases(raw.aliases),
    cas: normalizeCas(raw.cas),
    category: raw.category,
    conditions: {
      max_pct: toNumber(conditions.max_pct),
      min_pct: toNumber(conditions.min_pct),
      product_type: Array.isArray(conditions.product_type) ? conditions.product_type : [],
    },
    notes: String(raw.notes || stringConditions || ''),
    warnings: String(raw.warnings || ''),
    source_ref: String(raw.source_ref || ''),
    source: 'rules',
  }
}

function clauseFromParsed(record: any, jurisdiction: string, table: string, position: number): Clause | null {
  const name = String(record?.INCI_Name || '').trim()
  if (!name || HEADER_LIKE_NAMES.has(name.toLowerCase())) return null
  if (String(record.Status || '').toUpperCase() === 'NOT_SPECIFIED') return null

  const maxPct = toNumber(record.Max_Conc_Percent)
  const minPct = toNumber(record.Min_Conc_Percent)
  const conditionsText = typeof record.Conditions === 'string' ? record.Conditions.trim() : ''

  return {
    id: `${jurisdiction}-${table}-${position}`,
    ingredient_ref: name,
    inci: name,
    aliases: readAliases(record.Aliases),
    cas: normalizeCas(record.CAS_No),
    category: PARSED_TABLES[table],
    conditions: { max_pct: maxPct, min_pct: minPct, product_type: [] },
    notes: String(record.Notes || conditionsText || ''),
    warnings: '',
    source_ref: String(record.Legal_Basis || `${jurisdiction} ${PARSED_TABLE_LABELS[table]}`),
    source: 'parsed',
  }
}

function addToIndex(map: Map<string, Clause[]>, key: string, clause: Clause): void {
  if (!key) return
  const bucket = map.get(key)
  if (bucket) bucket.push(clause)
  else map.set(key, [clause])
}

interface IndexEntry {
  clause: Clause
  nameKeys: Set<string>
}

/**
 * Fold a hand-written legacy clause into the regenerated parsed row for the
 * same substance and category. The row's limits win (they carry the ceiling
 * and the floor); the legacy clause only contributes what the row lacks: a
 * product-type list, a limit when the row has none, notes and warnings.
 */
function mergeLegacyIntoParsed(target: Clause, legacy: Clause): void {
  const parsed = target.conditions
  const old = legacy.conditions
  if ((parsed.max_pct === null || parsed.max_pct === undefined) && old.max_pct !== null && old.max_pct !== undefined) {
    parsed.max_pct = old.max_pct
    parsed.min_pct = old.min_pct
  }
  if (!(parsed.product_type || []).length && (old.product_type || []).length) {
    parsed.product_type = old.product_type
  }
  if (legacy.notes && !target.notes.includes(legacy.notes)) {
    target.notes = target.notes ? `${target.notes} | ${legacy.notes}` : legacy.notes
  }
  if (legacy.warnings && !target.warnings.includes(legacy.warnings)) {
    target.warnings = target.warnings ? `${target.warnings} ${legacy.warnings}` : legacy.warnings
  }
}

function buildIndex(clauses: Clause[], loadedSources: number): JurisdictionIndex {
  const byName = new Map<string, Clause[]>()
  const byCas = new Map<string, Clause[]>()
  // one clause per (category, name, CAS); the name keys already indexed for it
  const kept = new Map<string, IndexEntry>()
  // parsed rows by (category, CAS) and (category, name/alias), to absorb legacy clauses
  const parsedByCas = new Map<string, IndexEntry>()
  const parsedByName = new Map<string, IndexEntry>()
  const unique: Clause[] = []

  const indexAlias = (entry: IndexEntry, alias: string) => {
    const key = normalizeInciName(alias)
    if (key.length < MIN_ALIAS_LENGTH || HEADER_LIKE_NAMES.has(key) || entry.nameKeys.has(key)) return
    entry.nameKeys.add(key)
    addToIndex(byName, key, entry.clause)
    if (entry.clause.source === 'parsed') {
      const parsedKey = `${entry.clause.category}|${key}`
      if (!parsedByName.has(parsedKey)) parsedByName.set(parsedKey, entry)
    }
  }

  // Parsed rows first: they are the regenerated, authoritative source, and a
  // legacy clause must never hide one (it used to win the dedupe below).
  const ordered = [
    ...clauses.filter(clause => clause.source === 'parsed'),
    ...clauses.filter(clause => clause.source !== 'parsed'),
  ]

  for (const clause of ordered) {
    const nameKey = normalizeInciName(clause.ingredient_ref)
    const inciKey = normalizeInciName(clause.inci)

    if (clause.source !== 'parsed') {
      const host =
        (clause.cas ? parsedByCas.get(`${clause.category}|${clause.cas}`) : undefined) ||
        parsedByName.get(`${clause.category}|${nameKey}`) ||
        parsedByName.get(`${clause.category}|${inciKey}`)
      if (host) {
        mergeLegacyIntoParsed(host.clause, clause)
        for (const alias of [clause.ingredient_ref, clause.inci, ...clause.aliases]) {
          const key = normalizeInciName(alias)
          if (key && key !== normalizeInciName(host.clause.ingredient_ref) && !host.clause.aliases.includes(alias)) {
            host.clause.aliases.push(alias)
          }
          indexAlias(host, alias)
        }
        if (clause.cas && clause.cas !== host.clause.cas) addToIndex(byCas, clause.cas, host.clause)
        continue
      }
    }

    const dedupeKey = `${clause.category}|${nameKey}|${clause.cas}`
    const existing = kept.get(dedupeKey)
    if (existing) {
      // the same rule listed twice: keep one clause, but do not lose aliases only the copy carries
      for (const alias of clause.aliases) {
        if (!existing.clause.aliases.includes(alias)) existing.clause.aliases.push(alias)
        indexAlias(existing, alias)
      }
      continue
    }

    const entry: IndexEntry = { clause, nameKeys: new Set<string>() }
    kept.set(dedupeKey, entry)
    unique.push(clause)

    for (const key of [nameKey, inciKey]) {
      if (!key || entry.nameKeys.has(key)) continue
      entry.nameKeys.add(key)
      addToIndex(byName, key, clause)
      if (clause.source === 'parsed') {
        const parsedKey = `${clause.category}|${key}`
        if (!parsedByName.has(parsedKey)) parsedByName.set(parsedKey, entry)
      }
    }
    for (const alias of clause.aliases) indexAlias(entry, alias)
    addToIndex(byCas, clause.cas, clause)
    if (clause.source === 'parsed' && clause.cas) {
      const casKey = `${clause.category}|${clause.cas}`
      if (!parsedByCas.has(casKey)) parsedByCas.set(casKey, entry)
    }
  }

  return { clauses: unique, byName, byCas, loadedSources }
}

async function loadIndex(jurisdiction: string): Promise<JurisdictionIndex> {
  const tables = Object.keys(PARSED_TABLES)
  const sources = await Promise.all([
    fetchJson(`/data/rules/${jurisdiction}/latest.json`),
    ...tables.map(table => fetchJson(`/data/parsed/${jurisdiction}/${table}_latest.json`)),
  ])
  const [rules, ...parsed] = sources

  const loadedSources = sources.filter(source => source !== null).length
  if (loadedSources === 0) {
    throw new Error(
      `法規資料無法載入 Rules for ${jurisdiction} could not be loaded (${sources.length} files failed)`
    )
  }

  const clauses: Clause[] = []

  const ruleClauses: any[] = Array.isArray(rules?.clauses) ? rules.clauses : []
  ruleClauses.forEach((raw, i) => {
    const clause = clauseFromRule(raw, jurisdiction, i)
    if (clause) clauses.push(clause)
  })

  parsed.forEach((tableData, t) => {
    const records: any[] = Array.isArray(tableData?.records) ? tableData.records : []
    records.forEach((record, i) => {
      const clause = clauseFromParsed(record, jurisdiction, tables[t], i)
      if (clause) clauses.push(clause)
    })
  })

  if (clauses.length === 0) {
    console.warn(`No rules found for ${jurisdiction}`)
  }

  return buildIndex(clauses, loadedSources)
}

function getIndex(jurisdiction: string): Promise<JurisdictionIndex> {
  if (!indexCache[jurisdiction]) {
    indexCache[jurisdiction] = loadIndex(jurisdiction).catch(error => {
      delete indexCache[jurisdiction]
      throw error
    })
  }
  return indexCache[jurisdiction]
}

/**
 * Preload rules for multiple jurisdictions in parallel
 */
export async function preloadRules(jurisdictions: string[]): Promise<void> {
  await Promise.all(jurisdictions.map(j => getIndex(j)))
}

function findMatches(index: JurisdictionIndex, ingredient: Ingredient): Clause[] {
  const matches = new Set<Clause>()

  const cas = normalizeCas(ingredient.cas_no)
  if (cas) {
    for (const clause of index.byCas.get(cas) || []) matches.add(clause)
  }

  const name = normalizeInciName(ingredient.name)
  if (name) {
    for (const clause of index.byName.get(name) || []) matches.add(clause)
  }

  return Array.from(matches)
}

/**
 * Verdict for an ingredient no list mentions. It is not a pass: official texts
 * often print a chemical name where a formulation uses the INCI name, and a
 * misspelt or made-up name matches nothing either.
 */
function notListedResult(ingredient: Ingredient, jurisdiction: string): ComplianceResult {
  // China additionally keeps an inventory of used ingredients, which the database does not carry
  const inventory = jurisdiction === 'CN'
    ? ' 在中國需確認已收錄於《已使用化妝品原料目錄》 China also requires the ingredient to be in its inventory of used cosmetic ingredients (IECIC).'
    : ''
  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'not_listed',
    matched_clauses: [],
    rationale: `未列於此市場的禁用、限用或准用清單，無法判定，請核對名稱與 CAS 號 Not on this market's prohibited, restricted or permitted lists. This is not a pass; verify the name and CAS number.${inventory}`,
  }
}

/**
 * Check single ingredient compliance
 */
export async function checkIngredient(
  ingredient: Ingredient,
  jurisdiction: string,
  productInfo: any = {}
): Promise<ComplianceResult> {
  const index = await getIndex(jurisdiction)
  const matchedClauses = findMatches(index, ingredient)

  if (matchedClauses.length === 0) return notListedResult(ingredient, jurisdiction)

  const bannedClause = matchedClauses.find(c => c.category === 'banned')
  if (bannedClause) {
    return {
      ingredient_name: ingredient.name,
      jurisdiction,
      status: 'banned',
      matched_clauses: [bannedClause],
      rationale: `成分被禁用 Ingredient is banned. ${bannedClause.source_ref}`.trim(),
      warnings: bannedClause.notes ? [bannedClause.notes] : []
    }
  }

  const restrictedClauses = matchedClauses.filter(c => c.category === 'restricted')
  const allowedClauses = matchedClauses.filter(c =>
    ['colorant', 'preservative', 'uv_filter', 'allowed'].includes(c.category)
  )

  const results: ComplianceResult[] = []
  if (restrictedClauses.length > 0) {
    results.push(evaluateRestrictions(ingredient, jurisdiction, restrictedClauses, productInfo))
  }
  if (allowedClauses.length > 0) {
    results.push(evaluateAllowed(ingredient, jurisdiction, allowedClauses))
  }
  if (results.length === 1) return results[0]
  if (results.length === 2) {
    // Listed in two tables: a restricted row (e.g. Annex III) and a permitted-use
    // row (e.g. Annex V as a preservative). Both rows are reported.
    const [first, second] = results
    const matched = uniqueClauses([...first.matched_clauses, ...second.matched_clauses])
    const warnings = unique([...(first.warnings || []), ...(second.warnings || [])])
    const requiredFields = unique([...(first.required_fields || []), ...(second.required_fields || [])])
    const failing = results.filter(r => r.status === 'non_compliant')

    if (failing.length === 1) {
      // Only one table's limit is exceeded: which one applies depends on the
      // function the ingredient serves, which the formulation does not state.
      const passing = failing[0] === first ? second : first
      return {
        ingredient_name: ingredient.name,
        jurisdiction,
        status: 'insufficient_info',
        matched_clauses: matched,
        rationale: `同時列於限用清單與特定用途准用清單，適用限量取決於成分用途，請核對 Listed as restricted and as permitted for a specific function; which limit applies depends on the ingredient's function. ${failing[0].rationale} | ${passing.rationale}`,
        required_fields: unique(['verify_function_limit', ...requiredFields]),
        warnings,
      }
    }

    const stricter = STATUS_RANK[first.status] >= STATUS_RANK[second.status] ? first : second
    return {
      ...stricter,
      matched_clauses: matched,
      warnings,
      ...(requiredFields.length > 0 ? { required_fields: requiredFields } : {}),
    }
  }

  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'compliant',
    matched_clauses: matchedClauses,
    rationale: '成分已匹配但無特定限制 Ingredient matched but has no specific restrictions'
  }
}

function hasConcentration(ingredient: Ingredient): boolean {
  return typeof ingredient.concentration === 'number' && Number.isFinite(ingredient.concentration)
}

function unique(values: string[]): string[] {
  return Array.from(new Set(values))
}

function uniqueClauses(clauses: Clause[]): Clause[] {
  const seen = new Set<string>()
  return clauses.filter(clause => {
    if (seen.has(clause.id)) return false
    seen.add(clause.id)
    return true
  })
}

// Severity order of verdicts; an unresolved verdict outranks a conditional pass
const STATUS_RANK: Record<ComplianceResult['status'], number> = {
  compliant: 0,
  not_listed: 1,
  restricted_compliant: 2,
  insufficient_info: 3,
  non_compliant: 4,
  banned: 5,
}

/**
 * True when the concentration is within the ceiling but above the strictest
 * listed case: the source gives different limits per product type, which the
 * table does not carry per case, so the verdict needs manual verification.
 */
function limitDependsOnProductType(clause: Clause, concentration: number): boolean {
  const { max_pct: maxPct, min_pct: minPct } = clause.conditions
  if (maxPct === null || maxPct === undefined || minPct === null || minPct === undefined) return false
  return minPct < maxPct && concentration > minPct && concentration <= maxPct
}

function productTypeLimitResult(
  ingredient: Ingredient,
  jurisdiction: string,
  clause: Clause,
  clauses: Clause[],
  warnings: string[]
): ComplianceResult {
  const { max_pct: maxPct, min_pct: minPct } = clause.conditions
  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'insufficient_info',
    matched_clauses: clauses,
    rationale: `限量依產品類型而異（${minPct}%–${maxPct}%），濃度 ${ingredient.concentration}% 需依使用條件核對 The limit depends on the product type (${minPct}%–${maxPct}%); verify ${ingredient.concentration}% against the conditions. ${clause.source_ref}`.trim(),
    required_fields: ['verify_product_type_limit'],
    warnings: unique([...warnings, ...(clause.notes ? [clause.notes] : [])])
  }
}

/**
 * Evaluate restriction compliance
 */
function evaluateRestrictions(
  ingredient: Ingredient,
  jurisdiction: string,
  clauses: Clause[],
  productInfo: any
): ComplianceResult {
  const requiredFields: string[] = []
  const warnings: string[] = []
  let limitKnown = false
  let typeDependent: Clause | null = null

  for (const clause of clauses) {
    const maxPct = clause.conditions.max_pct

    if (maxPct !== null && maxPct !== undefined) {
      limitKnown = true
      if (!hasConcentration(ingredient)) {
        requiredFields.push('concentration')
      } else if ((ingredient.concentration as number) > maxPct) {
        return {
          ingredient_name: ingredient.name,
          jurisdiction,
          status: 'non_compliant',
          matched_clauses: [clause],
          rationale: `濃度 ${ingredient.concentration}% 超過最大限制 ${maxPct}% Concentration exceeds maximum. ${clause.source_ref}`.trim(),
          warnings: clause.warnings ? [clause.warnings] : []
        }
      } else if (!typeDependent && limitDependsOnProductType(clause, ingredient.concentration as number)) {
        typeDependent = clause
      }
    }

    const allowedTypes = clause.conditions.product_type || []
    if (allowedTypes.length > 0) {
      if (!productInfo.product_type) {
        requiredFields.push('product_type')
      } else if (!allowedTypes.includes(productInfo.product_type)) {
        return {
          ingredient_name: ingredient.name,
          jurisdiction,
          status: 'non_compliant',
          matched_clauses: [clause],
          rationale: `產品類型 '${productInfo.product_type}' 不被允許 Product type not allowed. Allowed: ${allowedTypes.join(', ')}`,
          warnings: clause.warnings ? [clause.warnings] : []
        }
      }
    }

    if (clause.warnings) warnings.push(clause.warnings)
    if (clause.notes) warnings.push(clause.notes)
  }

  if (requiredFields.length > 0) {
    return {
      ingredient_name: ingredient.name,
      jurisdiction,
      status: 'insufficient_info',
      matched_clauses: clauses,
      rationale: `需要額外資訊 Additional information required: ${unique(requiredFields).join(', ')}`,
      required_fields: unique(requiredFields),
      warnings
    }
  }

  if (typeDependent) {
    return productTypeLimitResult(ingredient, jurisdiction, typeDependent, clauses, warnings)
  }

  // Listed as restricted but the database carries no numeric limit: flag for
  // manual verification instead of reporting compliance.
  if (!limitKnown) {
    return {
      ingredient_name: ingredient.name,
      jurisdiction,
      status: 'insufficient_info',
      matched_clauses: clauses,
      rationale: `成分列於限用清單，資料庫無濃度上限，請依原始法規核對 Listed as restricted; no concentration limit in database, verify against the source. ${clauses[0].source_ref}`.trim(),
      required_fields: ['verify_restriction_conditions'],
      warnings
    }
  }

  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'restricted_compliant',
    matched_clauses: clauses,
    rationale: `成分受限但符合條件 Ingredient is restricted but complies with conditions. ${clauses[0].source_ref}`.trim(),
    warnings
  }
}

/**
 * Evaluate allowed category compliance
 */
function evaluateAllowed(
  ingredient: Ingredient,
  jurisdiction: string,
  clauses: Clause[]
): ComplianceResult {
  const requiredFields: string[] = []
  const warnings: string[] = []
  let limitKnown = false
  let typeDependent: Clause | null = null

  for (const clause of clauses) {
    const maxPct = clause.conditions.max_pct

    if (maxPct !== null && maxPct !== undefined) {
      limitKnown = true
      if (!hasConcentration(ingredient)) {
        requiredFields.push('concentration')
      } else if ((ingredient.concentration as number) > maxPct) {
        return {
          ingredient_name: ingredient.name,
          jurisdiction,
          status: 'non_compliant',
          matched_clauses: [clause],
          rationale: `濃度超過最大限制 Concentration exceeds maximum ${maxPct}%. ${clause.source_ref}`.trim(),
          warnings: clause.warnings ? [clause.warnings] : []
        }
      } else if (!typeDependent && limitDependsOnProductType(clause, ingredient.concentration as number)) {
        typeDependent = clause
      }
    }

    if (clause.warnings) warnings.push(clause.warnings)
  }

  if (requiredFields.length > 0) {
    return {
      ingredient_name: ingredient.name,
      jurisdiction,
      status: 'insufficient_info',
      matched_clauses: clauses,
      rationale: `需要額外資訊 Additional information required: ${unique(requiredFields).join(', ')}`,
      required_fields: unique(requiredFields),
      warnings
    }
  }

  const category = clauses[0].category

  if (typeDependent) {
    return productTypeLimitResult(ingredient, jurisdiction, typeDependent, clauses, warnings)
  }

  // Positive lists (preservatives, UV filters, colorants) nearly always carry a
  // maximum concentration; without it in the database nothing was actually checked.
  if (!limitKnown) {
    return {
      ingredient_name: ingredient.name,
      jurisdiction,
      status: 'insufficient_info',
      matched_clauses: clauses,
      rationale: `成分列於 ${category} 准用清單，但資料庫無濃度上限或使用條件，請依原始法規核對 Listed as a permitted ${category}; no concentration limit or conditions in database, verify against the source. ${clauses[0].source_ref}`.trim(),
      required_fields: ['verify_allowed_conditions'],
      warnings
    }
  }

  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'compliant',
    matched_clauses: clauses,
    rationale: `成分被允許作為 ${category} 並符合條件 Permitted as ${category} and complies with conditions. ${clauses[0].source_ref}`.trim(),
    warnings
  }
}

function unavailableResult(ingredient: Ingredient, jurisdiction: string, message: string): ComplianceResult {
  return {
    ingredient_name: ingredient.name,
    jurisdiction,
    status: 'insufficient_info',
    matched_clauses: [],
    rationale: `法規資料無法載入，無法判定 Rules could not be loaded, compliance cannot be determined. ${message}`,
    required_fields: ['rules_data'],
  }
}

// An ingredient that still needs verification keeps the jurisdiction unresolved:
// a summary of "restricted-compliant" would read as a completed check. For the
// same reason one unlisted ingredient is enough to keep the summary off "compliant".
function summarize(statuses: ComplianceResult['status'][]): string {
  if (statuses.includes('banned') || statuses.includes('non_compliant')) return 'non_compliant'
  if (statuses.includes('insufficient_info')) return 'insufficient_info'
  if (statuses.includes('restricted_compliant')) return 'restricted_compliant'
  if (statuses.includes('not_listed')) return 'not_listed'
  return 'compliant'
}

/**
 * Check entire formulation: all jurisdictions and ingredients concurrently.
 * A jurisdiction whose rule files cannot be loaded is reported as
 * insufficient_info rather than aborting the other markets or passing silently.
 */
export async function checkFormulation(
  ingredients: Ingredient[],
  jurisdictions: string[],
  productInfo: any = {}
): Promise<Record<string, any>> {
  const loads = await Promise.allSettled(jurisdictions.map(j => getIndex(j)))

  const jurisdictionResults = await Promise.all(jurisdictions.map(async (jurisdiction, i) => {
    const load = loads[i]

    if (load.status === 'rejected') {
      const message = load.reason instanceof Error ? load.reason.message : String(load.reason)
      const ingredientResults = ingredients.map(ingredient => unavailableResult(ingredient, jurisdiction, message))
      return {
        jurisdiction,
        data: {
          overall_status: 'insufficient_info',
          total_ingredients: ingredients.length,
          load_error: message,
          ingredient_results: ingredientResults
        }
      }
    }

    const ingredientResults = await Promise.all(
      ingredients.map(ingredient => checkIngredient(ingredient, jurisdiction, productInfo))
    )

    return {
      jurisdiction,
      data: {
        overall_status: summarize(ingredientResults.map(r => r.status)),
        total_ingredients: ingredients.length,
        ingredient_results: ingredientResults
      }
    }
  }))

  const results: Record<string, any> = {}
  jurisdictionResults.forEach(({ jurisdiction, data }) => {
    results[jurisdiction] = data
  })

  return results
}
