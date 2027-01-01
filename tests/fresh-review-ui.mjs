/** Fresh comparisons, explicit decisions and delayed receipts on an isolated loopback installation. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const api = site.origin + '/api/v3/'
const author = await actor('nick')
const senior = await actor('senior')
for (const action of ['start', 'accept']) {
  const b = await author('bootstrap')
  const body = { action, version: b.me.version }
  if (action === 'accept') body.versions = Object.fromEntries(b.rules.map((r) => [r.id, r.version]))
  await author('registration/actions', body)
}
const b = await author('bootstrap')
const { number } = await author('registration/actions', {
  action: 'submit',
  version: b.me.version,
  scenario: 'manual',
  data: {
    last: 'Учебная',
    first: 'Проба',
    org: ['ССО'],
    squad: b.config.squads[0],
    level: 'Активист',
  },
})
const table = await senior('test-table')
const row = table.data.rows.find((r) => r[2] === b.me.username)
assert(row)
async function save() {
  table.token = (await senior('test-table', table, 'PUT')).token
}

const phone = process.env.TEST_ENGINE === 'webkit'
const browser = await (phone ? webkit : chromium).launch()
const page = await browser.newPage({
  viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
  colorScheme: phone ? 'dark' : 'light',
  isMobile: phone,
  hasTouch: phone,
  reducedMotion: 'reduce',
  serviceWorkers: 'block',
})
page.setDefaultTimeout(10000)
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
await page.route('**/*', (r) =>
  new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
)
const detail = page.locator('.detail')
const dialog = page.getByRole('dialog')
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
const press = (parent, name) => button(parent, name).press('Enter')
const open = (route) => page.goto(site.origin + '/?as=senior#' + route)
const card = 'applications/' + number

