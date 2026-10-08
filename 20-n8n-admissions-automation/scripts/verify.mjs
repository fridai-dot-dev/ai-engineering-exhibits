#!/usr/bin/env node
// Imports this exhibit's workflows into n8n, runs each one manually from every
// trigger on its pinned synthetic data, and fails unless every run succeeds,
// every node executes, every expression resolves and each rule node returns
// its expected output.
// No credentials are needed and no request leaves the machine.
//
// Usage: N8N_BIN=/path/to/n8n node scripts/verify.mjs
//   N8N_BIN      defaults to "npx --yes n8n@<version in runs.json>"
//   VERIFY_HOME  reuse this n8n user folder instead of a temporary one
//   N8N_PORT     defaults to 5701
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { spawn, spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const read = (...p) => JSON.parse(fs.readFileSync(path.join(ROOT, ...p), 'utf8'))
const plan = read('scripts', 'runs.json')
const PORT = process.env.N8N_PORT ?? '5701'
const BASE = `http://localhost:${PORT}`
const BIN = (process.env.N8N_BIN ?? `npx --yes n8n@${plan.n8n}`).split(' ')
const OWNER = { email: 'verify@example.com', firstName: 'Verify', lastName: 'Run', password: 'Verify-Run-12345' }

const failures = []
const check = (ok, message) => { if (!ok) failures.push(message) }
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const canon = (v) => (Array.isArray(v) ? v.map(canon) : v && typeof v === 'object' ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])])) : v)
const same = (a, b) => JSON.stringify(canon(a)) === JSON.stringify(canon(b))
// Same keys and types all the way down; null matches anything.
const compat = (a, b) => {
  if (a === null || b === null) return true
  if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && (a.length === 0 || b.length === 0 || compat(a[0], b[0]))
  if (typeof a === 'object' || typeof b === 'object') return typeof a === typeof b && same(Object.keys(a).sort(), Object.keys(b).sort()) && Object.keys(a).every((k) => compat(a[k], b[k]))
  return typeof a === typeof b
}
// n8n stores execution data in the "flatted" format: an array of slots in
// which every string inside an object or array is the index of another slot.
function unflatten(text) {
  const slots = JSON.parse(text)
  const seen = new Map()
  const resolve = (i) => {
    const v = slots[i]
    if (v === null || typeof v !== 'object') return v
    if (seen.has(i)) return seen.get(i)
    const out = Array.isArray(v) ? [] : {}
    seen.set(i, out)
    for (const [k, x] of Object.entries(v)) out[k] = typeof x === 'string' ? resolve(Number(x)) : x
    return out
  }
  return resolve(0)
}

// ---- static checks: no n8n needed -----------------------------------------
const KEYS = ['connections', 'id', 'name', 'nodes', 'pinData', 'settings']
const LOGIC = new Set(['code', 'if', 'switch', 'filter', 'set', 'merge', 'splitOut', 'noOp', 'stickyNote'].map((s) => `n8n-nodes-base.${s}`))
const RETRY = new Set(['n8n-nodes-base.httpRequest', '@n8n/n8n-nodes-langchain.chainLlm', '@n8n/n8n-nodes-langchain.informationExtractor'])
const workflows = plan.workflows.map((w) => ({ ...w, data: read('workflows', w.file) }))
const handler = workflows.find((w) => w.errorHandler)
const contextShape = fs.existsSync(path.join(ROOT, 'expected', plan.contextShape)) ? read('expected', plan.contextShape) : []

