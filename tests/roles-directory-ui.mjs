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
  assert.deepEqual(errors, [])
  console.log(engine.name(), '· анкета, автоматическая привязка и смена прав · OK')
} finally {
  await browser.close()
}
