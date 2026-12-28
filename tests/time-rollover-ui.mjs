/** The same revision spans a minute, a tab wake-up and midnight in Moscow. */
import assert from 'node:assert/strict'
import { utimesSync, realpathSync } from 'node:fs'
import { basename, join } from 'node:path'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
assert(site.protocol === 'http:' && site.hostname === '127.0.0.1')
const marker = realpathSync(process.env.TEST_CLOCK)
assert(marker.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
assert.equal(basename(marker), engine + '.clock')
function jump(day, time) {
  const ms = Date.parse('2027-01-' + day + 'T' + time + ':00+03:00')
  utimesSync(marker, ms / 1000, ms / 1000)
}
const here = site.origin
const browser = await { chromium, webkit }[engine].launch()
const mobile = engine === 'webkit'
const errors = []
async function open(hash) {
  const p = await browser.newPage({
    viewport: mobile ? { width: 320, height: 680 } : { width: 1366, height: 800 },
    colorScheme: mobile ? 'light' : 'dark',
    hasTouch: mobile,
    isMobile: mobile,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    timezoneId: 'America/New_York',
  })
  p.setDefaultTimeout(15500)
  p.on('pageerror', (e) => errors.push(e.message))
  await p.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== here || url.pathname === '/api/v3/rental/bookings') {
      errors.push('Неожиданный запрос')
      return route.abort()
    }
    return route.continue()
  })
  await p.goto(here + '/?as=' + hash)
  return p
}
const ok = (p, name) => p.waitForResponse((r) => r.url() === here + '/api/v3/' + name && r.ok())
const button = (p, name) => p.getByRole('button', { name, exact: true }).first()
const slot = (p, start) => p.locator('button[aria-label^="Студия 626 · свободно ' + start + ' "]')
try {
  const room = await open('member#studio/626')
  await slot(room, '15:00').waitFor()
  const start = room.getByLabel('Время · Начало', { exact: true })
  const end = room.getByLabel('Время · Конец', { exact: true })
  const next = button(room, 'Далее')
  await next.click({ trial: true })
  assert.equal(await start.inputValue(), '15:00')
  await end.fill('18:30')
  await next.click({ trial: true })
  const before = await (await ok(room, 'changes')).json()
  jump(18, '15:01')
  await slot(room, '15:01').waitFor()
  assert.equal(await slot(room, '15:00').count(), 0)
  assert.equal((await (await ok(room, 'changes')).json()).revision, before.revision)
  // Preserve entered input and flag that the start time now needs fixing.
  assert.equal(await end.inputValue(), '18:30')
  assert.equal(await start.inputValue(), '15:00')
  assert(await next.isDisabled())
  jump(18, '15:03')
  await room.evaluate(() => window.dispatchEvent(new Event('pageshow')))
  await slot(room, '15:03').waitFor()
  assert.equal(await end.inputValue(), '18:30')
  await room.close()

  jump(18, '23:59')
  const admin = await open('senior#admin')
  await admin.locator('.admin-today button:enabled').first().waitFor()
  const changes = await (await ok(admin, 'changes')).json()
  const overview = ok(admin, 'tasks/overview')
  jump(19, '00:00')
  assert.equal((await (await overview).json()).date, '2027-01-19')
  assert.equal((await (await ok(admin, 'changes')).json()).revision, changes.revision)
  await admin.locator('.admin-today button').first().click()
  await admin.waitForURL(/#day\/2027-01-19\/issue$/)
  await admin.getByLabel('Дата плана', { exact: true }).waitFor({ state: 'attached' })
  assert.equal(await admin.getByLabel('Дата плана', { exact: true }).inputValue(), '2027-01-19')
  await admin.close()

  const people = await open('senior#people')
  const filters = people.getByRole('group', { name: 'Быстрые фильтры участников' })
  const selected = filters.getByRole('button', { name: 'Архив', exact: true })
  await button(people, 'Показать все фильтры').click()
  assert.equal(await button(people, 'Свернуть фильтры').getAttribute('aria-expanded'), 'true')
  await selected.click()
  await button(people, 'Показать все фильтры').waitFor()
  assert.equal(await selected.getAttribute('aria-pressed'), 'true')
  assert(
    await selected.evaluate((b) => {
      const r = b.getBoundingClientRect()
      const rail = b.parentElement.getBoundingClientRect()
      return r.left >= rail.left - 1 && r.right <= rail.right + 1
    }),
    'Выбранный фильтр виден и после сворачивания',
  )
  assert.deepEqual(errors, [])
  console.log(engine, '· время студии без записи, пробуждение, полночь МСК и фильтры участников · OK')
} finally {
  await browser.close()
}
