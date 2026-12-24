#!/usr/bin/env node
// Production-dependency audit gate.
//
// Runs `npm audit --omit=dev --json` and fails when any advisory at or above
// AUDIT_LEVEL (default "high") is not explicitly accepted in audit-allowlist.json.
// Every accepted advisory carries a written justification and an expiry date, so
// an exception has to be re-reviewed instead of living on silently.
//
// Usage: node tools/audit-gate.mjs        (or: npm run audit:prod)

import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const LEVELS = { info: 0, low: 1, moderate: 2, high: 3, critical: 4 }

const appDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const allowlistPath = path.join(appDir, 'audit-allowlist.json')
const levelName = process.env.AUDIT_LEVEL || 'high'
const threshold = LEVELS[levelName]
if (threshold === undefined) {
  console.error(`Unknown AUDIT_LEVEL "${levelName}"; expected one of ${Object.keys(LEVELS).join(', ')}`)
  process.exit(2)
}

const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'
const run = spawnSync(npm, ['audit', '--omit=dev', '--json'], {
  cwd: appDir,
  encoding: 'utf8',
  maxBuffer: 64 * 1024 * 1024,
  shell: process.platform === 'win32',
})

// npm audit exits 1 whenever it finds anything; only an unreadable report is fatal.
let report
try {
  report = JSON.parse(run.stdout)
} catch {
  console.error('npm audit did not return a JSON report')
  console.error(run.stderr || run.stdout)
  process.exit(2)
}
if (report.error) {
  console.error(`npm audit failed: ${report.error.summary || JSON.stringify(report.error)}`)
  process.exit(2)
}

const allowlist = JSON.parse(readFileSync(allowlistPath, 'utf8'))
const today = new Date().toISOString().slice(0, 10)
const accepted = new Map()
for (const entry of allowlist.advisories || []) {
  if (!entry.id || !entry.package || !entry.reason || !entry.expires) {
    console.error(`audit-allowlist.json: every entry needs id, package, reason and expires (got ${JSON.stringify(entry)})`)
    process.exit(2)
  }
  accepted.set(entry.id, entry)
}

// Flatten the report to unique advisories (a transitive package lists the
// advisory objects in `via`; dependents only list the package name).
const advisories = new Map()
for (const vuln of Object.values(report.vulnerabilities || {})) {
  for (const via of vuln.via || []) {
    if (typeof via !== 'object') continue
    const id = String(via.url || '').split('/').pop() || `${via.source}`
    if (!advisories.has(id)) advisories.set(id, { id, package: via.name || vuln.name, ...via })
  }
}

const failures = []
const acceptedHits = []
const expired = []
for (const advisory of advisories.values()) {
  if ((LEVELS[advisory.severity] ?? LEVELS.critical) < threshold) continue
  const entry = accepted.get(advisory.id)
  if (!entry || entry.package !== advisory.package) {
    failures.push(advisory)
  } else if (entry.expires < today) {
    expired.push({ advisory, entry })
  } else {
    acceptedHits.push({ advisory, entry })
  }
}

const counts = report.metadata?.vulnerabilities || {}
console.log(`npm audit --omit=dev: ${counts.total ?? 0} finding(s) ` +
  `(critical ${counts.critical ?? 0}, high ${counts.high ?? 0}, moderate ${counts.moderate ?? 0}, low ${counts.low ?? 0})`)

if (acceptedHits.length) {
  console.log(`\nAccepted (${acceptedHits.length}, see audit-allowlist.json):`)
  for (const { advisory, entry } of acceptedHits) {
    console.log(`  ${advisory.severity.padEnd(8)} ${advisory.id}  ${advisory.package}  until ${entry.expires}  ${advisory.title}`)
  }
}

const stale = [...accepted.values()].filter(entry => !advisories.has(entry.id))
if (stale.length) {
  console.log(`\nAllowlist entries no longer reported (can be removed): ${stale.map(e => e.id).join(', ')}`)
}

if (expired.length) {
  console.log(`\nEXPIRED exceptions (${expired.length}), re-review and extend or fix:`)
  for (const { advisory, entry } of expired) {
    console.log(`  ${advisory.severity.padEnd(8)} ${advisory.id}  ${advisory.package}  expired ${entry.expires}  ${advisory.title}`)
  }
}

if (failures.length) {
  console.log(`\nFAILED: ${failures.length} ${levelName}+ advisory(ies) not in the allowlist:`)
  for (const advisory of failures) {
    console.log(`  ${advisory.severity.padEnd(8)} ${advisory.id}  ${advisory.package} ${advisory.range}  ${advisory.title}`)
    console.log(`           ${advisory.url}`)
  }
}

if (failures.length || expired.length) process.exit(1)
console.log(`\nOK: no unaccepted ${levelName}+ advisories in production dependencies`)
