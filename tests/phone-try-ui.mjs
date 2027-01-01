/** Try each access level on a single invited account and its own studio application. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import {
  origin,
  engine,
  phone,
  tap,
  screen,
  title,
  seen,
  button,
  switcher,
  picker,
  geometry,
  noStaffTools,
  startRegistration,
} from './phone-bridge.mjs'

const roles = [
  { actor: 'me-trainee', name: 'Стажёр', level: 'Стажёр' },
  { actor: 'me-manual', name: 'ССФ', level: 'СО/ССФ' },
  { actor: 'me-member', name: 'Активист', level: 'Активист' },
  { actor: 'me-head', name: 'Глава', head: true },
  { actor: 'me-admin', name: 'Админ', staff: 'admin' },
  { actor: 'me-senior', name: 'Старший админ', staff: 'senior' },
]
const eventName = 'Запись подкаста в личной брони'
const bookingTitle = 'Студия 628 №1'

async function confirmOwner(tab) {
  const { p } = tab
  await startRegistration(p, 'match')
  const [response] = await Promise.all([
    p.waitForResponse(
      async (r) => r.url() === origin + '/api/v3/bootstrap' && r.ok() && (await r.json()).me.verified,
    ),
    tap(p, 'Подтвердить и войти'),
  ])
  await screen(p, 'home')
  const boot = await response.json()
  assert.equal(boot.phoneRole, 'self')
  assert.equal(boot.me.id, tab.uid)
  assert.equal(boot.demo, false)
  assert.equal(boot.me.profile.level, 'Стажёр')
  await p.evaluate(() => window.dispatchEvent(new Event('offline')))
  const warning = p.locator('.offline').filter({ hasText: 'в чате бота' })
  await warning.waitFor()
  const bounds = await warning.boundingBox()
  const header = await p.locator('.apphead').boundingBox()
  assert(bounds.y >= header.y + header.height - 1, 'Подсказка не должна перекрывать переключение ролей')
  await Promise.all([
    p.waitForResponse((r) => r.url() === origin + '/api/v3/bootstrap' && r.ok()),
    tap(p, warning.getByRole('button', { name: 'Обновить' })),
  ])
  await warning.waitFor({ state: 'hidden' })
  await noStaffTools(p)
  return boot
}

async function createBooking(tab) {
  const { p } = tab
  await tap(p, p.locator('.launch-628'))
  await title(p, 'Студия 628')
  await tap(p, 'Завтра')
  await p
    .getByRole('button', { name: /Студия 628 · свободно/ })
    .first()
    .waitFor()
  await p.getByLabel('Время · Начало', { exact: true }).fill('14:15')
  await p.getByLabel('Время · Конец', { exact: true }).fill('15:15')
  await tap(p, 'Далее')
  await title(p, 'Бронь студии 628')
  await p.locator('#field-title').fill(eventName)
  await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
  await tap(p, 'Отправить заявку')
  await title(p, bookingTitle)
  await seen(p, 'Ожидает согласования')
  await noStaffTools(p)
  assert.equal(tab.writes(), 1)
}

async function changeRole(tab, role) {
  const { p } = tab
  await geometry(p)
  await tap(p, p.locator(switcher))
  const dialog = p.locator(picker)
  await dialog.waitFor()
  const personal = dialog.locator('button[data-actor^="me-"]')
  await personal.first().waitFor()
  const rows = await personal.evaluateAll((items) =>
    items.map((item) => ({ actor: item.dataset.actor, text: item.innerText })),
  )
  assert.deepEqual(
    rows.map((row) => row.actor),
    roles.map((item) => item.actor),
  )
  for (const [i, row] of rows.entries()) assert(row.text.includes(roles[i].name), row.actor)
  const before = await p.locator('[data-phone-role]').getAttribute('data-phone-role')
  const tech = dialog.getByRole('switch', { name: 'Media Tech' })
  assert.equal(await tech.count(), 0)
  if (before === 'self' || before === 'me-admin')
    await p.screenshot({
      path: 'docs/результаты/роли/' + engine + '-access-' + before + '-' + p.viewportSize().width + '.png',
      animations: 'disabled',
    })
  assert(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1))
  const [reply] = await Promise.all([
    p.waitForResponse((r) => r.url() === origin + '/api/v3/test-roles' && r.request().method() === 'POST'),
    tap(p, dialog.locator('button[data-actor="' + role.actor + '"]')),
  ])
  assert.equal(reply.status(), 200, role.actor)
  const { boot } = await reply.json()
  assert.equal(boot.phoneRole, role.actor)
  await dialog.waitFor({ state: 'hidden' })
  await p.locator('[data-phone-role="' + role.actor + '"]').waitFor()
  await geometry(p)
  await tab.check()
  return boot
}

async function verifyProfile(p, original, boot, role) {
  const { actor, head = false, staff = 'none', level } = role
  const admin = staff !== 'none'
  assert.equal(boot.demo, false, actor)
  assert.equal(boot.stage, 'member')
  assert.equal(boot.me.id, original.me.id)
  assert.equal(boot.me.username, original.me.username)
  assert.equal(boot.me.verified, true)
  const { level: current, ...identity } = boot.me.profile
  const { level: initial, ...expected } = original.me.profile
  assert.deepEqual(identity, expected, 'При смене роли изменились данные личной анкеты')
  if (level) assert.equal(current, level, actor)
  assert.equal(boot.me.head, head, actor)
  assert.equal(boot.me.staff, staff, actor)
  assert.equal(boot.me.mediaTech, admin, actor)
  assert.equal(boot.rights.admin, admin, actor)
  assert.equal(boot.rights.senior, staff === 'senior', actor)
  assert.equal(boot.rights.special, head || admin, actor)
  const control = p.getByRole('button', { name: 'Сменить роль', exact: true })
  const box = await control.boundingBox()
  assert(box && box.width >= 44 && box.height >= 44, 'Размер кнопки смены роли')
  const description = await control.getAttribute('aria-describedby')
  assert(description)
  const roleLabel = p.locator('#' + description)
  if (actor === 'self') {
    assert((await roleLabel.textContent()).includes('Стажёр'))
    assert(await p.locator('.identity-name').isVisible())
  } else {
    assert(await roleLabel.isVisible())
    assert.equal(await roleLabel.innerText(), role.name)
  }
  if (actor === 'self') {
    assert.equal(current, initial)
    assert.deepEqual(boot.rights, original.rights)
  }
  await tap(p, 'Профиль · ' + expected.first)
  await title(p, 'Мой доступ')
  await seen(p, '@' + original.me.username)
  await seen(p, head || admin ? 'Доступ открыт' : 'Доступ закрыт')
  if (level || head) await seen(p, role.name)
  if (level === 'СО/ССФ') assert.equal(await p.getByText('СО/ССФ', { exact: true }).count(), 0)
  if (admin) {
    await tap(p, 'Админка')
    await title(p, 'Админка')
    await seen(p, 'Все заявки')
    assert.equal(await p.getByText('Проверка анкет', { exact: true }).count(), staff === 'senior' ? 1 : 0)
  } else await noStaffTools(p)
}

async function verifyBooking(tab, admin) {
  const { p } = tab
  await tap(p, 'Мои брони')
  await title(p, 'Мои брони')
  const [reply] = await Promise.all([
    p.waitForResponse(
      (r) => r.url() === origin + '/api/v3/rental/booking/1' && r.request().method() === 'GET',
    ),
    tap(p, p.getByRole('button').filter({ hasText: eventName })),
  ])
  assert.equal(reply.status(), 200)
  const card = await reply.json()
  assert.equal(card.mine, true)
  assert.equal(card.title, eventName)
  assert.equal(card.status, 'pending')
  assert.equal(!!card.staff, admin)
  await title(p, bookingTitle)
  await seen(p, eventName)
  if (admin) {
    assert.equal(card.staff.owner.id, tab.uid)
    await title(p, 'Работа команды')
  } else await noStaffTools(p)
  assert.equal(tab.writes(), 1)
  await tab.check()
}

async function verifyParticipants(tab, boot) {
  const { p } = tab
  const role = 'Старший админ Media Tech'
  const writes = []
  const track = (request) => {
    if (request.method() === 'POST' && request.url().startsWith(origin + '/api/v3/people/'))
      writes.push(request.url())
  }
  p.on('request', track)
  await tap(p, 'Участники')
  await title(p, 'Участники')
  const rows = p.locator('.directory-227 button.list-item')
  const own = rows.filter({ hasText: boot.me.profile.last + ' ' + boot.me.profile.first })
  await own.getByText(role, { exact: false }).waitFor()
  await tap(p, own)
  await screen(p, 'people/' + tab.uid)
  await title(p, 'Карточка участника')
  const card = p.locator('.directory-227 .detail')
  const tags = card.locator(':scope > .tags > .tag')
  assert.deepEqual(await tags.allTextContents(), [role])
  await card.getByText('Вернуть мои права', { exact: false }).waitFor()
  await button(card, 'Брони и встречи участника').waitFor()
  const controls = [
    'Изменить административные права',
    'Перепроверить профиль',
    'Ограничить доступ',
    'В архив',
  ]
  for (const name of [
    ...controls,
    'Изменить уровень',
    'Подтвердить вручную',
    'Привязать запись',
    'Отметить проверку',
    'Изменить',
    'Снять',
    'Восстановить',
  ])
    assert.equal(
      await card.getByRole('button', { name, exact: true, includeHidden: true }).count(),
      0,
      name,
    )
  await tap(p, card.locator('summary').filter({ hasText: 'История изменений' }))
  await card.getByText('Профиль подтверждён по Telegram ID', { exact: true }).waitFor()
  await tap(p, 'Назад')
  await tap(p, rows.filter({ hasText: 'Ветрова Ирина' }))
  await title(p, 'Карточка участника')
  assert.deepEqual(await tags.allTextContents(), ['Старший админ Media Tech'])
  assert.equal(await card.getByText('Вернуть мои права', { exact: false }).count(), 0)
  for (const name of [...controls, 'Изменить уровень']) await button(card, name).waitFor()
  await tap(p, 'Изменить административные права')
  const dialog = p.getByRole('dialog', { name: 'Изменить административные права' })
  const after = dialog.locator('.subcard').filter({ hasText: 'После изменения' }).locator('p').first()
  assert.equal(await dialog.getByRole('checkbox', { name: 'Media Tech' }).count(), 0)
  assert.equal(await after.textContent(), role)
  await tap(p, dialog.getByRole('checkbox', { name: 'Глава' }))
  assert.equal(await after.textContent(), 'Глава · ' + role)
  await dialog.getByLabel('Полномочия').selectOption('admin')
  assert.equal(await after.textContent(), 'Глава · Админ Media Tech')
  await tap(p, 'Отмена')
  await dialog.waitFor({ state: 'hidden' })
  assert.deepEqual(await tags.allTextContents(), ['Старший админ Media Tech'])
  p.off('request', track)
  assert.deepEqual(writes, [], 'Просмотр карточек и отмена прав не должны изменять профили')
  await tab.check()
  console.log(engine, '· своя карточка при примерке, чужие права и предпросмотр Media Tech · OK')
}

async function previewSettings(original) {
  const tab = await phone(browser, 'owner', 390, 'light', true)
  const { p } = tab
  await screen(p, 'home')
  // Telegram may keep document.hidden true for the foreground window on Mac.
  await p.emulateMedia({ reducedMotion: 'no-preference' })
  // WebKit dispatches the change to existing matchMedia listeners on the next paint.
  await p.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
  await p.evaluate(() => {
    Object.defineProperty(document, 'hidden', { value: true, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  const nav = p.locator('.footnav nav')
  await nav.getByRole('button', { name: 'Мои брони', exact: true }).press('Enter')
  await nav.locator('.ob-glider').waitFor()
  await p.evaluate(() => window.Telegram.WebApp.setActive(false))
  await nav.locator('.ob-glider').waitFor({ state: 'detached' })
  assert.equal(await nav.locator('[aria-current]').innerText(), 'Мои брони')
  await p.evaluate(() => window.Telegram.WebApp.setActive(true))
  await nav.getByRole('button', { name: 'Главная', exact: true }).press('Enter')
  await nav.locator('.ob-glider').waitFor()
  await p.evaluate(() => {
    delete document.hidden
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await screen(p, 'home')
  const role = roles.find((r) => r.actor === 'me-senior')
  const boot = await changeRole(tab, role)
  assert.equal(boot.me.id, original.me.id)
  await tap(p, 'Профиль · ' + original.me.profile.first)
  const settings = p.locator('.start-options')
  await tap(p, settings.locator('summary').filter({ hasText: 'Стартовый экран на время примерки' }))
  const select = settings.getByRole('group', { name: 'Стартовый экран', exact: true })
  const queue = select.getByRole('button', { name: 'Проверка анкет', exact: true })
  const [saved] = await Promise.all([
    p.waitForResponse(
      async (r) =>
        r.url() === origin + '/api/v3/bootstrap' && r.ok() && (await r.json()).me.start === 'queue',
    ),
    tap(p, queue),
  ])
  assert.equal((await saved.json()).phoneRole, 'me-senior')
  await queue.locator('svg').waitFor()
  assert.equal(await queue.getAttribute('aria-pressed'), 'true')
  assert.equal(await select.locator('[aria-pressed="true"]').count(), 1)
  await p.setViewportSize({ width: 1366, height: 840 })
  const restored = await changeRole(tab, { actor: 'self' })
  assert.equal(restored.me.start, original.me.start)
  await noStaffTools(p)
  const fresh = await changeRole(tab, role)
  assert.equal(fresh.me.start, original.me.start)
  await title(p, 'Админка')
  await p.reload()
  await screen(p, 'home')
  await p.locator('[data-phone-role="self"]').waitFor()
  await noStaffTools(p)
  await tab.check(2)
  console.log(engine, '· светлая тема, временная стартовая страница, ПК и сброс при перезагрузке · OK')
}

const browser = await { chromium, webkit }[engine].launch()
try {
  const tab = await phone(browser, 'owner', 320, 'dark')
  const original = await confirmOwner(tab)
  const capture = async (p, view) => {
    await p.evaluate(() => document.fonts.ready.then(() => true))
    await p.screenshot({
      path:
        'docs/результаты/интерфейс/' + engine + '-telegram-' + view + '-' + p.viewportSize().width + '.png',
      animations: 'disabled',
    })
  }
  await capture(tab.p, 'home')
  await createBooking(tab)
  for (const role of [...roles, { actor: 'self' }]) {
    const boot = await changeRole(tab, role)
    await verifyProfile(tab.p, original, boot, role)
    await capture(tab.p, role.actor)
    await verifyBooking(tab, boot.rights.admin)
    console.log(engine, role.actor, '· свой профиль и своя бронь · OK')
    if (boot.rights.senior) {
      await tap(tab.p, 'Админка')
      await title(tab.p, 'Админка')
      await verifyParticipants(tab, boot)
    }
  }
  assert.equal(await button(tab.p, 'Админка').count(), 0)
  await previewSettings(original)
  console.log(engine, '· шесть ролей на одном профиле, своя бронь 628 и возврат исходных прав · OK')
} finally {
  await browser.close()
}
