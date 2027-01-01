/** Переходы по кнопкам напоминаний. Реальные действия синтетических актёров на временной БД. */
import assert from 'node:assert/strict'
import { realpathSync, utimesSync } from 'node:fs'
import { basename, join } from 'node:path'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
assert.equal(site, 'http://127.0.0.1:' + new URL(site).port)
const clock = realpathSync(process.env.TEST_CLOCK)
assert(clock.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
assert.equal(basename(clock), engine + '.clock')
const at = (time) => '2027-01-18T' + time + ':00+03:00'
function jump(time) {
  const t = Date.parse(at(time)) / 1000
  utimesSync(clock, t, t)
}
jump('15:00')
const [owner, admin] = await Promise.all(['member', 'senior'].map(actor))
const { rules } = await owner('bootstrap')
const work = (r) => 'work/' + r.number
const booking = (r) => 'booking/' + r.number
const current = (r) => owner(work(r))
const arrival = (r) => owner('reports/arrival/' + r.number)
async function reserve(kind, from, until) {
  const r = await owner('rental/bookings', {
    kind,
    title: 'Закрытая репетиция ' + kind,
    org: 'Media BMSTU',
    start: at(from),
    end: at(until),
    ...(kind === 'equipment' ? { items: { 3: 1 } } : {}),
  })
  await admin('rental/' + booking(r), { action: 'approve_take', version: r.version })
  const card = await current(r)
  assert.equal(card.status, 'approved')
  return card
}
const gear = await reserve('equipment', '15:15', '19:30')
const first = await reserve('626', '15:30', '16:30')
const second = await reserve('628', '16:45', '18:30')
assert.equal(new Set([gear, first, second].map((r) => r.displayNo)).size, 1)

const browser = await { chromium, webkit }[engine].launch()
const errors = []
const api = site + '/api/v3/'
const exact = (page, name) => page.getByRole('button', { name, exact: true })
const title = (page, name) => page.getByRole('heading', { level: 1, name, exact: true })
const destination = (page, name) => page.waitForURL((u) => u.hash === '#' + name)

async function surface(mobile) {
  const theme = mobile === (engine === 'webkit') ? 'light' : 'dark'
  const page = await browser.newPage({
    viewport: mobile ? { width: 320, height: 680 } : { width: 1366, height: 840 },
    isMobile: mobile,
    hasTouch: mobile,
    colorScheme: theme,
    timezoneId: 'America/New_York',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  const writes = []
  page.setDefaultTimeout(16000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== site) {
      errors.push('Внешний запрос')
      return route.abort()
    }
    if (
      request.method() === 'POST' &&
      /^\/api\/v3\/(work\/|reports\/arrival|rental\/booking|talk\/chat\/)/.test(url.pathname)
    )
      writes.push({ path: url.pathname.slice('/api/v3/'.length), body: request.postDataJSON() })
    return route.continue()
  })
  let visit = 0
  const open = async (card, action, who = 'member') => {
    const path = 'visit/' + card.number + '/' + action + '/' + card.version
    // Запуск из уведомления открывает приложение с нуля. Telegram дописывает параметры в хеш.
    const response = page.waitForResponse((r) => r.url() === api + work(card))
    await page.goto(site + '/?as=' + who + '&open=' + ++visit + '#' + path + '&tgWebAppVersion=8.0')
    return response
  }
  const fit = async () => {
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
    await page.evaluate(() => document.fonts.ready)
    const overflow = await page
      .locator('body,.work,.wk,.panel,.modal-body,.wk-photos,button')
      .evaluateAll((nodes) =>
        nodes.filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2).map((x) => x.className),
      )
    assert.deepEqual(overflow, [])
    assert.deepEqual(writes, [], 'По открытию ссылки нельзя отправлять команду')
  }
  const show = async (card, action) => {
    assert.equal((await open(card, action)).status(), 200)
    if (action === 'rules') {
      const rule = rules.find((r) => r.id === card.kind)
      await title(page, 'Правила студии').waitFor()
      await page.getByText(rule.body, { exact: true }).waitFor()
      await page.getByText('Редакция ' + rule.version, { exact: true }).waitFor()
    } else if (action === 'arrival') {
      const modal = page.getByRole('dialog', { name: /^Опаздываю · / })
      await modal.getByLabel('Когда будешь, мск').waitFor()
      assert(await exact(modal, 'Сообщить время').isDisabled())
    } else if (action === 'delay') {
      await title(page, 'Задерживаюсь').waitFor()
      await page.getByLabel('Буду на месте, мск').waitFor()
      assert.equal(await page.locator('.wk details[open]').count(), 1)
    } else if (action === 'submit') {
      await title(page, 'Сдать студию').waitFor()
      await page.locator('.wk-photos input[multiple]').waitFor({ state: 'attached' })
      assert(await exact(page, 'Отправить на проверку').isDisabled())
    } else {
      assert.equal(action, 'dispute')
      await destination(page, 'chat/' + card.number)
      await page.locator('.tk-dialog textarea').waitFor()
      assert.equal(await page.locator('.tk-dialog textarea').inputValue(), '')
      assert.equal((await owner('talk/chat/' + card.number)).messages.length, 0)
    }
    if (action !== 'dispute') await page.getByText(card.title, { exact: true }).waitFor()
    await fit()
  }
  const stale = async (card, action) => {
    if (action) await open(card, action)
    else await page.evaluate(() => window.dispatchEvent(new Event('pageshow')))
    await destination(page, booking(card))
    if (action)
      await page
        .getByText('Условия изменились. Проверь актуальную карточку брони.', { exact: true })
        .first()
        .waitFor()
    await title(page, 'Моя бронь').waitFor()
    assert.equal(await page.locator('dialog[open],.wk-photos,.tk-dialog').count(), 0)
    assert.deepEqual(writes, [])
  }
  const outsider = async (card, action, staff = false) => {
    const response = await open(card, action, staff ? 'admin' : 'manual')
    if (staff) {
      // У сотрудника есть доступ к рабочей карточке, но отправлять за автора нельзя.
      assert.equal(response.status(), 200)
      await page.getByText('Это действие доступно автору брони.', { exact: true }).waitFor()
    } else {
      assert.equal(response.status(), 404)
      assert(!(await response.text()).includes(card.title))
      await page.getByText('Эта страница недоступна.', { exact: true }).first().waitFor()
    }
    assert(!(await page.locator('body').innerText()).includes(card.title))
    assert.equal(await page.locator('dialog[open],.wk-photos,.tk-dialog,.wk').count(), 0)
    await fit()
  }
  const send = async (card, label, action, time) => {
    const forecast = action === 'arrival'
    const path = forecast ? 'reports/arrival' : work(card)
    const field = page.getByLabel(forecast ? 'Когда будешь, мск' : 'Буду на месте, мск')
    await field.fill(at(time).slice(0, 16))
    assert.deepEqual(writes, [])
    const receipt = page.waitForResponse((r) => r.url() === api + path && r.request().method() === 'POST')
    const button = exact(page, label)
    if (mobile) await button.tap()
    else await button.click()
    assert.equal((await receipt).status(), 200)
    await destination(page, booking(card))
    await title(page, 'Моя бронь').waitFor()
    const body = forecast
      ? { number: card.number, version: card.version, arrival: at(time) }
      : { action: 'eta', version: card.version, eta: at(time) }
    assert.deepEqual(writes.splice(0), [{ path, body }])
    const fresh = await current(card)
    assert.equal(fresh.version, card.version + 1)
    for (const key of ['start', 'end', 'status']) assert.equal(fresh[key], card[key])
    return fresh
  }
  return { page, show, stale, outsider, send }
}

