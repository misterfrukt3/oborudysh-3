/** Synthetic onboarding, access and account management on an ephemeral loopback database. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const senior = await actor('senior')
const sheet = await senior('test-table')
const row = sheet.data.rows.find(([id]) => id === 'r02')
row.splice(
  1,
  10,
  null,
  'demo_polina',
  'Осенняя',
  'Елена',
  'Юрьевна',
  ['Media BMSTU', 'СО'],
  ['Фото', 'Прод', 'Дизайн', 'VFX'],
  ['ССФ', 'Ментор'],
  '',
  '',
)
await senior('test-table', sheet, 'PUT')
const browser = await engine.launch()
const errors = []
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
const act = (parent, name) => button(parent, name).press('Enter')
async function page(alias, route = '') {
  const p = await browser.newPage({
    viewport: { width: 360, height: 760 },
    reducedMotion: 'reduce',
    colorScheme: alias === 'senior' ? 'light' : 'dark',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(15000)
  p.on('pageerror', (e) => errors.push(e.message))
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  await p.goto(site.origin + '/?as=' + alias + '#' + route)
  return p
}
async function enroll(alias) {
  const p = await page(alias)
  await act(p, 'Начать регистрацию')
  await act(p, 'Принимаю правила')
  await p.locator('[data-screen="manual"]').waitFor()
  return p
}
async function disputeClub() {
  const club = 'Клуб учебного кино'
  const table = await senior('test-table')
  table.data.rows.find(([id]) => id === 'r01')[6].push(club, 'СО')
  await senior('test-table', table, 'PUT')
  const p = await page('anna')
  await act(p, 'Начать регистрацию')
  await act(p, 'Принимаю правила')
  await act(p, 'В данных есть ошибка')
  assert.equal(await button(p, club).getAttribute('aria-pressed'), 'true')
  await act(p, 'Назад')
  await act(p, 'Нашли не меня')
  await p.locator('#field-first').waitFor()
  assert.equal(await button(p, club).count(), 0)
  await act(p, 'Назад')
  await act(p, 'В данных есть ошибка')
  await p.locator('#field-note').fill('Нужно уточнить отдел')
  await act(p, 'Отправить на проверку')
  await p.locator('[data-screen="waiting"]').waitFor()
  const self = await actor('anna')
  const pending = await self('bootstrap')
  assert(!pending.rights.member)
  const n = pending.application.number
  const orgs = ['Media BMSTU', club]
  assert.deepEqual(pending.application.data.org, [...orgs, 'СО'])
  const settings = await senior('settings')
  await senior('settings', { version: settings.version, data: { disabledOrgs: ['СО'] } }, 'PUT')
  const s = await page('senior', 'review/' + n)
  await s.getByText('Регистрация в «СО» закрыта. Верни анкету на исправление.').waitFor()
  assert(await button(s, 'Подтвердить профиль').isDisabled())
  await act(s, 'Вернуть на исправление')
  const modal = s.getByRole('dialog')
  for (const name of ['Организации', 'Отделы Media BMSTU']) await act(modal, name)
  await modal.locator('#field-reason').fill('Сними СО и проверь отдел')
  await act(modal, 'Отправить замечание')
  await modal.waitFor({ state: 'hidden' })
  await button(s, 'К очереди').waitFor()
  await p.reload()
  await act(p, 'Исправить анкету')
  assert.equal(await button(p, club).getAttribute('aria-pressed'), 'true')
  await act(p, 'СО')
  assert(await button(p, 'СО').isDisabled())
  await act(p, 'Видео')
  await act(p, 'Фото')
  await act(p, 'Отправить повторно')
  await p.locator('[data-screen="waiting"]').waitFor()
  const current = await senior('applications/' + n)
  assert.deepEqual(current.data.org, orgs)
  assert.deepEqual(current.data.unit, ['Фотоотдел'])
  assert.deepEqual(Object.keys(current.history.at(-1).diff).sort(), ['org', 'unit'])
  assert(!(await self('bootstrap')).rights.member)
  await s.goto(site.origin + '/?as=senior#review/' + n)
  await act(s, 'Подтвердить профиль')
  await modal.getByRole('radio', { name: 'Активист', exact: true }).check()
  await modal.locator('#field-reason').fill('Проверено в фотоотделе')
  await act(modal, 'Подтвердить уровень')
  await modal.waitFor({ state: 'hidden' })
  const final = await self('bootstrap')
  assert.deepEqual(final.me.profile.org, orgs)
  assert.equal(final.me.label, 'Активист')
  assert(final.rights.member && !final.me.mediaTech)
}
try {
  const p = await enroll('nick')
  assert.equal(await p.locator('#field-last').inputValue(), '')
  assert(!(await p.locator('body').innerText()).includes('Осенняя'))
  for (const [k, v] of [
    ['last', 'Осенняя'],
    ['first', 'Елена'],
    ['middle', 'Юрьевна'],
  ])
    await p.locator('#field-' + k).fill(v)
  await act(p, 'СО')
  assert(await p.getByRole('radio', { name: 'ССФ', exact: true }).isChecked())
  assert.equal(await p.getByRole('radio', { name: 'Активист' }).count(), 0)
  await act(p, 'Media BMSTU')
  const units = p.locator('#field-unit')
  assert.deepEqual(await units.getByRole('button').allTextContents(), [
    'Фото',
    'Видео',
    'Прод',
    'Дизайн',
    'SMM',
    'VFX',
  ])
  for (const name of ['Прод', 'Дизайн']) await act(units, name)
  for (const name of ['Прод', 'Дизайн'])
    assert.equal(await button(units, name).getAttribute('aria-pressed'), 'true')
  await p.getByRole('radio', { name: 'Стажёр', exact: true }).check()
  await act(p, 'Отправить на проверку')
  await p.locator('[data-screen="home"]').waitFor()
  const self = await actor('nick')
  const initial = await self('bootstrap')
  assert.equal(initial.me.label, 'Активист')
  assert(!initial.me.mediaTech && !initial.rights.special && !initial.application)
  assert.deepEqual(initial.me.profile.unit, ['Фотоотдел', 'Прод', 'Дизайн', 'VFX'])
  await p.goto(site.origin + '/?as=nick&view=2#profile')
  await p.getByText('Доступ закрыт', { exact: true }).first().waitFor()
  assert((await p.locator('body').innerText()).includes('Дизайн'))
  const path = 'people/' + initial.me.id
  const admin = await page('senior', path)
  for (const role of ['admin', 'senior', 'none']) {
    await act(admin, 'Изменить административные права')
    const modal = admin.getByRole('dialog')
    await modal.getByLabel('Полномочия').selectOption(role)
    assert.equal(await modal.getByRole('checkbox', { name: 'Media Tech' }).count(), 0)
    assert.equal(await modal.getByRole('checkbox', { name: 'Глава' }).count(), 1)
    const preview = await modal.locator('.subcard').filter({ hasText: 'После изменения' }).innerText()
    assert.equal(preview.includes('Media Tech'), role !== 'none')
    assert(await modal.evaluate((el) => el.scrollWidth <= el.clientWidth + 1))
    await modal.locator('#field-reason').fill('Учебное изменение прав')
    const response = admin.waitForResponse(
      (r) => r.url().endsWith(path + '/actions') && r.request().postDataJSON()?.action === 'rights',
    )
    await act(modal, 'Сохранить права')
    const result = await response
    assert.equal(result.status(), 200)
    assert(!('mediaTech' in result.request().postDataJSON()))
    await modal.waitFor({ state: 'hidden' })
    const next = await self('bootstrap')
    assert.equal(next.me.mediaTech, role !== 'none')
    assert.equal(next.rights.special, role !== 'none')
    assert.equal(next.rights.senior, role === 'senior')
    assert.equal(next.me.label, 'Активист')
  }
  async function setDirectoryLevel(level) {
    const table = await senior('test-table')
    table.data.rows.find(([id]) => id === 'r02')[8] = level
    await senior('test-table', table, 'PUT')
    await senior(path + '/actions', { action: 'sync', version: (await senior(path)).version })
  }
  async function changeMedia(join) {
    const { me } = await self('bootstrap')
    const data = { ...me.profile, org: join ? ['Media BMSTU', 'СО'] : ['СО'] }
    delete data.level
    if (join) data.unit = initial.me.profile.unit
    else delete data.unit
    const form = await self('me/changes', { version: me.profileVersion, data })
    await senior('applications/' + form.number + '/actions', {
      action: 'approve',
      version: form.version,
      reason: 'Учебная сверка состава организаций',
    })
  }
  async function inspectHead() {
    await admin.reload()
    const comparison = admin.locator('details.question').filter({ hasText: 'Совпадает Telegram ID' })
    await comparison.locator('summary').press('Enter')
    const role = comparison.locator('.diff > div').filter({ hasText: 'Роль' })
    assert.deepEqual(await role.locator('span').allTextContents(), ['ПрофильНет', 'ТаблицаГлава'])
    assert.equal(await comparison.getByText('Данные без изменений').count(), 0)
    assert.equal(await button(comparison, 'Привязать запись').count(), 0)
    await act(comparison, 'Изменить роль главы вручную')
    const modal = admin.getByRole('dialog', { name: 'Изменить административные права' })
    assert.equal(await modal.getByLabel('Полномочия').inputValue(), 'none')
    assert(!(await modal.getByRole('checkbox', { name: 'Глава' }).isChecked()))
    return modal
  }
  await setDirectoryLevel('Глава')
  assert((await self('bootstrap')).me.head)
  await senior(path + '/actions', {
    action: 'rights',
    version: (await senior(path)).version,
    staff: 'none',
    head: false,
    reason: 'Явный отзыв роли',
  })
  await act(await inspectHead(), 'Отмена')
  assert(!(await self('bootstrap')).rights.special)
  await setDirectoryLevel('Активист')
  await setDirectoryLevel('Глава')
  assert((await self('bootstrap')).me.head)
  await changeMedia(false)
  assert(!(await self('bootstrap')).me.head)
  await changeMedia(true)
  assert(!(await self('bootstrap')).rights.special)
  const manual = await inspectHead()
  await manual.getByRole('checkbox', { name: 'Глава' }).check()
  await manual.locator('#field-reason').fill('Отдельное решение старшего после возвращения')
  await act(manual, 'Сохранить права')
  await manual.waitFor({ state: 'hidden' })
  const restored = await self('bootstrap')
  assert(restored.me.head && restored.rights.special && !restored.rights.admin && !restored.me.mediaTech)
  await disputeClub()
  assert.deepEqual(errors, [])
  console.log(engine.name(), '· анкета, автоматическая привязка и смена прав · OK')
} finally {
  await browser.close()
}
