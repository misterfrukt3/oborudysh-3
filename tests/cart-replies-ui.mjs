/** Real draft commits, interrupted replies and out-of-order reads on disposable loopback only. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert.equal(site.hostname, '127.0.0.1')
assert.equal(site.protocol, 'http:')
const engine = process.env.TEST_ENGINE
const browser = await (engine === 'webkit' ? webkit : chromium).launch()
const api = site.origin + '/api/v3/'
const draft = api + 'rental/draft'
const isPut = (req) => req.url() === draft && req.method() === 'PUT'
const isGet = (res) => res.url() === draft && res.request().method() === 'GET'
const add = 'Добавить в корзину · Sony α7 IV'
const less = 'Уменьшить · Sony α7 IV'
const button = (p, name) => p.getByRole('button', { name, exact: true })
const press = (p, name) => button(p, name).press('Enter')
const qty = (p, n) => p.getByText('1 поз. · ' + n + ' шт.', { exact: true })
const empty = (p) =>
  p.getByText('В корзине пока пусто. Выбери технику или начни с набора.', { exact: true })
const errors = []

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
    if (res.status() >= 400 && !(isPut(res.request()) && res.status() === 409)) errors.push(res.status())
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    errors.push('Внешняя сеть')
    return r.abort()
  })
  await p.goto(site.origin + '/?as=member#' + path)
  return p
}

async function snapshot(p) {
  let navigated = false
  p.once('framenavigated', () => {
    navigated = true
  })
  const [res] = await Promise.all([p.waitForResponse((r) => navigated && isGet(r)), p.reload()])
  assert.equal(res.status(), 200)
  return res.json()
}

async function save(p, name, before, n) {
  const [res] = await Promise.all([p.waitForResponse((r) => isPut(r.request())), press(p, name)])
  assert.equal(res.status(), 200)
  const { version, data } = res.request().postDataJSON()
  assert.equal(version, before)
  assert.deepEqual(data.items, { 1: n })
  assert.equal((await res.json()).version, before + 1)
}

async function lostCreation(editedInB) {
  const a = await open('model/1', true)
  await button(a, add).waitFor()
  // First write commits. Neither its reply nor the receipt or background reads can reach A.
  let interrupted = true
  let created
  let receipts = 0
  await a.route(api + '**', async (route) => {
    const req = route.request()
    if (!interrupted) return route.fallback()
    if (isPut(req) && !created) {
      const res = await route.fetch({ maxRedirects: 0 })
      created = { status: res.status(), version: (await res.json()).version }
      return route.abort()
    }
    if (req.url().startsWith(api + 'operations/')) {
      receipts++
      return route.abort()
    }
    if ([draft, api + 'changes', api + 'bootstrap'].includes(req.url())) return route.abort()
    return route.fallback()
  })
  await press(a, add)
  await button(a, 'Повторить сохранение').waitFor()
  await press(a, 'Корзина · 1')
  await qty(a, 1).waitFor()
  await button(a, 'Повторить сохранение').waitFor()
  assert.equal(created.status, 200)
  assert(receipts > 0, 'Квитанция первой записи также должна быть недоступна')
  await a.context().setOffline(true)
  await a.waitForFunction(() => !navigator.onLine)
  await press(a, less)
  await empty(a).waitFor()

  const b = await open('gear-cart', false)
  await qty(b, 1).waitFor()
  if (editedInB) {
    await save(b, 'Увеличить · Sony α7 IV', created.version, 2)
    await qty(b, 2).waitFor()
  }
  await a.bringToFront()
  interrupted = false
  if (editedInB) {
    await a.context().setOffline(false)
    // A may display the newer draft right away or ask for an explicit reload.
    const reload = button(a, 'Загрузить актуальную версию')
    await reload.or(qty(a, 2)).first().waitFor()
    if (await reload.isVisible()) await reload.press('Enter')
    await qty(a, 2).waitFor()
  } else {
    const [cleared] = await Promise.all([
      a.waitForResponse(
        (r) => isPut(r.request()) && r.status() === 200 && r.request().postDataJSON().data === null,
      ),
      a.context().setOffline(false),
    ])
    assert.equal(cleared.request().postDataJSON().version, created.version)
    assert.equal((await cleared.json()).version, created.version + 1)
    await empty(a).waitFor()
  }
  await a.locator('.offline').waitFor({ state: 'hidden' })
  const fresh = await snapshot(b)
  assert.equal(fresh.version, created.version + 1, 'Только одна правка после неподтверждённой записи')
  if (editedInB) {
    assert.deepEqual(fresh.data.items, { 1: 2 })
    await qty(b, 2).waitFor()
  } else {
    assert.equal(fresh.data, null)
    await empty(b).waitFor()
  }
  await a.close()
  await b.close()
  return fresh.version
}

async function lateDeletion(before) {
  // B's two cameras from the previous case are the starting cart. A removes the whole line.
  const a = await open('gear-cart', true)
  await qty(a, 2).waitFor()
  let release, committed
  const pause = new Promise((resolve) => {
    release = resolve
  })
  const reached = new Promise((resolve) => {
    committed = resolve
  })
  await a.route(draft, async (route) => {
    if (!isPut(route.request())) return route.fallback()
    const res = await route.fetch({ maxRedirects: 0 })
    committed({ status: res.status(), body: await res.json() })
    await pause
    return route.fulfill({ response: res })
  })
  try {
    const [req] = await Promise.all([a.waitForRequest(isPut), press(a, 'Удалить · Sony α7 IV')])
    assert.deepEqual(req.postDataJSON(), { version: before, data: null })
    const deletion = await reached
    assert.equal(deletion.status, 200)
    assert.equal(deletion.body.version, before + 1)
    await empty(a).waitFor()
    const b = await open('model/1', false)
    const observed = a.waitForResponse(
      async (res) => isGet(res) && res.status() === 200 && (await res.json()).version === before + 2,
    )
    await save(b, add, before + 1, 1)
    await a.bringToFront()
    const latest = await observed
    assert.deepEqual((await latest.json()).data.items, { 1: 1 })
    // Give React the completed read before the older acknowledgement, without sleeping.
    await a.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))),
    )
    const reply = a.waitForResponse((r) => isPut(r.request()))
    release()
    const old = await reply
    assert.equal(old.status(), 200)
    assert.equal((await old.json()).version, before + 1)
    await qty(a, 1).waitFor()
    assert.equal(await button(a, 'Загрузить актуальную версию').count(), 0)
    const fresh = await snapshot(b)
    assert.equal(fresh.version, before + 2)
    assert.deepEqual(fresh.data.items, { 1: 1 })
    // The next real edit must use the visible quantity and the newest server version.
    await a.bringToFront()
    await save(a, 'Увеличить · Sony α7 IV', before + 2, 2)
    await qty(a, 2).waitFor()
    await b.close()
  } finally {
    release()
    await a.close()
  }
}

try {
  await lostCreation(false)
  const latest = await lostCreation(true)
  await lateDeletion(latest)
  assert.deepEqual(errors, [])
  console.log(engine, '· потеря ответа и квитанции, правка в другом окне и задержанное подтверждение · OK')
} finally {
  await browser.close()
}