for (const w of workflows) {
  const { data, file } = w
  check(same(Object.keys(data).sort(), KEYS), `${file}: top-level keys must be exactly ${KEYS.join(', ')}`)
  const names = data.nodes.map((n) => n.name)
  check(new Set(names).size === names.length, `${file}: node names must be unique`)
  check(w.errorHandler || data.settings.errorWorkflow === handler?.data.id, `${file}: must name the error handler as its error workflow`)
  // Model sub-nodes attach through a non-main connection and never run when their root is pinned.
  w.subNodes = new Set(Object.entries(data.connections).filter(([, c]) => Object.keys(c).some((k) => k !== 'main')).map(([name]) => name))
  for (const n of data.nodes) {
    const pinned = n.name in data.pinData
    if (LOGIC.has(n.type)) check(!pinned, `${file}: ${n.name} is a logic node and must not be pinned`)
    else if (!w.subNodes.has(n.name)) check(pinned, `${file}: ${n.name} calls out and must be pinned`)
    if (RETRY.has(n.type)) check(n.retryOnFail === true && n.maxTries === 3, `${file}: ${n.name} must retry three times`)
    for (const c of Object.values(n.credentials ?? {})) check(same(Object.keys(c).sort(), ['id', 'name']), `${file}: ${n.name} credential reference must hold only id and name`)
  }
  for (const { node, text } of w.mustContain ?? []) {
    const n = data.nodes.find((x) => x.name === node)
    check(n && JSON.stringify(n.parameters).includes(text), `${file}: ${node} must contain ${text}`)
  }
  for (const { node, path: keys, file: source } of w.textPins ?? []) {
    const want = fs.readFileSync(path.join(ROOT, source), 'utf8').trim()
    for (const item of data.pinData[node] ?? []) check(keys.reduce((a, k) => a?.[k], item.json) === want, `${file}: pinned ${node} text differs from ${source}`)
  }
  for (const { node, index, file: source } of w.jsonPins ?? []) {
    check(same(data.pinData[node]?.[index]?.json, read(source)), `${file}: pinned ${node} item ${index} differs from ${source}`)
  }
  if (w.contextPin) {
    for (const item of (data.pinData[w.contextPin] ?? []).filter((i) => i.json.found)) {
      const twin = contextShape.find((b) => b.contact.id === item.json.contact.id)
      check(contextShape.length > 0 && compat(item.json, contextShape[0]), `${file}: pinned ${w.contextPin} for contact ${item.json.contact.id} does not have the shape workflow 01 returns`)
      if (twin) check(same(item.json, twin), `${file}: pinned ${w.contextPin} for contact ${item.json.contact.id} differs from workflow 01's expected output`)
    }
  }
}

// ---- expressions inside pinned nodes ----------------------------------------
// A pinned node is not executed, so a run alone never evaluates the
// expressions in its settings. In the copy that is imported for the run, each
// pinned node gets a Set node beside it, fed by the same inputs and holding
// those expressions, so n8n's own engine evaluates them where the pinned node
// would have. The files in workflows/ are not changed.
const PROBE = 'Expressions of: '
const expressionsOf = (v, p = []) => (v !== null && typeof v === 'object' ? Object.entries(v).flatMap(([k, x]) => expressionsOf(x, [...p, k])) : typeof v === 'string' && v.startsWith('=') ? [[p.join('.'), v]] : [])
const pinnedExpressions = (data, n) => (n.name in data.pinData ? expressionsOf(n.parameters) : [])
function withProbes(data) {
  const copy = structuredClone(data)
  for (const n of data.nodes) {
    const found = pinnedExpressions(data, n)
    const feeds = Object.entries(data.connections).flatMap(([from, kinds]) => (kinds.main ?? []).flatMap((targets, out) => (targets ?? []).filter((t) => t.node === n.name).map((t) => [from, out, t.index])))
    if (!found.length || !feeds.length) continue
    copy.nodes.push({
      parameters: { assignments: { assignments: found.map(([, value], i) => ({ id: `e${i}`, name: `e${i}`, value, type: 'string' })) }, options: { ignoreConversionErrors: true } },
      type: 'n8n-nodes-base.set', typeVersion: 3.5, position: [n.position[0], n.position[1] + 160], id: `probe-${n.id}`, name: PROBE + n.name,
      ...(n.executeOnce ? { executeOnce: true } : {}),
    })
    for (const [from, out, index] of feeds) copy.connections[from].main[out].push({ node: PROBE + n.name, type: 'main', index })
  }
  return copy
}

