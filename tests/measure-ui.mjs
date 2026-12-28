/** Measure a real prebuilt local client. node tests/measure-ui.mjs --runs 7 */
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { lstatSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { cpus, platform, arch, release, totalmem } from 'node:os'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { parseArgs } from 'node:util'
import { chromium, webkit } from 'playwright'

const { values } = parseArgs({
  options: { runs: { type: 'string', default: '7' }, engine: { type: 'string', default: 'both' } },
})
const runs = Number(values.runs)
assert(Number.isInteger(runs) && runs >= 1 && runs <= 100)
assert(['both', 'chromium', 'webkit'].includes(values.engine))
assert(lstatSync('tmp').isDirectory())
const targets = {
  first: 2000,
  repeat: 1000,
  homeToMine: 100,
  mineToHome: 100,
  activeCard: 500,
  archiveCard: 500,
  submit: 1000,
}
const scenarios = [
  { engine: chromium, width: 390, height: 844, theme: 'light', mobile: true },
  { engine: webkit, width: 1366, height: 768, theme: 'dark', mobile: false },
]
function fingerprint() {
  const hash = createHash('sha256')
  for (const name of readdirSync('dist-pilot', { recursive: true }).sort()) {
    const file = join('dist-pilot', name)
    if (lstatSync(file).isDirectory()) continue
    assert(lstatSync(file).isFile())
    hash.update(name).update(readFileSync(file))
  }
  return hash.digest('hex')
}
const html = readFileSync('dist-pilot/index.html', 'utf8')
assert(html.includes('data-mode="local"'))
const build = html.match(/src="\/assets\/(index-[^"]+\.js)"/)?.[1]
assert(build, 'No local build')
const report = {
  build,
  sha256: fingerprint(),
  start: new Date().toISOString(),
  host: {
    platform: platform(),
    arch: arch(),
    kernel: release(),
    cpu: cpus()[0].model,
    logical: cpus().length,
    ramGiB: Math.round(totalmem() / 2 ** 30),
    node: process.version,
    playwright: JSON.parse(readFileSync('node_modules/playwright/package.json', 'utf8')).version,
  },
  runs,
  targets,
  results: [],
}
const output = join(mkdtempSync('tmp/measure-ui-'), 'report.json')
const save = () => writeFileSync(output, JSON.stringify(report, null, 2) + '\n')
console.log(build, output)

