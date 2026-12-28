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
  await duringRefresh(true)
  await duringRefresh(false)
  console.log(
    engine,
    '· обновление остатка при нажатии, сохранение при конфликте, единственная отправка · OK',
  )
} finally {
  await browser.close()
}