// ---- live checks: import and run in a real n8n ------------------------------
const home = process.env.VERIFY_HOME ?? fs.mkdtempSync(path.join(os.tmpdir(), 'n8n-verify-'))
fs.mkdirSync(home, { recursive: true })
// The task-runner broker gets its own port so a second local n8n does not collide with this one.
const env = { ...process.env, N8N_USER_FOLDER: home, N8N_PORT: PORT, N8N_RUNNERS_BROKER_PORT: String(Number(PORT) + 1000), N8N_DIAGNOSTICS_ENABLED: 'false', N8N_VERSION_NOTIFICATIONS_ENABLED: 'false', N8N_SECURE_COOKIE: 'false' }
const cli = (...args) => spawnSync(BIN[0], [...BIN.slice(1), ...args], { env, encoding: 'utf8' })
// For commands that run while the server is up. Blocking the event loop for
// longer than n8n's five-second keep-alive would leave the next request on a
// connection the server has already closed.
const cliAsync = (...args) => new Promise((resolve) => {
  const child = spawn(BIN[0], [...BIN.slice(1), ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] })
  let output = ''
  for (const stream of [child.stdout, child.stderr]) stream.on('data', (chunk) => { output += chunk })
  child.once('exit', (status) => resolve({ status, output }))
})

const version = cli('--version').stdout.trim().split('\n').pop()
if (version !== plan.n8n && process.env.ALLOW_VERSION_DRIFT !== '1') {
  if (!process.env.VERIFY_HOME) fs.rmSync(home, { recursive: true, force: true })
  console.error(`FAIL: n8n ${version} is not the pinned ${plan.n8n}. Set ALLOW_VERSION_DRIFT=1 to try anyway.`)
  process.exit(1)
}

// Keep the tail of n8n's own output so a failure can say what the server was doing.
const serverLog = []
let serverExit = null
// Its own process group, because a launcher such as npx does not pass signals
// on to the n8n it started; stopping the group stops both.
const server = spawn(BIN[0], [...BIN.slice(1), 'start'], { env, stdio: ['ignore', 'pipe', 'pipe'], detached: true })
for (const stream of [server.stdout, server.stderr]) {
  stream.on('data', (chunk) => {
    serverLog.push(...String(chunk).split('\n').filter(Boolean))
    serverLog.splice(0, Math.max(0, serverLog.length - 30))
  })
}
server.once('exit', (code, signal) => { serverExit = { code, signal } })
const signalServer = (signal) => {
  try {
    process.kill(-server.pid, signal)
  } catch {
    server.kill(signal) // no process groups on this platform, or the group has already gone
  }
}
const listening = async () => {
  try {
    await fetch(`${BASE}/healthz`)
    return true
  } catch {
    return false
  }
}
const stop = async () => {
  signalServer('SIGTERM')
  // n8n allows itself 30 seconds to shut down.
  for (let i = 0; i < 45 && (await listening()); i++) await sleep(1000)
  if (await listening()) signalServer('SIGKILL')
  for (const stream of [server.stdout, server.stderr]) stream.destroy()
  if (!process.env.VERIFY_HOME) fs.rmSync(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 })
}
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    await stop()
    process.exit(130)
  })
}