// Injection only observes readiness and input. Do not intercept requests with page.route:
// that would disable the browser's HTTP cache on the second visit.
function probe() {
  if (location.protocol !== 'http:') return
  const root = location.origin + '/api/v3/'
  const state = (window.pilotTiming = { armed: null, result: null })
  const run = (goal, start) => {
    const { screen, id, title, submit, login } = goal
    const detail = id ? 'rental/booking/' + id : null
    const paths = [
      'talk/counters',
      ...(login ? ['session', 'bootstrap'] : []),
      ...(screen === 'home' ? ['rental'] : screen === 'mine' ? ['planning'] : [detail, 'rental/policy']),
      ...(submit ? ['rental/bookings'] : []),
    ]
    let firstFrame
    function ready() {
      if (document.readyState !== 'complete' || document.fonts.status !== 'loaded') return false
      const app = document.querySelector('[data-screen]')
      if (app?.dataset.screen !== screen || app.querySelector('main .loading')) return false
      const main = app.querySelector('main')
      if (!main || !main.querySelector('h1')?.getClientRects().length) return false
      if (
        !paths.every((path) =>
          performance
            .getEntriesByName(root + path)
            .some((e) => e.startTime >= start - 1 && e.responseEnd > 0),
        )
      )
        return false
      if (screen === 'home')
        return (
          main.querySelectorAll('.summary-card:not(:disabled)').length === 3 &&
          !!main.querySelector('.launch-gear:not(:disabled)') &&
          Array.from(main.querySelectorAll('img')).every((e) => e.complete && e.naturalWidth)
        )
      if (screen === 'mine')
        return main.querySelectorAll('.my-grid .summary-card:not(:disabled)').length === 4
      return (
        !!main.querySelector('.rent-page') &&
        Array.from(main.querySelectorAll('h2')).some((h) => h.textContent === title) &&
        (!submit || main.querySelector('.bk-detail-head')?.textContent.includes('На проверке'))
      )
    }
    function frame() {
      if (ready()) {
        const now = performance.now()
        if (firstFrame !== undefined) {
          state.result = { ms: now - start, readyFrameMs: firstFrame - start }
          return
        }
        firstFrame = now
      } else firstFrame = undefined
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  }
  addEventListener(
    'pointerdown',
    (event) => {
      if (!state.armed || !event.isTrusted) return
      const goal = state.armed
      state.armed = null
      run(goal, performance.now())
    },
    true,
  )
  run({ screen: 'home', login: true }, 0)
}

async function start() {
  const child = spawn(resolve('.venv/bin/python'), ['-B', '-m', 'tools.measure_ui'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const lines = createInterface({ input: child.stdout })
  const stop = async () => {
    lines.close()
    if (child.exitCode === null && child.signalCode === null) {
      child.kill('SIGTERM')
      await once(child, 'exit')
    }
  }
  try {
    const line = await Promise.race([
      once(lines, 'line').then((v) => v[0]),
      once(child, 'exit').then(() => {
        throw Error('Local server exited')
      }),
    ])
    const { origin, ...fixture } = JSON.parse(line)
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    assert.equal(fixture.closedPerUser, 1000)
    assert.equal(fixture.threads, 3000)
    return { origin, fixture, stop }
  } catch (e) {
    await stop()
    throw e
  }
}

async function trial(browser, config) {
  const { origin, fixture, stop } = await start()
  const { width, height, mobile, theme } = config
  const errors = [],
    data = { server: fixture, times: {}, visits: [] }
  let context, page, responses
  const button = (name) =>
    page
      .getByRole('button', { name, exact: typeof name === 'string' })
      .filter({ visible: true })
      .first()
  async function finish(name) {
    await page.waitForFunction(() => window.pilotTiming?.result)
    const timing = await page.evaluate(() => window.pilotTiming.result)
    assert(timing.ms > 0 && timing.ms >= timing.readyFrameMs)
    if (name) data.times[name] = timing
  }
  async function open(name) {
    responses = []
    page = await context.newPage()
    page.on('pageerror', (e) => errors.push(e.message))
    await page.goto(origin + '/?as=member', { waitUntil: 'commit' })
    await finish(name)
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
    assert.equal(await page.evaluate(() => innerWidth), width)
    const entry = responses.find((r) => new URL(r.url()).pathname === '/assets/' + build)
    const api = responses.filter((r) => new URL(r.url()).pathname.startsWith('/api/v3/'))
    const payload = await Promise.all(api.map((r) => r.json()))
    const rental = payload[api.findIndex((r) => r.url().endsWith('/rental'))]
    const counters = payload[api.findIndex((r) => r.url().endsWith('/talk/counters'))]
    assert.equal(rental.total, 4)
    assert.equal(rental.items.length, 3)
    assert(rental.items.every((r) => !r.closed && Object.values(fixture.active).includes(r.number)))
    assert(!JSON.stringify(payload).includes('Архив '))
    assert(!Object.keys(counters.bookings).some((n) => Number(n) <= fixture.closed))
    assert(!api.some((r) => r.url().endsWith('/planning')))
    const stats = await page.evaluate(() => {
      const assets = performance
        .getEntriesByType('resource')
        .filter((e) => e.name.startsWith(location.origin + '/assets/'))
      return {
        assets: assets.length,
        transferBytes: assets.reduce((n, e) => n + (e.transferSize || 0), 0),
      }
    })
    data.visits.push({
      ...stats,
      cacheControl: entry?.headers()['cache-control'] ?? null,
      active: rental.total,
      visible: rental.items.length,
    })
  }
  async function hit(target, goal, name) {
    const element = typeof target === 'string' ? button(target) : target
    await element.evaluate((e) => e.scrollIntoView({ block: 'nearest', behavior: 'instant' }))
    // Keep the application's duplicate-tap guard out of the measured interval.
    await page.waitForTimeout(475)
    if (goal)
      await page.evaluate((goal) => {
        window.pilotTiming.result = null
        window.pilotTiming.armed = goal
      }, goal)
    if (mobile) await element.tap()
    else await element.click()
    if (goal) await finish(name)
  }
  async function card(element, name) {
    const title = await element.locator('b').innerText()
    const displayNo = Number((await element.innerText()).match(/№(\d+)/)?.[1])
    assert(displayNo)
    // The test fixture uses distinct titles. Resolve the permanent link from
    // the already loaded page, without adding requests to the measured client.
    const lists = responses.filter((r) => /\/api\/v3\/(planning|rental)$/.test(r.url()))
    for (const list of lists.reverse()) {
      const row = (await list.json()).items?.find((r) => r.title === title)
      if (!row) continue
      assert.equal(row.displayNo, displayNo)
      assert(Number.isInteger(row.number))
      await hit(element, { screen: 'booking/' + row.number, id: row.number, title }, name)
      return
    }
    assert.fail('Card not found in the loaded booking lists')
  }
  try {
    context = await browser.newContext({
      viewport: { width, height },
      colorScheme: theme,
      timezoneId: 'Europe/Moscow',
      isMobile: mobile,
      hasTouch: mobile,
      serviceWorkers: 'block',
    })
    context.setDefaultTimeout(9000)
    await context.addInitScript(probe)
    context.on('request', (req) => {
      const u = new URL(req.url())
      if (u.origin !== origin && u.protocol !== 'data:') errors.push('Unexpected request origin')
    })
    context.on('response', (r) => {
      if (r.status() >= 400) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
      responses.push(r)
    })
    await open('first')
    await page.close()
    await open('repeat')
    for (const warm of [true, false]) {
      await hit('Мои брони', { screen: 'mine' }, warm ? null : 'homeToMine')
      await hit('Главная', { screen: 'home' }, warm ? null : 'mineToHome')
    }
    await card(page.locator('.summary-card').first(), 'activeCard')
    await hit('Мои брони', { screen: 'mine' })
    await hit('История')
    const cards = page.locator('.my-grid .summary-card')
    await cards.nth(19).waitFor()
    assert.equal(await cards.count(), 20)
    await hit('Показать ещё')
    await cards.nth(39).waitFor()
    assert.equal(await cards.count(), 40)
    const selected = cards.nth(34)
    await selected.evaluate((e) => e.scrollIntoView({ block: 'center' }))
    const offset = await page.locator('.work').evaluate((e) => e.scrollTop)
    await card(selected, 'archiveCard')
    await hit('Назад')
    await cards.nth(39).waitFor()
    await button('Показать ещё').waitFor()
    await page.waitForFunction((y) => Math.abs(document.querySelector('.work').scrollTop - y) < 2, offset)
    assert.equal(await cards.count(), 40)
    assert(offset > 100)
    data.archiveRestored = true
    await hit('Главная', { screen: 'home' })
    await hit(page.locator('.launch-626'))
    await hit('Следующая неделя')
    await hit(page.locator('[data-studio-day="2027-01-26"]'))
    await hit(button(/Студия 626 · свободно 09:00/))
    await page.getByLabel('Время · Конец').fill('15:00')
    await hit('Далее')
    const title = 'Проверка скорости отправки'
    await page.locator('#field-title').fill(title)
    await page.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await hit('Белый фон')
    const id = fixture.closed + Object.keys(fixture.active).length + 1
    await hit('Отправить заявку', { screen: 'booking/' + id, id, title, submit: true }, 'submit')
    const receipt = responses.filter(
      (r) => r.url().endsWith('/rental/bookings') && r.request().method() === 'POST',
    )
    assert.equal(receipt.length, 1)
    assert.equal((await receipt[0].json()).number, id)
    assert.deepEqual(errors, [])
    return data
  } catch (e) {
    if (page && !page.isClosed())
      console.error(
        'State',
        await page
          .evaluate(() => ({
            screen: document.querySelector('[data-screen]')?.dataset.screen,
            heading: document.querySelector('h1')?.textContent,
            cardCount: document.querySelectorAll('.summary-card').length,
            waiting: window.pilotTiming?.armed,
            ready: window.pilotTiming?.result,
            APIs: [
              ...new Set(
                performance
                  .getEntriesByType('resource')
                  .map((e) => new URL(e.name).pathname)
                  .filter((p) => p.startsWith('/api/')),
              ),
            ],
          }))
          .catch(() => null),
        errors,
      )
    throw e
  } finally {
    try {
      await context?.close()
    } finally {
      await stop()
    }
  }
}

function summary(trials) {
  return Object.fromEntries(
    Object.entries(targets).map(([name, target]) => {
      const sorted = trials.map((t) => t.times[name].ms).sort((a, b) => a - b)
      const mid = Math.floor(sorted.length / 2)
      const median = (sorted[mid] + sorted[Math.floor((sorted.length - 1) / 2)]) / 2
      return [
        name,
        {
          medianMs: +median.toFixed(2),
          worstMs: +sorted.at(-1).toFixed(2),
          late: sorted.filter((t) => t > target).length,
          targetMs: target,
        },
      ]
    }),
  )
}

// Reject any off-origin traffic without disabling the HTTP cache for local requests.
const sink = createServer((socket) => socket.destroy())
sink.listen(0, '127.0.0.1')
await once(sink, 'listening')
try {
  for (const { engine, ...config } of scenarios) {
    if (!['both', engine.name()].includes(values.engine)) continue
    const browser = await engine.launch({
      proxy: { server: 'http://127.0.0.1:' + sink.address().port, bypass: '127.0.0.1,localhost' },
    })
    try {
      const result = { engine: engine.name(), version: browser.version(), ...config, trials: [] }
      report.results.push(result)
      for (let i = 1; i <= runs; i++) {
        assert.equal(fingerprint(), report.sha256, 'Build changed')
        const measured = await trial(browser, config)
        assert.equal(fingerprint(), report.sha256, 'Build changed')
        result.trials.push(measured)
        console.log(
          result.engine,
          i,
          Object.fromEntries(Object.entries(measured.times).map(([n, t]) => [n, Math.round(t.ms)])),
        )
        save()
      }
      result.stats = summary(result.trials)
      console.table(result.stats)
    } finally {
      await browser.close()
    }
  }
  report.end = new Date().toISOString()
  report.stableServer =
    new Set(report.results.flatMap((r) => r.trials.map((t) => t.server.source))).size === 1
  save()
  console.log(output)
} finally {
  sink.close()
}
