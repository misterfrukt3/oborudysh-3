/** Two independent windows of the same synthetic member on a disposable loopback server. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert.equal(site.hostname, '127.0.0.1')
assert.equal(site.protocol, 'http:')
const engine = process.env.TEST_ENGINE
const browser = await (engine === 'webkit' ? webkit : chromium).launch()
const draft = site.origin + '/api/v3/rental/draft'
const operations = site.origin + '/api/v3/operations/'
const isWrite = (request) => request.url() === draft && request.method() === 'PUT'
const button = (p, name) => p.getByRole('button', { name, exact: true })
const press = (p, name) => button(p, name).press('Enter')
const quantity = (p, n) => p.getByText('1 поз. · ' + n + ' шт.', { exact: true }).waitFor()
const remove = 'Уменьшить · Sony α7 IV'
const reload = 'Загрузить актуальную версию'
const errors = []
let writes = 0
const intercept = new Map()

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
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('response', (res) => {
    if (res.status() >= 400 && !(isWrite(res.request()) && res.status() === 409)) errors.push(res.status())
  })
  await p.route('**/*', (route) => {
    const req = route.request()
    if (new URL(req.url()).origin !== site.origin) {
      errors.push('Внешняя сеть')
      return route.abort()
    }
    if (isWrite(req)) {
      writes++
      const next = intercept.get(p)
      if (next) {
        intercept.delete(p)
        return next(route)
      }
    }
    return route.continue()
  })
  await p.goto(site.origin + '/?as=member#' + path)
  return p
}

const waitWrite = (p) => p.waitForResponse((res) => isWrite(res.request()))
async function save(p, name, n) {
  const [res] = await Promise.all([waitWrite(p), press(p, name)])
  assert.equal(res.status(), 200)
  const { version, data } = res.request().postDataJSON()
  assert.deepEqual(data.items, { 1: n })
  const result = await res.json()
  assert.equal(result.version, version + 1)
  return result.version
}

async function snapshot(p) {
  // Ignore polling reads from the old document while the second window reloads.
  let ready = false
  p.once('framenavigated', () => {
    ready = true
  })
  const [res] = await Promise.all([
    p.waitForResponse((r) => ready && r.url() === draft && r.request().method() === 'GET'),
    p.reload(),
  ])
  assert.equal(res.status(), 200)
  return res.json()
}

try {
  const a = await open('model/1', true)
  const one = await save(a, 'Добавить в корзину · Sony α7 IV', 1)
  await press(a, 'Корзина · 1')
  await quantity(a, 1)
  const b = await open('gear-cart', false)
  await quantity(b, 1)

  // A has already sent the deletion. Only B's quantity update reaches the server first.
  let release
  const wait = new Promise((resolve) => {
    release = resolve
  })
  intercept.set(a, async (route) => {
    await wait
    await route.continue()
  })
  let two
  await a.bringToFront()
  try {
    const [req] = await Promise.all([a.waitForRequest(isWrite), press(a, remove)])
    assert.deepEqual(req.postDataJSON(), { version: one, data: null })
    await b.bringToFront()
    two = await save(b, 'Увеличить · Sony α7 IV', 2)
    assert.equal(two, one + 1)
    await quantity(b, 2)
    await a.bringToFront()
    const conflict = waitWrite(a)
    release()
    assert.equal((await conflict).status(), 409)
  } finally {
    release()
  }
  await a.getByText(/Корзину изменили на другом устройстве/).waitFor()
  await button(a, reload).waitFor()
  // Edits in an already conflicted tab retain their old base after two reloads.
  await a.reload()
  await button(a, reload).waitFor()
  await a.getByLabel('Дата · Выдача', { exact: true }).fill('19.01.2027')
  await a.reload()
  await button(a, reload).waitFor()
  assert.equal(await a.getByLabel('Дата · Выдача', { exact: true }).inputValue(), '19.01.2027')
  const fresh = await snapshot(b)
  assert.equal(fresh.version, two)
  assert.deepEqual(fresh.data.items, { 1: 2 })
  await press(a, reload)
  await quantity(a, 2)
  await button(a, reload).waitFor({ state: 'detached' })

  // Commit a second deletion, drop only the reply and recover its exact operation receipt.
  const reduced = await save(a, remove, 1)
  await quantity(a, 1)
  let committed
  intercept.set(a, async (route) => {
    const res = await route.fetch({ maxRedirects: 0 })
    committed = { status: res.status(), body: await res.json() }
    await route.abort()
  })
  const [receipt, deletion] = await Promise.all([
    a.waitForResponse((res) => res.url().startsWith(operations) && res.request().method() === 'GET'),
    a.waitForRequest(isWrite),
    press(a, remove),
  ])
  assert.deepEqual(deletion.postDataJSON(), { version: reduced, data: null })
  assert.equal(committed.status, 200)
  assert.equal(committed.body.version, reduced + 1)
  assert(receipt.url() === operations + deletion.headers()['idempotency-key'])
  assert.equal(receipt.status(), 200)
  assert.equal((await receipt.json()).version, committed.body.version)
  await button(a, 'Вернуть').waitFor()
  const cleared = await snapshot(b)
  assert.equal(cleared.data, null)
  assert.equal(cleared.version, committed.body.version)
  const restored = await save(a, 'Вернуть', 1)
  assert.equal(restored, cleared.version + 1)
  await quantity(a, 1)
  const final = await snapshot(b)
  assert.equal(final.version, restored)
  assert.deepEqual(final.data.items, { 1: 1 })
  await quantity(b, 1)
  assert.equal(writes, 6, 'На каждую правку приходится одна запись, включая конфликт и потерю ответа')
  // A confirmation opened on the home screen must not silently target a new revision.
  const home = await open('home', true)
  await press(home, 'Удалить черновик')
  await button(home, 'Удалить').waitFor()
  const changedAt = home.waitForResponse(
    async (r) =>
      r.url() === site.origin + '/api/v3/rental' &&
      r.status() === 200 &&
      (await r.json()).draft.version === restored + 1,
  )
  const afterEdit = await save(b, 'Увеличить · Sony α7 IV', 2)
  await home.bringToFront()
  await changedAt
  await home
    .getByText(/ · 2 шт\./)
    .first()
    .waitFor()
  assert.equal(
    await button(home, 'Удалить').count(),
    0,
    'Устаревшее подтверждение удаления осталось активным',
  )
  await home
    .getByText('Черновик изменился. Проверь состав перед удалением.', { exact: true })
    .first()
    .waitFor()
  const after = await snapshot(b)
  assert.equal(after.version, afterEdit)
  assert.deepEqual(after.data.items, { 1: 2 })
  assert.equal(writes, 7)
  assert.deepEqual(errors, [])
  console.log(engine, '· две корзины, конфликт удаления, потеря ответа и возврат вещи · OK')
} finally {
  await browser.close()
}
