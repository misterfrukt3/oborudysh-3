/** Two-step changes on an isolated local roster. Real commands, no mocked responses. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const phone = engine === 'webkit'
const [senior, member, guest] = await Promise.all(['senior', 'member', 'new'].map(actor))
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
async function press(parent, name) {
  const b = button(parent, name)
  await b.waitFor()
  if (phone) {
    await b.page().waitForTimeout(460)
    await b.tap()
  } else await b.press('Enter')
}
async function fit(modal) {
  assert.deepEqual(
    await modal.evaluate((el) =>
      [el, ...el.querySelectorAll('fieldset,.subcard,button,.check')]
        .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2)
        .map((x) => x.className),
    ),
    [],
  )
}
async function enroll() {
  for (const action of ['start', 'accept']) {
    const boot = await guest('bootstrap')
    const body = { action, version: boot.me.version }
    if (action === 'accept') body.versions = Object.fromEntries(boot.rules.map((r) => [r.id, r.version]))
    await guest('registration/actions', body)
  }
  const { me } = await guest('bootstrap')
  await guest('registration/actions', {
    action: 'submit',
    scenario: 'manual',
    version: me.version,
    data: { last: 'Проверочная', first: 'Лада', org: ['Media BMSTU'], unit: ['Дизайн'], level: 'Стажёр' },
  })
  return me.id
}
try {
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
    colorScheme: phone ? 'dark' : 'light',
  })
  page.setDefaultTimeout(12000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  const path = 'people/' + (await member('bootstrap')).me.id
  const card = await senior(path)
  await senior(path + '/actions', {
    action: 'manual',
    version: card.version,
    reason: 'Сверено',
    token: card.sync.manualToken,
  })
  await page.goto(site.origin + '/?as=senior#' + path)
  await button(page, 'Изменить уровень').waitFor()
  assert.equal(await button(page, 'Удалить профиль').count(), 0)
  await press(page, 'Изменить уровень')
  const modal = page.getByRole('dialog')
  await modal.getByRole('radio', { name: 'Стажёр' }).check()
  await press(modal, 'Показать последствия')
  await modal.getByText('Станут недоступны', { exact: false }).waitFor()
  await fit(modal)
  assert((await modal.innerText()).includes('Sony α7S III'))
  assert.equal((await member('bootstrap')).me.profile.level, 'Активист')
  await modal.locator('#field-reason').fill('Изменение личного уровня')
  const booking = await member('rental/bookings', {
    kind: 'equipment',
    title: 'Съёмка',
    org: 'Media BMSTU',
    items: { 4: 1 },
    start: '2027-01-19T13:00:00+03:00',
    end: '2027-01-19T15:00:00+03:00',
  })
  const changed = page.waitForResponse((r) => r.url().endsWith(path + '/actions') && r.status() === 409)
  await press(modal, 'Подтвердить изменение')
  await changed
  await modal.getByText('Проверь последствия', { exact: false }).waitFor()
  await press(modal, 'Показать последствия')
  await modal.getByText('Техника №' + booking.number, { exact: false }).waitFor()
  await fit(modal)
  await press(modal, 'Подтвердить изменение')
  await modal.waitFor({ state: 'hidden' })
  assert.equal((await member('bootstrap')).me.profile.level, 'Стажёр')
  const uid = await enroll()
  await page.goto(site.origin + '/?as=senior&view=delete#people/' + uid)
  await press(page, 'Удалить профиль')
  const remove = button(modal, 'Удалить навсегда')
  assert(await remove.isDisabled())
  await modal.getByRole('radio', { name: 'Тестовый профиль' }).check()
  await modal.locator('#field-reason').fill('Тестовая регистрация')
  assert(await remove.isDisabled())
  await modal.getByRole('checkbox').check()
  await fit(modal)
  await press(modal, 'Удалить навсегда')
  await page.waitForURL((url) => url.hash === '#people')
  await modal.waitFor({ state: 'hidden' })
  const boot = await (await actor('new'))('bootstrap')
  assert.equal(boot.stage, 'intro')
  assert(boot.needsConsent && !boot.me.verified && !boot.application)
  assert.deepEqual(errors, [])
  console.log(
    engine,
    '· предпросмотр, устаревшие данные, новая бронь, подтверждение удаления и повторный вход · OK',
  )
} finally {
  await browser.close()
}
