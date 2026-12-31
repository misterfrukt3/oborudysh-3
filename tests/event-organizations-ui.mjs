/** A confirmed free-text affiliation is an organizer, not a permission or a generic label. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const phone = process.env.TEST_ENGINE === 'webkit'
const engine = phone ? webkit : chromium
const member = await actor('member')
const reviewer = await actor('senior')
const club = 'Клуб кино'
const second = 'Студия «Парус»'
async function update(other) {
  const { me } = await member('bootstrap')
  const data = { ...me.profile, org: ['Media BMSTU', 'Другая'], other }
  delete data.level
  const form = await member('me/changes', { version: me.profileVersion, data })
  await reviewer('applications/' + form.number + '/actions', {
    action: 'approve',
    version: form.version,
    reason: 'Учебное подтверждение названия',
  })
}
await update(club)
const browser = await engine.launch()
try {
  const page = await browser.newPage({
    viewport: phone ? { width: 390, height: 844 } : { width: 1366, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: phone ? 'dark' : 'light',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    timezoneId: 'Europe/Moscow',
  })
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  page.setDefaultTimeout(18000)
  await page.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  const act = async (name) => {
    const b = page.getByRole('button', { name, exact: true, disabled: false })
    if (phone) await b.tap()
    else await b.press('Enter')
  }
  const writes = (path, method) =>
    page.waitForResponse((r) => r.url().endsWith('/api/v3/' + path) && r.request().method() === method)
  await page.goto(site.origin + '/?as=member#studio/626')
  await act('Завтра')
  await act('Студия 626 · свободно 09:00 – 21:30')
  await act('Далее')
  const org = page.locator('#field-org')
  await page.locator('#field-title').fill('Вечер кино')
  assert.equal(await org.inputValue(), '')
  await org.selectOption({ label: club })
  assert.equal(await org.inputValue(), club)
  const [submitted] = await Promise.all([writes('rental/bookings', 'POST'), act('Отправить заявку')])
  assert.equal(submitted.status(), 200)
  assert.equal(submitted.request().postDataJSON().org, club)
  const { number } = await submitted.json()
  await page.getByText(club, { exact: true }).first().waitFor()
  await act('Подобрать оборудование')
  const [saved] = await Promise.all([writes('rental/draft', 'PUT'), act('Продолжить')])
  assert.equal(saved.status(), 200)
  const draft = saved.request().postDataJSON().data
  assert.equal(draft.org, club)
  assert.equal(draft.linked, number)
  await update(second)
  assert.equal((await member('rental/booking/' + number)).org, club)
  assert.equal((await reviewer('rental/booking/' + number)).org, club)
  await page.goto(site.origin + '/?as=member&reopen=1#booking/' + number)
  await page.getByText(club, { exact: true }).first().waitFor()
  assert.deepEqual(errors, [])
  console.log(engine.name(), '· название организатора в студии, корзине и истории после смены профиля · OK')
} finally {
  await browser.close()
}
