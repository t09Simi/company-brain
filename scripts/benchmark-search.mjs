import { execFileSync } from 'node:child_process'
import { Agent, request as httpRequest } from 'node:http'
import { performance } from 'node:perf_hooks'

const baseUrl = 'http://127.0.0.1:8000'
const email = 'ravi@example.test'
const password = process.env.CB14_RAVI_PASSWORD ?? 'CompanyBrainDemo-2026'
const targetMs = 500
const warmupRounds = 5
const measuredRounds = 40
const timeoutMs = 5_000
const agent = new Agent({ keepAlive: true, maxSockets: 1 })

const workloads = [
  {
    endpoint: '/api/v1/projects',
    resultField: 'name',
    censusQuery: 'page_size=1',
    cases: [
      { query: 'q=python', expected: ['AI Onboarding Assistant', 'Usage Reports'] },
      { query: 'q=onboarding', expected: ['AI Onboarding Assistant'] },
      { query: 'q=python&skill=sql', expected: ['AI Onboarding Assistant'] },
    ],
  },
  {
    endpoint: '/api/v1/opportunities',
    resultField: 'title',
    censusQuery: 'status=all&page_size=1',
    cases: [
      { query: 'q=python', expected: ['Build an onboarding checklist', 'Build a Python usage dashboard'] },
      { query: 'q=onboarding', expected: ['Build an onboarding checklist', 'Plan the next onboarding sprint'] },
      { query: 'q=python&skill=sql', expected: ['Build an onboarding checklist'] },
    ],
  },
]

async function request(path, { method = 'GET', headers = {}, body } = {}) {
  try {
    const response = await new Promise((resolve, reject) => {
      const outgoing = httpRequest(new URL(path, baseUrl), {
        agent,
        method,
        headers,
        signal: AbortSignal.timeout(timeoutMs),
      }, resolve)
      outgoing.once('error', reject)
      outgoing.end(body)
    })

    const chunks = []
    for await (const chunk of response) chunks.push(chunk)
    return { status: response.statusCode, headers: response.headers, body: Buffer.concat(chunks) }
  } catch (error) {
    throw new Error(method + ' ' + path + ' failed. ' + error.message, { cause: error })
  }
}

function requireStatus(response, expected, path) {
  if (response.status !== expected) {
    throw new Error(path + ' returned HTTP ' + response.status + ', expected ' + expected + '.')
  }
}

async function signIn() {
  const path = '/auth/login'
  const body = JSON.stringify({ email, password })
  const response = await request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
    body,
  })
  requireStatus(response, 204, path)
  const cookie = response.headers['set-cookie']?.find(value => value.startsWith('session='))
  const csrfToken = response.headers['x-csrf-token']
  if (!cookie || !csrfToken) throw new Error('Sign-in did not return the session cookie and CSRF token.')
  return { headers: { Cookie: cookie.split(';', 1)[0] }, csrfToken }
}

function readPage(response, path, expectedPageSize) {
  requireStatus(response, 200, path)
  let page
  try {
    page = JSON.parse(response.body.toString('utf8'))
  } catch {
    throw new Error(path + ' returned invalid JSON.')
  }
  if (!Array.isArray(page?.items) || !Number.isInteger(page.total) ||
      page.page !== 1 || page.page_size !== expectedPageSize ||
      page.items.length !== Math.min(page.total, expectedPageSize)) {
    throw new Error(path + ' returned an unexpected search page.')
  }
  return page
}

async function measure(workload, scenario, headers) {
  const path = workload.endpoint + '?' + scenario.query
  const start = performance.now()
  const response = await request(path, { headers })
  const elapsedMs = performance.now() - start

  const page = readPage(response, path, 10)
  const names = new Set(page.items.map(item => item?.[workload.resultField]))
  for (const expected of scenario.expected) {
    if (!names.has(expected)) throw new Error(path + ' did not return seeded result "' + expected + '".')
  }
  return elapsedMs
}

function summarize(samples) {
  const ordered = [...samples].sort((a, b) => a - b)
  const rank = percentile => ordered[Math.ceil(percentile * ordered.length) - 1]
  return { p50: rank(0.50), p95: rank(0.95), max: ordered.at(-1) }
}

async function benchmark() {
  const revision = execFileSync('git', ['rev-parse', '--short', 'HEAD'], { encoding: 'utf8' }).trim()
  const session = await signIn()
  try {
    const counts = []
    for (const workload of workloads) {
      const path = workload.endpoint + '?' + workload.censusQuery
      const page = readPage(await request(path, { headers: session.headers }), path, 1)
      if (workload.resultField === 'title' && page.profile_empty !== false) {
        throw new Error('Ravi has no matching profile data. Run the opportunity seed before benchmarking.')
      }
      counts.push(page.total)
    }

    const samples = workloads.map(() => [])
    for (let round = 0; round < warmupRounds + measuredRounds; round++) {
      for (const [index, workload] of workloads.entries()) {
        for (const scenario of workload.cases) {
          const elapsedMs = await measure(workload, scenario, session.headers)
          if (round >= warmupRounds) samples[index].push(elapsedMs)
        }
      }
    }

    console.log('Revision ' + revision + ' | ' + email + ' | ' + new Date().toISOString())
    console.log('Ravi can see ' + counts[0] + ' projects and ' + counts[1] + ' opportunities (all statuses).')
    console.log(warmupRounds + ' warm-ups and ' + measuredRounds + ' samples per case. p95 target < ' + targetMs + ' ms.')

    const results = workloads.map((workload, index) => {
      const { p50, p95, max } = summarize(samples[index])
      return {
        Endpoint: workload.endpoint,
        Samples: samples[index].length,
        'p50 (ms)': p50.toFixed(2),
        'p95 (ms)': p95.toFixed(2),
        'Max (ms)': max.toFixed(2),
        Result: p95 < targetMs ? 'PASS' : 'FAIL',
      }
    })
    console.table(results)
    if (results.some(result => result.Result === 'FAIL')) process.exitCode = 1
  } finally {
    const path = '/auth/logout'
    try {
      const response = await request(path, {
        method: 'POST',
        headers: { ...session.headers, 'X-CSRF-Token': session.csrfToken },
      })
      requireStatus(response, 204, path)
    } catch (error) {
      console.error('Benchmark sign-out failed. ' + error.message)
      process.exitCode = 1
    }
  }
}

try {
  await benchmark()
} catch (error) {
  console.error('Benchmark did not complete. ' + error.message)
  process.exitCode = 1
} finally {
  agent.destroy()
}