try {
  // A first boot runs every migration, so allow ten minutes.
  let cookie = null
  const json = { 'content-type': 'application/json' }
  for (let i = 0; i < 300 && !cookie; i++) {
    await sleep(2000)
    try {
      // A fresh folder needs the owner created; a reused one needs a login.
      let res = await fetch(`${BASE}/rest/owner/setup`, { method: 'POST', headers: json, body: JSON.stringify(OWNER) })
      if (!res.ok) res = await fetch(`${BASE}/rest/login`, { method: 'POST', headers: json, body: JSON.stringify({ emailOrLdapLoginId: OWNER.email, password: OWNER.password }) })
      if (res.ok) cookie = res.headers.getSetCookie().map((c) => c.split(';')[0]).find((c) => c.startsWith('n8n-auth='))
    } catch {
      // Not listening yet; keep waiting.
    }
  }
  if (!cookie) throw new Error('n8n did not become ready within ten minutes')

  const staging = fs.mkdtempSync(path.join(os.tmpdir(), 'n8n-verify-import-'))
  for (const w of workflows) fs.writeFileSync(path.join(staging, w.file), JSON.stringify(withProbes(w.data)))
  const imported = await cliAsync('import:workflow', '--separate', `--input=${staging}`)
  fs.rmSync(staging, { recursive: true, force: true })
  if (imported.status !== 0) throw new Error(`import failed: ${imported.output}`)

  const headers = { ...json, cookie }
  const api = async (p, init) => (await (await fetch(`${BASE}${p}`, { ...init, headers })).json()).data
  const run = async (id, trigger) => {
    const workflowData = await api(`/rest/workflows/${id}`)
    const started = await api(`/rest/workflows/${id}/run`, { method: 'POST', body: JSON.stringify({ workflowData, triggerToStartFrom: { name: trigger } }) })
    if (!started?.executionId) return { status: 'rejected', result: { runData: {} } }
    for (let i = 0; i < 240; i++) {
      await sleep(500)
      const e = await api(`/rest/executions/${started.executionId}`)
      if (e && !['new', 'running'].includes(e.status)) return { status: e.status, result: unflatten(e.data).resultData }
    }
    return { status: 'timeout', result: { runData: {} } }
  }

  for (const w of workflows) {
    const ran = new Set()
    let first = null
    for (const trigger of w.runs) {
      const { status, result } = await run(w.data.id, trigger)
      check(status === 'success', `${w.file} from "${trigger}": ${status}${result.error ? ` (${result.error.message})` : ''}`)
      for (const [name, runs] of Object.entries(result.runData)) if (runs.every((r) => r.executionStatus === 'success')) ran.add(name)
      for (const n of w.data.nodes) {
        const resolved = (result.runData[PROBE + n.name] ?? []).flatMap((r) => r.data?.main?.[0] ?? [])
        pinnedExpressions(w.data, n).forEach(([setting], i) => resolved.forEach((item, k) => check(item.json[`e${i}`] != null, `${w.file} from "${trigger}": ${n.name} setting ${setting} resolved to nothing for item ${k}`)))
      }
      first ??= result
    }
    const runnable = w.data.nodes.filter((n) => n.type !== 'n8n-nodes-base.stickyNote' && !w.subNodes.has(n.name))
    for (const n of runnable) check(ran.has(n.name), `${w.file}: ${n.name} never executed`)
    for (const [node, file] of Object.entries(w.expect ?? {})) {
      const got = (first.runData[node]?.[0]?.data?.main?.[0] ?? []).map((i) => i.json)
      check(same(got, read('expected', file)), `${w.file}: ${node} output differs from expected/${file}`)
    }
    console.log(`${w.file}: ${w.runs.length} run(s), ${[...ran].filter((name) => runnable.some((n) => n.name === name)).length}/${runnable.length} nodes executed`)
  }
} catch (error) {
  const cause = error.cause ? ` (${error.cause.code ?? error.cause.message})` : ''
  const died = serverExit ? `; n8n had already exited with code ${serverExit.code}, signal ${serverExit.signal}` : ''
  failures.push(`${error.message}${cause}${died}`)
  console.error('Last output from n8n:')
  for (const line of serverLog) console.error(`  | ${line}`)
} finally {
  await stop()
}

if (failures.length) {
  console.error(`FAIL: ${failures.length} problem(s) on n8n ${version}`)
  for (const f of failures) console.error(`  - ${f}`)
  process.exit(1)
}
console.log(`PASS: ${workflows.length} workflow(s) on n8n ${version}`)
process.exit(0)
