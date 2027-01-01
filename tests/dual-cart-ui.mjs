// T02. Two browsers submit before either sees the updated availability.
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'
const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const api = site.origin + '/api/v3/'
const submit = api + 'rental/bookings'
const expectedItems = { 1: 1, 2: 1 }
const gate = Promise.withResolvers()
const firstAccepted = Promise.withResolvers()
const first = process.env.FIRST
assert(['member', 'head'].includes(first))
const sent = new Set()
const errors = []
const browsers = []

const last = new WeakMap()
const button = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const press = async (p, name) => {
  const b = typeof name === 'string' ? button(p, name) : name
  await b.waitFor()
  await b.scrollIntoViewIfNeeded()
  const box = await b.boundingBox()
  const old = last.get(p)
  // Match tests/rental-ui.mjs: different controls may share a point on a phone.
  if (box) {
    const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    if (old && Math.hypot(point.x - old.x, point.y - old.y) < 35)
      await new Promise((resolve) => setTimeout(resolve, 470))
    last.set(p, point)
  }
  return p.viewportSize().width === 390 ? b.tap() : b.click()
}
const text = (p, name) => p.getByText(name, { exact: true }).first()
const target = 'Отправить заявку'
const tick = (p) => p.getByRole('checkbox', { name: /Ответственный за медиа/ }).first()
const short = 'Нужно 1 · доступно 0'
const isSubmit = (r) => r.url() === submit && r.request().method() === 'POST'
async function open(phone) {
  const role = phone ? 'member' : 'head'
  const browser = await (phone ? webkit : chromium).launch()
  browsers.push(browser)
  const p = await browser.newPage({
    viewport: phone ? { width: 390, height: 844 } : { width: 1280, height: 820 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: phone ? 'dark' : 'light',
    locale: 'ru-RU',
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(9500)
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('response', (r) => {
    if (r.status() >= 400 && !(isSubmit(r) && r.status() === 409))
      errors.push([role, r.status(), new URL(r.url()).pathname])
  })
  const x = { role, phone, p, who: await actor(role), requests: [], noStockUpdates: false }

  await p.route('**/*', async (r) => {
    const q = r.request()
    if (new URL(q.url()).origin !== site.origin) {
      errors.push('non-loopback attempt')
      return r.abort()
    }
    if (x.noStockUpdates && q.url() === api + 'planning') return r.abort()
    if (q.url() === submit && q.method() === 'POST') {
      x.requests.push(q.postDataJSON())
      if (x.requests.length === 1) {
        sent.add(role)
        if (sent.size === 2) gate.resolve()
        await gate.promise
        // Lose the first availability refresh in one direction. The last
        // successful plan still said "1 available" before the competing POST.
        if (role !== first && phone) x.noStockUpdates = true
        if (role !== first) await firstAccepted.promise
      }
    }
    return r.continue()
  })
  await p.goto(site.origin + '/?as=' + role + '#catalog')
  assert.equal(await p.locator('script[type=module]').getAttribute('src'), process.env.ASSET)
  const add = async (label) => press(p, 'Добавить · ' + label)
  await add('Sony α7 IV')
  await add('Sony 24–70 мм')
  await press(p, 'Корзина · 2')
  await press(p, p.locator('[data-day="2027-01-19"]').first())
  await press(p, p.locator('[data-day="2027-01-20"]').first())
  await text(p, 'На этот срок всё доступно').waitFor()
  await press(p, 'Перейти к оформлению')
  const title = phone ? 'Интервью · 390' : 'Лекция · 1280'
  const note = phone ? 'Сниму в аудитории, личная пометка А' : 'Принесу свет, личная пометка Б'
  const purpose = phone ? 'Интервью' : 'Видео'
  await p.locator('#field-title').fill(title)
  await p.locator('#field-org').selectOption({ index: 1 })
  const org = await p.locator('#field-org').inputValue()
  await press(p, purpose)
  await p.locator('#field-note').fill(note)
  await p.locator('#field-note').blur()
  if (phone) await press(p, tick(p))
  x.expected = { title, note, purpose, org, items: expectedItems, responsible: phone }
  await button(p, target).click({ trial: true })
  assert.equal(await p.locator('html').getAttribute('data-theme'), phone ? 'dark' : 'light')
  return x
}
async function send(x) {
  const [response] = await Promise.all([x.p.waitForResponse(isSubmit), press(x.p, target)])
  if (x.role === first) firstAccepted.resolve()
  x.result = await response.json()
  x.status = response.status()
}
async function checkForm(x) {
  const { p, expected } = x
  for (const field of ['title', 'note', 'org'])
    assert.equal(await p.locator('#field-' + field).inputValue(), expected[field])
  assert.equal(await button(p, expected.purpose).getAttribute('aria-pressed'), 'true')
  assert.equal(await tick(p).isChecked(), expected.responsible)
  const saved = await x.who('rental/draft')
  for (const [k, v] of Object.entries(expected)) assert.deepEqual(saved.data[k], v, k)
  assert.equal(saved.data.start, x.requests[0].start)
  assert.equal(saved.data.end, x.requests[0].end)
  assert.equal(saved.version, x.requests[0].draftVersion)
  assert.equal(await p.locator('.gear-line').count(), 2)
}
async function plan(x, n) {
  const { start, end } = x.requests[0]
  const data = await x.who('planning', { kind: 'equipment', start, end, items: expectedItems })
  const count = (id) => data.models.find((m) => m.id === id).available
  assert.equal(count(1), n)
  assert.equal(count(2), n + 2)
}
async function cancel(x) {
  await press(x.p, 'Отменить заявку')
  await press(x.p, x.p.locator('dialog .danger'))
  await text(x.p, 'Отменена').waitFor()
}
try {
  const participants = await Promise.all([open(true), open(false)])
  await Promise.all(participants.map(send))
  assert.equal(sent.size, 2)

  assert.deepEqual(participants.map((x) => x.status).sort(), [200, 409])
  const winner = participants.find((x) => x.status === 200),
    loser = participants.find((x) => x.status === 409)
  const { p } = loser
  assert.equal(winner.role, first)
  assert.equal(loser.result.code, 'STOCK_SHORTAGE')
  assert.equal(winner.requests.length, 1)
  assert.equal(loser.requests.length, 1)
  assert.equal(winner.result.number, 1)
  assert.equal((await winner.who('rental/draft')).data, null)
  const alert = loser.result.message
  assert.equal(typeof alert, 'string')
  const warnings = p.getByText(alert, { exact: true }).filter({ visible: true })
  if (loser.noStockUpdates) {
    await text(p, 'Количество не проверено.').waitFor()
    const warning = p.locator('.offline')
    await warning.waitFor()
    const header = await p.locator('.apphead').boundingBox()
    const bar = await warning.boundingBox()
    assert(bar.y >= header.y + header.height - 1, 'Предупреждение закрыло профиль участника')
    assert.doesNotMatch(await warning.innerText(), /чате бота/)
    assert.equal(await warnings.count(), 1)
    assert.equal(await text(p, 'Свободно 1 из 1').count(), 0)
    assert(await button(p, target).isDisabled())
    await checkForm(loser)
    loser.noStockUpdates = false
    await press(p, p.locator('.rent-page').getByRole('button', { name: 'Обновить', exact: true }))
  }
  await text(p, short).waitFor()
  assert.equal(await warnings.count(), 1)
  assert(await button(p, 'Изменить состав').isEnabled())
  assert(await button(p, 'Изменить время').isEnabled())
  assert(await button(p, target).isDisabled())
  await checkForm(loser)
  await plan(loser, 0)

  await cancel(winner)
  await plan(loser, 1)
  // No focus, navigation or input on the losing page until the final retry.
  await text(p, 'Свободно 1 из 1').waitFor()
  await text(p, 'Свободно 3 из 3').waitFor()
  await warnings.first().waitFor({ state: 'hidden', timeout: 4000 })
  assert.equal(await warnings.count(), 0)
  assert.equal(await text(p, short).count(), 0)
  assert(await button(p, target).isEnabled())

  await checkForm(loser)
  await send(loser)
  assert.equal(loser.status, 200)
  assert.equal(loser.result.number, 2)
  await p
    .getByRole('heading', { name: /^Техника №2/ })
    .first()
    .waitFor()
  assert.equal(loser.requests.length, 2)
  assert.deepEqual(loser.requests[0], loser.requests[1])
  assert.equal((await loser.who('rental/draft')).data, null)
  await plan(winner, 0)
  assert.deepEqual(errors, [])
  console.log(first, '· один резерв, корзина сохранена, после отмены предупреждение снято · OK')
} finally {
  gate.resolve()
  firstAccepted.resolve()
  await Promise.allSettled(browsers.map((b) => b.close()))
}
