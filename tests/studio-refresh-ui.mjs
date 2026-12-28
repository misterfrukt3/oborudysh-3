/** A staff change while the applicant is physically pressing Next. No fabricated responses. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const base = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
const senior = await actor('senior')
const author = await actor('member')
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const room = '626'
const at = (time) => '2027-01-19T' + time + ':00+03:00'

async function pressDuringRefresh(scenario) {
  const blocked = scenario === 'occupied'
  const edit = scenario === 'edit'
  const page = await browser.newPage({
    viewport: { width: 1366, height: 840 },
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    timezoneId: 'Europe/Moscow',
    colorScheme: blocked ? 'light' : 'dark',
  })
  page.setDefaultTimeout(15000)
  page.on('pageerror', (err) => errors.push(err.message))
  await page.route('**/*', (r) => {
    const url = new URL(r.request().url())
    if (url.origin !== base.origin || url.pathname === '/api/v3/rental/bookings') {
      errors.push('Неожиданный запрос')
      return r.abort()
    }
    return r.continue()
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.goto(base.origin + '/?as=member#studio/626')
  await button('Завтра').press('Enter')
  await button('Студия 626 · свободно 09:00 – 21:30').press('Enter')
  const url = base.origin + '/api/v3/planning'
  await Promise.all([
    page.waitForResponse(
      (res) =>
        res.url() === url && Date.parse(res.request().postDataJSON().end) === Date.parse(at('19:00')),
    ),
    page.getByLabel('Время · Конец').fill('19:00'),
  ])
  const next = button('Далее')
  await next.click({ trial: true })
  const gate = Promise.withResolvers()
  await page.route(url, async (r) => {
    await gate.promise
    await r.fallback()
  })
  let checked
  const detail = page.getByRole('heading', { name: 'Бронь студии 626', exact: true })
  try {
    await next.hover()
    await page.mouse.down()
    const [req] = await Promise.all([
      page.waitForRequest(url),
      senior('rental/blocks', {
        room: blocked ? room : '628',
        start: at(edit ? '16:00' : '13:00'),
        end: at(edit ? '17:00' : '14:00'),
        reason: 'Учебная настройка зала',
      }),
    ])
    assert.equal(req.postDataJSON().kind, room)
    assert.equal(Date.parse(req.postDataJSON().end), Date.parse(at('19:00')))
    await page.mouse.up()
    await button('Проверяем время…').waitFor()
    assert.equal(await detail.count(), 0)
    if (edit) await page.getByLabel('Время · Конец').fill('15:00')
    checked = page.waitForResponse(url)
  } finally {
    gate.resolve()
  }
  const plan = await (await checked).json()
  if (blocked) {
    assert.match(plan.error, /уже занято/)
    await page.getByText(plan.error, { exact: true }).first().waitFor()
    assert.equal(await detail.count(), 0)
    assert(await next.isDisabled())
    assert.equal(await page.getByLabel('Время · Конец').inputValue(), '19:00')
  } else if (edit) {
    await next.click({ trial: true })
    assert.equal(await detail.count(), 0)
    assert.equal(await page.getByLabel('Время · Конец').inputValue(), '15:00')
    await next.click()
    await detail.waitFor()
    await page.getByText('Москва · 6 ч', { exact: true }).first().waitFor()
  } else {
    assert.equal(plan.error, '')
    await detail.waitFor()
    await page.getByText('Москва · 10 ч', { exact: true }).first().waitFor()
  }
  await page.close()
}
try {
  await pressDuringRefresh('free')
  await pressDuringRefresh('edit')
  await pressDuringRefresh('occupied')
  assert.equal((await author('rental')).total, 0)
  assert.deepEqual(errors, [])
  console.log(engine, '· обновление студии во время нажатия, правка, свободное и занятое окно · OK')
} finally {
  await browser.close()
}
