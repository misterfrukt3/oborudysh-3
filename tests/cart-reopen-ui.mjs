/** A reopened cart must keep ownership of this tab's latest unsent changes. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert.equal(site.hostname, '127.0.0.1')
assert.equal(site.protocol, 'http:')
const engine = process.env.TEST_ENGINE
const browser = await (engine === 'webkit' ? webkit : chromium).launch()
const api = site.origin + '/api/v3/'
const draft = api + 'rental/draft'
const ops = api + 'operations/'
const isPut = (req) => req.url() === draft && req.method() === 'PUT'
const isGet = (res) => res.url() === draft && res.request().method() === 'GET'
const operation = (req) => ops + req.headers()['idempotency-key']
const add = 'Добавить в корзину · Sony α7 IV'
const less = 'Уменьшить · Sony α7 IV'
const retry = 'Повторить сохранение'
const button = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const press = (p, name) => button(p, name).press('Enter')
const field = (p, name) => p.getByLabel(name, { exact: true })
const flag = (p) => p.getByRole('checkbox', { name: /Ответственный за медиа/ }).first()
const qty = (p, n) => p.getByText('1 поз. · ' + n + ' шт.', { exact: true }).waitFor()
const errors = []
const missing = new Set()

async function open(path, phone) {
  const p = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1366, height: 900 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: phone ? 'dark' : 'light',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(20000)
  p.on('pageerror', (err) => errors.push(err.message))
  p.on('response', (res) => {
    if (res.status() >= 400 && !(res.status() === 404 && missing.has(res.url()))) errors.push(res.status())
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    errors.push('Внешняя сеть')
    return r.abort()
  })
  await p.goto(site.origin + '/?as=member#' + path)
  return p
}

async function save(p, name) {
  const [res] = await Promise.all([p.waitForResponse((r) => isPut(r.request())), press(p, name)])
  assert.equal(res.status(), 200)
  const { version, data } = res.request().postDataJSON()
  const receipt = await res.json()
  assert.equal(receipt.version, version + 1)
  return { version: receipt.version, data }
}

// The initial GET on opening the page precedes the receipt. Wait for the verification GET as well.
async function recovered(p, key, action) {
  let confirmed = false
  const [verified] = await Promise.all([
    p.waitForResponse((r) => {
      if (r.url() === key && r.status() === 200) confirmed = true
      return confirmed && isGet(r)
    }),
    action(),
  ])
  assert.equal(verified.status(), 200)
  return verified.json()
}

async function differentEmptyVersion() {
  const a = await open('gear-time', true)
  for (const [label, value] of [
    ['Дата · Выдача', '19.01.2027'],
    ['Время · Выдача', '14:35'],
    ['Дата · Возврат', '20.01.2027'],
    ['Время · Возврат', '16:40'],
  ])
    await field(a, label).fill(value)
  await button(a, 'Применить срок').click()
  await flag(a).press('Space')
  const first = await save(a, 'Добавить · Sony α7 IV')
  assert.equal(first.data.responsible, true)
  assert.equal(first.data.start, '2027-01-19T14:35:00+03:00')
  assert.equal(first.data.end, '2027-01-20T16:40:00+03:00')
  await press(a, 'Корзина · 1')
  await qty(a, 1)
  let interrupted = true
  let committed
  let failedReceipt = false
  await a.route(api + '**', async (route) => {
    const req = route.request()
    if (!interrupted) return route.fallback()
    if (isPut(req) && !committed) {
      const res = await route.fetch({ maxRedirects: 0 })
      committed = { status: res.status(), version: (await res.json()).version }
      return route.abort()
    }
    if (req.url().startsWith(ops)) {
      failedReceipt = true
      return route.abort()
    }
    if ([draft, api + 'changes', api + 'bootstrap'].includes(req.url())) return route.abort()
    return route.fallback()
  })
  const [deletion] = await Promise.all([a.waitForRequest(isPut), press(a, less)])
  await button(a, retry).waitFor()
  assert.deepEqual(deletion.postDataJSON(), { version: first.version, data: null })
  assert.equal(committed.status, 200)
  assert.equal(committed.version, first.version + 1)
  assert(failedReceipt)

  // Both server states are empty, but B's subsequent deletion supersedes A's time selection.
  const b = await open('model/1', false)
  const second = await save(b, add)
  assert.equal(second.version, committed.version + 1)
  await press(b, 'Корзина · 1')
  await qty(b, 1)
  const cleared = await save(b, less)
  assert.equal(cleared.data, null)
  assert.equal(cleared.version, second.version + 1)
  await a.bringToFront()
  a.once('framenavigated', () => {
    interrupted = false
  })
  const fresh = await recovered(a, operation(deletion), () => a.reload())
  assert.equal(fresh.data, null)
  assert.equal(fresh.version, cleared.version)
  await flag(a).waitFor()
  await button(a, 'Убрать срок').waitFor({ state: 'hidden' })
  assert.equal(await flag(a).isChecked(), false)
  for (const label of ['Дата · Выдача', 'Время · Выдача', 'Дата · Возврат', 'Время · Возврат'])
    assert.equal(await field(a, label).inputValue(), '', label)
  await a.close()
  await b.close()
  return cleared.version
}

async function reopen(p) {
  await press(p, 'Главная')
  await button(p, 'Удалить черновик').waitFor()
  await press(p, 'Продолжить')
  await p.locator('[data-screen="gear-cart"]').waitFor()
}

async function oldScreenReply(before) {
  const p = await open('model/1', false)
  let loads = 0
  p.on('load', () => {
    loads++
  })
  let release, report
  const pause = new Promise((resolve) => {
    release = resolve
  })
  const committed = new Promise((resolve) => {
    report = resolve
  })
  let first = true
  let unavailable = false
  await p.route(api + '**', async (route) => {
    const req = route.request()
    if (isPut(req) && first) {
      first = false
      const res = await route.fetch({ maxRedirects: 0 })
      report({ status: res.status(), version: (await res.json()).version })
      await pause
      return route.fulfill({ response: res })
    }
    // Keep navigation and the first reply working. Only the new edit cannot be saved.
    if (unavailable && isPut(req)) {
      missing.add(operation(req))
      return route.abort()
    }
    if (unavailable && req.url().startsWith(ops)) return route.abort()
    return route.fallback()
  })
  try {
    const [old] = await Promise.all([p.waitForRequest(isPut), press(p, add)])
    assert.equal(old.postDataJSON().version, before)
    const saved = await committed
    assert.equal(saved.status, 200)
    assert.equal(saved.version, before + 1)
    await press(p, 'Корзина · 1')
    await qty(p, 1)
    const current = await recovered(p, operation(old), () => reopen(p))
    assert.equal(current.version, saved.version)
    await qty(p, 1)
    await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
    unavailable = true
    const [newer] = await Promise.all([p.waitForRequest(isPut), press(p, 'Увеличить · Sony α7 IV')])
    await qty(p, 2)
    await button(p, retry).waitFor()
    assert.equal(newer.postDataJSON().version, saved.version)
    assert.deepEqual(newer.postDataJSON().data.items, { 1: 2 })

    const late = p.waitForResponse((r) => isPut(r.request()) && operation(r.request()) === operation(old))
    release()
    const oldReply = await late
    assert.equal(oldReply.status(), 200)
    assert.equal((await oldReply.json()).version, saved.version)
    assert.equal(await oldReply.finished(), null)
    // Let the old fetch promise settle before leaving the new screen. No time-based delay.
    await p.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))),
    )
    await reopen(p)
    await qty(p, 2)
    await button(p, retry).waitFor()
    unavailable = false
    const restored = await save(p, retry)
    assert.equal(restored.version, saved.version + 1)
    assert.deepEqual(restored.data.items, { 1: 2 })
    await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
    assert.equal(loads, 0, 'Оба возврата в корзину проходят без перезагрузки документа')
    const b = await open('gear-cart', true)
    await qty(b, 2)
    await b.close()
  } finally {
    release()
    await p.close()
  }
}

try {
  const before = await differentEmptyVersion()
  await oldScreenReply(before)
  assert.deepEqual(errors, [])
  console.log(engine, '· повторный вход после удаления и сохранность правки при позднем ответе · OK')
} finally {
  await browser.close()
}