try {
  const views = await Promise.all([surface(true), surface(false)])
  const [phone, desktop] = views
  const both = (card, action) => Promise.all(views.map((view) => view.show(card, action)))
  await both(first, 'rules')
  await both(second, 'rules')
  await phone.stale(first, 'submit') // До начала сдавать ещё рано, хотя версия та же.
  await desktop.stale(gear, 'delay')
  await both(gear, 'arrival')
  await exact(desktop.page.getByRole('dialog'), 'Закрыть').click()
  await destination(desktop.page, booking(gear))
  assert.equal((await arrival(gear)).arrival, null)
  await both(first, 'arrival')
  assert.equal((await arrival(first)).arrival, null)
  const predicted = await phone.send(first, 'Сообщить время', 'arrival', '15:42')
  assert.equal(Date.parse((await arrival(first)).arrival), Date.parse(at('15:42')))
  await desktop.stale(first) // В открытой вкладке версия тоже устарела.
  await desktop.stale(first, 'arrival')
  await phone.stale(first, 'rules')
  await desktop.outsider(second, 'rules')
  await phone.outsider(gear, 'arrival')

  jump('15:20')
  await admin(work(gear), {
    action: 'issue',
    version: gear.version,
    units: [{ model: 3, id: 6, number: 1 }],
  })
  const issued = await current(gear)
  assert.equal(issued.status, 'issued')
  await both(issued, 'dispute')
  await desktop.outsider(issued, 'dispute')
  await phone.outsider(issued, 'delay')
  await both(issued, 'delay')
  const late = await desktop.send(issued, 'Сообщить куратору', 'eta', '19:50')
  assert.equal((await admin(work(late))).log[0].event, 'Ожидаемое время возврата')
  await phone.stale(issued)
  await phone.stale(issued, 'delay')
  await desktop.stale(issued, 'dispute')
  assert.equal((await current(late)).version, late.version)

  jump('16:20')
  await both(predicted, 'submit')
  await phone.outsider(predicted, 'submit')
  await desktop.outsider(predicted, 'submit', true)
  assert.equal((await current(predicted)).submitted, null)
  // В открытой форме истёк срок, но никто не менял бронь или версию данных.
  await desktop.show(predicted, 'arrival')
  const before = await owner('bootstrap')
  jump('16:50')
  assert.equal((await owner('bootstrap')).revision, before.revision)
  assert.equal((await arrival(predicted)).available, false)
  await desktop.stale(predicted)
  await admin(work(second), { action: 'open', version: second.version })
  const opened = await current(second)
  assert.equal(opened.status, 'issued')
  await both(opened, 'submit')
  assert.deepEqual(await current(opened), opened)
  await desktop.stale(second, 'submit')
  assert.deepEqual(errors, [])
  console.log(engine, '· пять переходов из уведомлений, обе студии, версии, автор, телефон и ПК · OK')
} finally {
  await browser.close()
}