// Keep the real local UI and reads. Only delay the job receipts, like the connected worker.
async function delayed(path, job, error = null) {
  let polls = 0
  let release
  const gate = new Promise((resolve) => {
    release = resolve
  })
  await page.route(api + path, (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    return route.fulfill({ json: { ok: true, status: 'waiting', job } })
  })
  await page.route(api + 'sync/jobs/' + job, async (route) => {
    polls++
    if (polls === 1) return route.fulfill({ json: { job, status: 'running' } })
    await gate
    return route.fulfill({ json: { job, status: 'finished', changed: 0, issues: 0, error } })
  })
  return async () => {
    release()
    await page.unroute(api + path)
  }
}
try {
  await open('review/' + number)
  await detail.getByText('Только ник', { exact: true }).waitFor()
  await press(detail, 'Подтвердить профиль')
  const level = dialog.getByRole('radio', { name: 'ССФ', exact: true })
  const reason = dialog.locator('#field-reason')
  const submit = button(dialog, 'Подтвердить уровень')
  assert.equal(await dialog.getByRole('radio').count(), 1)
  assert.equal(await level.isChecked(), false)
  await submit.press('Enter')
  await dialog.getByText('Выбери уровень доступа', { exact: true }).waitFor()
  await dialog.getByText('Укажи основание решения', { exact: true }).waitFor()
  await page.waitForFunction(() => document.activeElement?.getAttribute('name') === 'approved-level')
  await level.check()
  const draft = 'Проверка по учебному реестру'
  await reason.fill(draft)
  const release = await delayed('sync/' + card, 1)
  const poll = page.waitForResponse(api + 'sync/jobs/1')
  await press(dialog, 'Обновить таблицу')
  await poll
  assert(await button(dialog, 'Проверяем…').isDisabled())
  assert(await submit.isDisabled())
  assert.equal(await dialog.getByText(/Сверка завершена/).count(), 0)
  row[4] = 'Обновлённая'
  await save()
  await release()
  await dialog.getByText(/Сверка завершена/).waitFor()
  await dialog.getByText(/Данные для сверки изменились/).waitFor()
  assert(await submit.isDisabled())
  await press(dialog, 'Отмена')
  await detail
    .locator('details.question')
    .getByText(/Обновлённая/)
    .first()
    .waitFor()
  await press(detail, 'Подтвердить профиль')
  assert.equal(await reason.inputValue(), draft)
  assert.equal(await level.isChecked(), false)
  await press(dialog, 'Отмена')

  // Use the real local command for both broken and restored snapshots.
  await press(detail, 'Вернуть на исправление')
  const field = dialog.locator('#field-fields button').first()
  await field.press('Enter')
  await reason.fill('Уточни данные после сверки')
  table.data.complete = false
  await save()
  await press(dialog, 'Обновить таблицу')
  await dialog.getByText(/Получена неполная таблица/).waitFor()
  assert.equal(await field.getAttribute('aria-pressed'), 'true')
  assert.equal(await reason.inputValue(), 'Уточни данные после сверки')
  await press(dialog, 'Отмена')
  assert.equal((await author('bootstrap')).rights.member, false)
  table.data.complete = true
  await save()
  await press(detail, 'Сверить с таблицей')
  await detail.getByText(/Последняя успешная сверка/).waitFor()
  await detail.getByText(/Сверка завершена/).waitFor()
  assert.equal((await senior(card)).status, 'pending')
  assert.equal((await author('bootstrap')).rights.member, false)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))

  // Only the explicit profile command may apply this participant's changed level.
  const member = await actor('member')
  const profile = (await member('bootstrap')).me
  assert.equal(profile.source, 'sheet')
  const linked = table.data.rows.find((r) => r[2] === profile.username)
  assert(linked)
  const person = 'people/' + profile.id
  const reservation = await member('rental/bookings', {
    kind: 'equipment',
    title: 'Проверка допуска',
    org: 'Media BMSTU',
    start: '2027-01-19T14:00:00+03:00',
    end: '2027-01-19T16:00:00+03:00',
    items: { 4: 1 },
  })
  await open(person)
  await button(detail, 'Перепроверить профиль').waitFor()
  linked[8] = profile.profile.level === 'Активист' ? 'Стажёр' : 'Активист'
  await save()
  assert.equal((await member('bootstrap')).me.profile.level, profile.profile.level)
  const done = page.waitForResponse(api + person + '/actions')
  await press(detail, 'Перепроверить профиль')
  const result = await done
  assert.equal(result.request().postDataJSON().action, 'sync')
  assert.equal((await result.json()).changed, 1)
  await detail.getByText(/^Проверено .*мск/).waitFor()
  assert.equal((await member('bootstrap')).me.profile.level, linked[8])
  assert.equal((await senior(card)).status, 'pending')

  await detail.getByText(/^Профиль обновлён/).waitFor()
  const finishProfile = await delayed(person + '/actions', 4)
  const polling = page.waitForResponse(api + 'sync/jobs/4')
  await press(detail, 'Перепроверить профиль')
  await polling
  assert(await button(detail, 'Проверяем…').isDisabled())
  await finishProfile()
  await detail.getByText(/^Профиль проверен, изменений нет/).waitFor()

  const affected = (await senior('sync')).runs[0].changes.find(
    (change) => change.id === profile.id,
  ).affected
  assert.equal(affected.length, 1)
  assert.equal(affected[0].number, reservation.number)
  await open('sync')
  const impact = page.locator('.subcard').filter({ hasText: 'Затронуто активных заявок при сверке · 1' })
  await impact.getByText(/^Доступ закрыт · /).waitFor()
  await press(impact, 'Заявка №' + affected[0].displayNo)
  await page.waitForURL('**#booking/' + reservation.number)
  await open('sync/check')
  const finish = await delayed('sync', 2, 'Источник временно недоступен')
  const started = page.waitForResponse(api + 'sync/jobs/2')
  await press(dialog, 'Запустить сверку')
  await started
  assert(await button(page, 'Проверяем…').isDisabled())
  assert.equal(await page.getByText(/Проверка завершена/).count(), 0)
  await finish()
  await page.getByText('Источник временно недоступен', { exact: true }).waitFor()
  await press(page, 'Перепроверить пользователей')
  await page.getByText(/Проверка завершена. Изменений/).waitFor()
  // A dropped result can be requested again without submitting another job.
  let sent = 0
  await page.route(api + 'sync', (r) => {
    if (r.request().method() !== 'POST') return r.fallback()
    sent++
    return r.fulfill({ json: { ok: true, job: 3, status: 'waiting' } })
  })
  await page.route(
    api + 'sync/jobs/3',
    (r) => r.fulfill({ status: 500, json: { code: 'TEMPORARY', message: 'Нет ответа' } }),
    { times: 1 },
  )
  await press(page, 'Перепроверить пользователей')
  await page.getByText('Нет ответа', { exact: true }).waitFor()
  await page.route(api + 'sync/jobs/3', (r) =>
    r.fulfill({ json: { job: 3, status: 'finished', changed: 2, issues: 1, error: null } }),
  )
  await press(page, 'Проверить результат')
  await page.getByText(/Проверка завершена. Изменений — 2, расхождений — 1/).waitFor()
  assert.equal(sent, 1)
  assert.deepEqual(errors, [])
  console.log('fresh review, explicit ССФ, linked profile and global refresh OK')
} finally {
  await browser.close()
}
