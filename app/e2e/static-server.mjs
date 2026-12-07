#!/usr/bin/env node
// Static server for the end-to-end suite. It serves the Next.js export (app/out)
// the way GitHub Pages does, under the /AILAWFORBEAUTY basePath, and serves
// /AILAWFORBEAUTY/data/parsed/* and /AILAWFORBEAUTY/data/rules/* straight from the
// repository's data/ directory: deploy.yml copies exactly those two trees into
// app/out/data before publishing, so the browser sees the same files it would
// fetch from the live site. Anything else under /data falls back to app/out
// (the app/public/data mirror used by `npm run dev`).
//
// No dependencies beyond node:*.
//
//   node e2e/static-server.mjs [--port 4173] [--out out] [--data ../data]
//   node e2e/static-server.mjs --check      # only verify that out/ and data/ exist

import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const BASE_PATH = '/AILAWFORBEAUTY'
// Request prefixes (below BASE_PATH) answered from the repository's data/ tree
const REPO_DATA_PREFIXES = ['/data/parsed/', '/data/rules/']

const appDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const args = parseArgs(process.argv.slice(2))
const port = Number(args.port || process.env.E2E_PORT || 4173)
const outDir = path.resolve(appDir, typeof args.out === 'string' ? args.out : 'out')
const dataDir = path.resolve(appDir, typeof args.data === 'string' ? args.data : path.join('..', 'data'))

const CONTENT_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.csv': 'text/csv; charset=utf-8',
  '.xml': 'application/xml; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.pdf': 'application/pdf',
  '.webmanifest': 'application/manifest+json',
}

function parseArgs(argv) {
  const parsed = {}
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i]
    if (!arg.startsWith('--')) continue
    const body = arg.slice(2)
    const eq = body.indexOf('=')
    if (eq !== -1) {
      parsed[body.slice(0, eq)] = body.slice(eq + 1)
    } else if (argv[i + 1] !== undefined && !argv[i + 1].startsWith('--')) {
      parsed[body] = argv[++i]
    } else {
      parsed[body] = true
    }
  }
  return parsed
}

function layoutProblems() {
  const problems = []
  if (!isFile(path.join(outDir, 'index.html'))) {
    problems.push(`static export not found at ${path.join(outDir, 'index.html')}; run "npm run build" in app/ first (the e2e suite tests the built site)`)
  }
  for (const sub of ['parsed', 'rules']) {
    if (!isDirectory(path.join(dataDir, sub))) problems.push(`data directory not found: ${path.join(dataDir, sub)}`)
  }
  return problems
}

function isFile(p) {
  try { return fs.statSync(p).isFile() } catch { return false }
}

function isDirectory(p) {
  try { return fs.statSync(p).isDirectory() } catch { return false }
}

// Resolve `relPath` (always starting with "/") inside `root`; null when the
// normalised path escapes the root (".." segments).
function fileUnder(root, relPath) {
  const resolved = path.resolve(root, '.' + relPath)
  if (resolved !== root && !resolved.startsWith(root + path.sep)) return null
  return resolved
}

// GitHub Pages lookup for a path below the export: the file itself, then
// <path>/index.html, then <path>.html (next.config.js has trailingSlash: true,
// so pages are folders with an index.html).
function resolveStatic(relPath) {
  const base = fileUnder(outDir, relPath)
  if (!base) return null
  const candidates = relPath.endsWith('/')
    ? [path.join(base, 'index.html')]
    : [base, path.join(base, 'index.html'), `${base}.html`]
  return candidates.find(isFile) || null
}

function resolveRepoData(relPath) {
  // /data/parsed/EU/prohibited_latest.json -> <dataDir>/parsed/EU/prohibited_latest.json
  const file = fileUnder(dataDir, relPath.slice('/data'.length))
  return file && isFile(file) ? file : null
}

function sendFile(res, method, status, file) {
  const headers = {
    'Content-Type': CONTENT_TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream',
    'Content-Length': fs.statSync(file).size,
    'Cache-Control': 'no-store',
  }
  res.writeHead(status, headers)
  if (method === 'HEAD') return res.end()
  fs.createReadStream(file).pipe(res)
}

function sendText(res, status, text) {
  res.writeHead(status, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' })
  res.end(text)
}

function notFound(res, method) {
  const page = path.join(outDir, '404.html')
  if (isFile(page)) return sendFile(res, method, 404, page)
  sendText(res, 404, 'Not Found')
}

function handle(req, res) {
  if (req.method !== 'GET' && req.method !== 'HEAD') return sendText(res, 405, 'Method Not Allowed')

  let pathname
  try {
    pathname = decodeURIComponent(new URL(req.url, `http://${req.headers.host || '127.0.0.1'}`).pathname)
  } catch {
    return sendText(res, 400, 'Bad Request')
  }

  if (pathname === '/') {
    res.writeHead(302, { Location: `${BASE_PATH}/` })
    return res.end()
  }
  if (pathname !== BASE_PATH && !pathname.startsWith(`${BASE_PATH}/`)) return notFound(res, req.method)

  const rel = pathname.slice(BASE_PATH.length) || '/'
  const file = (REPO_DATA_PREFIXES.some(prefix => rel.startsWith(prefix)) && resolveRepoData(rel)) || resolveStatic(rel)
  if (!file) return notFound(res, req.method)
  sendFile(res, req.method, 200, file)
}

const problems = layoutProblems()
if (problems.length) {
  for (const problem of problems) console.error(`[e2e static server] ${problem}`)
  process.exit(1)
}
if (args.check) {
  console.log(`[e2e static server] OK: export ${outDir}, data ${dataDir}`)
  process.exit(0)
}

const server = http.createServer(handle)
server.listen(port, '127.0.0.1', () => {
  console.log(`[e2e static server] http://127.0.0.1:${port}${BASE_PATH}/  (export: ${outDir}; data: ${dataDir})`)
})

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)))
}
