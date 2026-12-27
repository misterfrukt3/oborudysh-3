/** Проверка ручного решения на чистой учебной базе. Все запросы остаются на loopback. */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const phone = engine === webkit
const api = '/api/v3/'
const manual = 'Подтвердить вручную'
const bind = 'Привязать запись'
const errors = []

async function actor(alias) {
  async function send(path, body, session, method) {
    const response = await fetch(site.origin + path, {
      method: method || (body ? 'POST' : 'GET'),
      redirect: 'error',
      headers: {
        Origin: site.origin,
        'Content-Type': 'application/json',
        ...(session
          ? {
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
              'Idempotency-Key': randomUUID(),
            }
          : {}),
      },
      body: body && JSON.stringify(body),
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  const { initData } = await send('/local/launch', { actor: alias })
  const session = await send(api + 'session', { initData, transport: 'memory' })
  return (path, body, method) => send(api + path, body, session, method)
}

const member = await actor('member')
const senior = await actor('senior')
const before = await member('bootstrap')
const profile = 'people/' + before.me.id
const actions = api + profile + '/actions'
const browser = await engine.launch()
const page = await browser.newPage({
  viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
  colorScheme: phone ? 'dark' : 'light',
  isMobile: phone,
  hasTouch: phone,
  reducedMotion: 'reduce',
  serviceWorkers: 'block',
})
page.setDefaultTimeout(25000)
page.on('pageerror', (e) => errors.push(e.message))
await page.route('**/*', (r) =>
  new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
)
const detail = page
  .locator('.detail')
  .filter({ has: page.getByRole('heading', { name: 'Карточка участника' }) })
const rows = detail.locator('details.question').filter({ has: page.locator('.facts') })
const dialog = page.getByRole('dialog')
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
let visit = 0

async function open(alias = 'senior') {
  await page.goto(site.origin + '/?as=' + alias + '&view=' + ++visit + '#' + profile)
  await detail.waitFor()
}
async function command(parent, name, action, status = 200) {
  const result = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith(actions) &&
      response.request().postDataJSON().action === action,
  )
  await button(parent, name).press('Enter')
  const response = await result
  assert.equal(response.status(), status, action)
  return response
}
async function decide(status = 200) {
  const seen = await senior(profile)
  await button(detail, manual).press('Enter')
  await dialog.locator('#field-reason').fill('Сохранить проверенный профиль')
  const result = await command(dialog, manual, 'manual', status)
  const body = result.request().postDataJSON()
  assert(body.token && body.token === seen.sync.manualToken)
  if (status === 200) {
    await dialog.waitFor({ state: 'hidden' })
    await button(detail, manual).waitFor({ state: 'hidden' })
  }
}
async function check(issues) {
  const result = await command(detail, 'Перепроверить профиль', 'sync')
  const report = await result.json()
  assert.equal(report.issues, issues)
  assert.equal(report.changed, 0)
  assert.equal(report.error, null)
  await button(detail, manual).waitFor({ state: issues ? 'visible' : 'hidden' })
}
async function unchanged() {
  const after = await member('bootstrap')
  assert.equal(after.me.source, 'manual')
  assert.deepEqual(after.me.profile, before.me.profile)
  assert.deepEqual(after.rights, before.rights)
}
async function expand() {
  await rows.first().waitFor()
  assert.equal(await rows.count(), 1)
  if ((await rows.getAttribute('open')) === null) await rows.locator('summary').click()
  await rows.locator('.facts').waitFor()
  assert.equal(await detail.getByText('Только ник', { exact: false }).count(), 0)
  assert.equal(await detail.getByText('Только ФИО', { exact: false }).count(), 0)
  const overflow = await page.evaluate(() =>
    [...document.querySelectorAll('body,main,.detail,.facts,.diff,.detail details[open]')]
      .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2)
      .map((x) => x.className),
  )
  assert.deepEqual(overflow, [])
}

async function staleRegistration() {
  const author = await actor('nick')
  for (const action of ['start', 'accept']) {
    const boot = await author('bootstrap')
    const body = { action, version: boot.me.version }
    if (action === 'accept')
      body.versions = Object.fromEntries(boot.rules.map((rule) => [rule.id, rule.version]))
    await author('registration/actions', body)
  }
  const boot = await author('bootstrap')
  assert.equal(boot.stage, 'manual')
  assert.equal(boot.match, null)
  const { number } = await author('registration/actions', {
    action: 'submit',
    version: boot.me.version,
    scenario: 'manual',
    data: {
      last: 'Полянская',
      first: 'Полина',
      org: ['ССО'],
      squad: boot.config.squads[0],
      level: 'Активист',
    },
  })
  const card = 'applications/' + number
  await page.goto(site.origin + '/?as=senior#review/' + number)
  await page.locator('.detail').getByText('Только ник', { exact: true }).waitFor()
  const table = await senior('test-table')
  const row = table.data.rows.find((r) => r[2] === boot.me.username)
  assert(row)
  async function edit(name) {
    row[4] = name
    table.token = (await senior('test-table', table, 'PUT')).token
  }
  async function choose() {
    await button(page, 'Подтвердить профиль').press('Enter')
    await dialog.getByRole('radio', { name: 'Стажёр', exact: true }).check()
    await dialog.locator('#field-reason').fill('Личность проверена')
  }
  const submit = button(dialog, 'Подтвердить уровень')
  // An open dialog must never silently adopt a refreshed comparison.
  await choose()
  await edit('Мария')
  await dialog.getByText(/Данные для сверки изменились/).waitFor()
  assert(await submit.isDisabled())
  await button(dialog, 'Отмена').press('Enter')
  await page
    .locator('.detail details.question')
    .getByText(/Чужакова Мария/)
    .first()
    .waitFor()
  // Also cover an update between the final click and delivery of the request.
  await choose()
  const old = (await senior(card)).matches.reviewToken
  const url = site.origin + api + card + '/actions'
  await page.route(
    url,
    async (route) => {
      await edit('Ксения')
      await route.continue()
    },
    { times: 1 },
  )
  const pending = page.waitForResponse(url)
  await submit.press('Enter')
  const response = await pending
  assert.equal(response.status(), 409)
  assert.equal(response.request().postDataJSON().reviewToken, old)
  assert.equal((await author('bootstrap')).rights.member, false)
  assert.equal((await senior(card)).status, 'pending')
  await page.goto(site.origin + '/?as=senior&view=' + ++visit + '#review/' + number)
  await page
    .locator('.detail details.question')
    .getByText(/Чужакова Ксения/)
    .first()
    .waitFor()
  await choose()
  const ok = page.waitForResponse(url)
  await submit.press('Enter')
  assert.equal((await ok).status(), 200)
  await button(page, 'К очереди').waitFor()
  const accepted = await author('bootstrap')
  assert.equal(accepted.me.profile.first, 'Полина')
  assert.equal(accepted.me.profile.level, 'Стажёр')
  assert.equal(accepted.rights.special, false)
  assert.equal(accepted.rights.admin, false)
  assert.equal(accepted.rights.member, true)
  console.log(engine.name(), '— сравнение при одобрении, две устаревшие формы и новое решение прошли.')
}

try {
  await open()
  await decide()
  await unchanged()
  const table = await senior('test-table')
  const row = table.data.rows.find((r) => r[2] === before.me.username)
  assert(row && row.length === 11)
  const nickname = structuredClone(row)
  nickname.splice(0, 5, 'nick-only', null, row[2], 'Посторонняя', 'Анна')
  const namesake = structuredClone(row)
  namesake.splice(0, 3, 'name-only', null, 'demo_namesake')
  table.data.rows.push(nickname, namesake)
  const publish = async () => {
    const saved = await senior('test-table', table, 'PUT')
    table.token = saved.token
  }
  row[6] = ['Media BMSTU', 'ССФ', 'ССО']
  row[7] = ['Прод']
  row[8] = 'Стажёр'
  row[9] = before.config.faculties[0]
  row[10] = ''
  await publish()
  await open()
  await check(1)
  await expand()
  await rows.getByText('Для привязки заполни в таблице «Отряд».', { exact: true }).waitFor()
  await rows.getByText('Не указан', { exact: true }).waitFor()
  await rows.locator('.facts').getByText('Прод', { exact: true }).waitFor()
  assert.equal(await button(rows, bind).count(), 0)
  await unchanged()

  // Change only a source field after confirmation, before the server sees the request.
  await page.route(
    site.origin + actions,
    async (route) => {
      row[9] = before.config.faculties[1]
      await publish()
      await route.continue()
    },
    { times: 1 },
  )
  await decide(409)
  await dialog
    .getByText(/Данные для проверки изменились|Карточка изменилась/)
    .first()
    .waitFor()
  await button(dialog, 'Отмена').press('Enter')
  await dialog.waitFor({ state: 'hidden' })
  assert((await senior(profile)).issue)
  await open()
  await expand()
  await rows.locator('.facts').getByText(row[9], { exact: true }).waitFor()
  await decide()
  await check(0)
  await unchanged()

  row[10] = before.config.squads[0]
  row[8] = 'Неактивная категория'
  await publish()
  await open()
  await check(1)
  await expand()
  await rows.getByText('В таблице указан неактивный уровень.', { exact: true }).waitFor()
  assert.equal(await rows.getByText('Уровень', { exact: true }).count(), 0)
  assert.equal(await button(rows, bind).count(), 0)
  await decide()
  await check(0)
  await unchanged()

  row[8] = 'Стажёр'
  await publish()
  await open()
  await check(1)
  await expand()
  await rows.locator('.facts').getByText(row[10], { exact: true }).waitFor()
  await button(rows, bind).waitFor()
  await decide()
  await check(0)
  await unchanged()
  await open('admin')
  assert.equal(await button(detail, manual).count(), 0)
  assert.equal(await rows.count(), 0)
  assert.equal(await detail.getByText('Сверка данных').count(), 0)
  await staleRegistration()
  assert.deepEqual(errors, [])
  console.log(
    engine.name(),
    '— ручной профиль, неполное совпадение, устаревшая форма и повторная сверка прошли.',
  )
} finally {
  await browser.close()
}
