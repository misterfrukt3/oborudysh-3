/** A revision can land between pressing and releasing Submit. Only loopback is reachable. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const member = await actor('member')
const colleague = await actor('head')
const api = site.origin + '/api/v3/'
const period = (day) => ({
  start: '2027-01-' + day + 'T13:00:00+03:00',
  end: '2027-01-' + day + 'T17:00:00+03:00',
})

async function duringCartRefresh() {
  const page = await browser.newPage({
    viewport: { width: 320, height: 640 },
    isMobile: true,
    hasTouch: true,
    serviceWorkers: 'block',
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'reduce',
  })
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  page.setDefaultTimeout(20000)
  await page.route('**/*', (r) => {
    const req = r.request()
    if (new URL(req.url()).origin !== site.origin) return r.abort()
    if (req.url() === api + 'rental/bookings' && req.method() === 'POST') errors.push('early submit')
    return r.continue()
  })
  const data = {
    title: 'Смена в студии',
    org: 'Media BMSTU',
    items: { 1: 2 },
    ...period(22),
  }
  const draft = await member('rental/draft')
  await member('rental/draft', { version: draft.version, data }, 'PUT')
  await page.goto(site.origin + '/?as=member#gear-cart')
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Изменить').first().click()
  await page.getByText('На этот срок всё доступно', { exact: true }).waitFor()
  const proceed = button('Перейти к оформлению')
  const gate = Promise.withResolvers()
  const started = Promise.withResolvers()
  const plan = api + 'planning'
  await page.route(
    plan,
    async (r) => {
      started.resolve(r.request().postDataJSON())
      await gate.promise
      await r.fallback()
    },
    { times: 1 },
  )
  try {
    await proceed.hover()
    await page.mouse.down()
    const [recheck] = await Promise.all([
      Promise.race([started.promise, page.waitForTimeout(10000).then(() => null)]),
      colleague('rental/bookings', {
        ...data,
        title: 'Съёмка на другую камеру',
        kind: 'equipment',
        items: { 3: 1 },
        draftVersion: (await colleague('rental/draft')).version,
      }),
    ])
    assert.deepEqual(recheck?.items, data.items)
    assert.equal(Date.parse(recheck.start), Date.parse(data.start))
    assert(await proceed.isEnabled(), 'Проверка того же состава отключила переход к оформлению')
    await page.mouse.up()
    gate.resolve()
    await page.getByRole('heading', { name: 'Детали и отправка', exact: true }).waitFor()
    assert.equal(await page.locator('#field-title').inputValue(), data.title)
    assert.deepEqual((await member('rental/draft')).data.items, data.items)
    assert.deepEqual(errors, [])
  } finally {
    gate.resolve()
    await page.close()
  }
}

async function duringRefresh(conflict) {
  const page = await browser.newPage({
    viewport: conflict ? { width: 320, height: 680 } : { width: 1366, height: 840 },
    colorScheme: conflict ? 'dark' : 'light',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    timezoneId: 'Europe/Moscow',
  })
  const errors = []
  const writes = []
  page.setDefaultTimeout(14000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (route) => {
    const req = route.request()
    if (new URL(req.url()).origin !== site.origin) {
      errors.push('Неожиданный внешний запрос')
      return route.abort()
    }
    if (req.url() === api + 'rental/bookings' && req.method() === 'POST') writes.push(req)
    return route.continue()
  })
  const data = {
    title: 'Запись на две камеры',
    org: 'Media BMSTU',
    items: { 1: 2 },
    ...period(conflict ? 19 : 20),
  }
  const draft = await member('rental/draft')
  await member('rental/draft', { version: draft.version, data }, 'PUT')
  await page.goto(site.origin + '/?as=member#gear-details')
  const submit = page.getByRole('button', { name: 'Отправить заявку', exact: true })
  await submit.click({ trial: true })
  const plan = api + 'planning'
  const gate = Promise.withResolvers()
  await page.route(plan, async (route) => {
    await gate.promise
    await route.fallback()
  })
  try {
    await submit.hover()
    await page.mouse.down()
    const [recheck] = await Promise.all([
      page.waitForRequest(plan),
      colleague('rental/bookings', {
        ...data,
        title: 'Другая запись',
        kind: 'equipment',
        ...period(conflict ? 19 : 21),
        draftVersion: (await colleague('rental/draft')).version,
      }),
    ])
    assert.equal(Date.parse(recheck.postDataJSON().start), Date.parse(data.start))
    assert(await submit.isEnabled(), 'Фоновая проверка отключила кнопку под пальцем')
    const [response] = await Promise.all([page.waitForResponse(api + 'rental/bookings'), page.mouse.up()])
    assert.equal(writes.length, 1)
    if (conflict) {
      assert.equal(response.status(), 409)
      assert.equal((await member('rental/draft')).data.title, data.title)
      assert.equal(await page.locator('#field-title').inputValue(), data.title)
    } else {
      assert.equal(response.status(), 200)
      await page
        .getByRole('heading', { name: /^Техника №/ })
        .first()
        .waitFor()
      assert.equal((await member('rental/draft')).data, null)
    }
  } finally {
    gate.resolve()
    await page.close()
  }
  assert.deepEqual(errors, [])
}

try {
  await duringCartRefresh()
  await duringRefresh(true)
  await duringRefresh(false)
  console.log(
    engine,
    '· обновление остатка при нажатии, сохранение при конфликте, единственная отправка · OK',
  )
} finally {
  await browser.close()
}
