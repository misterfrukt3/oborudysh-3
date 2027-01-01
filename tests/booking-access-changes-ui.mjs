/** 09.04. A table refresh between opening and approving a booking. Loopback fixtures only. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const [owner, admin, senior] = await Promise.all(['member', 'admin', 'senior'].map(actor))
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const model = 'Sony α7S III'
const route = (r) => 'rental/booking/' + r.number
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
async function tap(parent, name) {
  const control = button(parent, name)
  await control.waitFor()
  await control.page().waitForTimeout(460) // The app guards against repeated physical presses.
  await control.tap()
}
async function reserve(day) {
  const draft = await owner('rental/draft')
  return owner('rental/bookings', {
    kind: 'equipment',
    title: 'Учебное интервью',
    org: 'Media BMSTU',
    start: day + 'T14:00:00+03:00',
    end: day + 'T16:00:00+03:00',
    items: { 1: 1, 2: 1, 3: 1, 4: 1, 6: 1 },
    draftVersion: draft.version,
  })
}
async function refresh(level) {
  const table = await senior('test-table')
  table.data.rows.find((row) => row[0] === 'r10')[8] = level
  await senior('test-table', table, 'PUT')
  assert.equal((await senior('sync', {})).changed, 1)
}
async function open(alias, r) {
  const page = await browser.newPage({
    viewport: { width: engine === 'webkit' ? 320 : 390, height: 680 },
    isMobile: true,
    hasTouch: true,
    reducedMotion: 'reduce',
    timezoneId: 'Asia/Yekaterinburg',
    colorScheme: engine === 'webkit' ? 'light' : 'dark',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(15000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site) return r.continue()
    errors.push('Внешний запрос')
    return r.abort()
  })
  await page.goto(site + '/?as=' + alias + '#booking/' + r.number + '&tgWebAppVersion=8.0')
  return page
}
async function warning(parent, mine = false) {
  const notice = parent.getByRole('alert').filter({ hasText: model })
  await notice
    .getByText(mine ? 'Проверь свой доступ к технике' : 'Проверь доступ автора к технике')
    .waitFor()
  const text = await notice.innerText()
  assert(text.includes(model + ' · 1 шт.') && text.includes('Нужен уровень «Активист».'))
  assert(!text.includes('Sony α7 IV'))
}
async function fit(page) {
  await page.evaluate(() => document.fonts.ready)
  const overflow = await page
    .locator('body,.work,.notice,.panel,.modal-body,button')
    .evaluateAll((nodes) =>
      nodes.filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2).map((x) => x.className),
    )
  assert.deepEqual(overflow, [])
}

try {
  const first = await reserve('2027-01-19')
  const approved = await admin(route(first), { action: 'approve_take', version: first.version })
  const second = await reserve('2027-01-20')
  const reviewer = await open('senior', second)
  await tap(reviewer, 'Согласовать')
  const dialog = reviewer.getByRole('dialog')
  await button(dialog, 'Согласовать').waitFor()
  // The applicant's level changes without changing the pending booking's version.
  await refresh('Стажёр')
  await warning(dialog)
  assert(await button(dialog, 'Согласовать').isDisabled())
  await fit(reviewer)
  await tap(dialog, 'Назад')
  await warning(reviewer)
  assert.equal(await button(reviewer, 'Согласовать').count(), 0)
  await button(reviewer, 'Вернуть на доработку').waitFor()
  assert.equal((await senior(route(second))).version, second.version)
  await reviewer.close()

  const staff = await open('admin', approved)
  await warning(staff)
  await button(staff, 'Проверить состав и замену').waitFor()
  await fit(staff)
  await staff.close()
  const author = await open('member', approved)
  await warning(author, true)
  await author.getByText(/Остальной состав/).waitFor()
  assert.equal(await author.getByText('Работа команды').count(), 0)
  await fit(author)
  await tap(author, 'Изменить заявку')
  const remove = 'Уменьшить · ' + model
  await button(author, remove).waitFor()
  assert(await button(author, 'Перейти к оформлению').isDisabled())
  await tap(author, remove)
  await tap(author, 'Перейти к оформлению')
  await author.getByText('Решение по заявке сохранится.').waitFor()
  await tap(author, 'Сохранить изменения')
  await button(author, 'Изменить заявку').waitFor()
  const edited = await owner(route(approved))
  assert.equal(edited.status, 'approved')
  assert.equal(edited.accessConflicts, undefined)
  assert.deepEqual(edited.items, { 1: 1, 2: 1, 3: 1, 6: 1 })
  assert.equal(await author.getByRole('alert').filter({ hasText: model }).count(), 0)
  await author.close()

  const pending = await open('senior', second)
  await warning(pending)
  await refresh('Активист')
  await button(pending, 'Согласовать').waitFor()
  assert.equal(await pending.getByRole('alert').filter({ hasText: model }).count(), 0)
  await fit(pending)
  await pending.close()
  assert.deepEqual(errors, [])
  console.log(engine, '· 09.04 · доступ автора, решение, выдача и исправление состава')
} finally {
  await browser.close()
}
