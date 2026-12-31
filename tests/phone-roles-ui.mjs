/** Signed loopback launch, one Mini App document for every role in the booking flow. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

import {
  origin,
  engine,
  switcher,
  picker,
  button,
  screen,
  title,
  seen,
  phone,
  tap,
  openPicker,
  choose,
  noStaffTools,
  startRegistration,
} from './phone-bridge.mjs'
async function booking(p, staff) {
  // Fragment navigation keeps the same document, SDK instance and role session.
  const [response] = await Promise.all([
    p.waitForResponse(
      (res) => res.url() === origin + '/api/v3/rental/booking/1' && res.request().method() === 'GET',
    ),
    p.evaluate(() => {
      location.hash = 'booking/1'
    }),
  ])
  assert.equal(response.status(), 200)
  const card = await response.json()
  assert.equal(card.mine, !staff)
  assert.equal(Date.parse(card.start), Date.parse('2027-01-19T14:15:00+03:00'))
  assert.equal(Date.parse(card.end), Date.parse('2027-01-19T15:15:00+03:00'))
  if (staff) assert(card.staff?.canDecide)
  else assert(!card.staff, 'Автор получил служебные данные предыдущей роли')
  await title(p, 'Студия 628 №1')
  await seen(p, 'Учебная запись в студии')
  await p
    .getByText(/14:15 – 15:15/)
    .first()
    .waitFor()
}

async function saveView(p, name) {
  await p.screenshot({
    path: 'docs/результаты/роли/' + engine + '-' + name + '.png',
    animations: 'disabled',
  })
}

async function exerciseRoles(owner) {
  const { p } = owner
  const pickerView = await openPicker(p)
  await tap(p, pickerView.locator('button[data-actor="expired"]'))
  await pickerView.getByText(/Сервер отклонил просроченный вход/).waitFor()
  await tap(p, pickerView.getByRole('button', { name: 'Закрыть' }))
  await screen(p, 'intro')
  await p.locator('[data-phone-role="self"]').waitFor()
  for (const [id, label] of [
    ['trainee', 'Стажёр'],
    ['manual', 'ССФ'],
    ['head', 'Глава'],
    ['admin', 'Админ'],
    ['tech', 'Админ Media Tech'],
    ['second', 'Старший'],
  ]) {
    await choose(owner, id, id === 'second' ? 'admin' : 'home')
    assert((await p.locator(switcher).innerText()).includes(label), id)
    if (id === 'tech') await saveView(p, 'tech')
  }
  console.log(engine, '· смена учебных профилей, доступ Media Tech и проверка срока входа · OK')
  // Максим остаётся старшим. Ирина теперь админ и не может работать с учебными часами.
  await p.evaluate(() => {
    location.hash = 'people/1'
  })
  await screen(p, 'people/1')
  await tap(p, 'Изменить административные права')
  await p.getByLabel('Полномочия').selectOption('admin')
  await p.locator('#field-reason').fill('Проверяем доступ после смены старшего')
  await tap(p, 'Сохранить права')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await choose(owner, 'member', 'home')
  await booking(p, false)
  await openPicker(p)
  await tap(p, 'Открыть бронь у старшего')
  await title(p, 'Работа команды')
  await p.locator('[data-phone-role="second"]').waitFor()
  await openPicker(p)
  await tap(p, 'Учебные часы и сброс')
  await screen(p, 'training')
  await p.locator('[data-phone-role="second"]').waitFor()
  await openPicker(p)
  await tap(p, 'Вернуться · София')
  await screen(p, 'booking/1')
  await p.locator('[data-phone-role="member"]').waitFor()
  await noStaffTools(p)
  console.log(engine, '· у действующего старшего открылись бронь и часы, сохранён возврат к автору · OK')
  for (const id of ['auto', 'nick', 'duplicate', 'new']) {
    await choose(owner, id, 'intro')
    await startRegistration(p, id === 'auto' ? 'match' : 'manual')
  }
  await choose(owner, 'missing', 'intro')
  await startRegistration(p, 'username')
  await tap(p, 'Проверить ещё раз')
  await p.getByText(/Имя пользователя пока не появилось/).waitFor()
  await p.getByRole('radio', { name: 'Имя появилось' }).check()
  await tap(p, 'Проверить ещё раз')
  await screen(p, 'manual')
  await choose(owner, 'anna', 'intro')
  await startRegistration(p, 'match')
  await tap(p, 'В данных есть ошибка')
  await screen(p, 'wrong')
  await tap(p, 'Видео')
  await tap(p, 'Фото')
  await p.locator('#field-note').fill('Уточните отдел, пожалуйста.')
  await choose(owner, 'missing', 'manual')
  assert.equal(await p.locator('#field-note').inputValue(), '')
  await choose(owner, 'anna', 'wrong')
  assert.equal(await p.locator('#field-note').inputValue(), 'Уточните отдел, пожалуйста.')
  await tap(p, 'Отправить на проверку')
  await title(p, 'Анкета отправлена')
  await tap(p, 'Открыть у старшего')
  await screen(p, 'review/34')
  await p.locator('[data-phone-role="second"]').waitFor()
  await tap(p, 'Вернуть на исправление')
  await tap(p, 'Отделы Media BMSTU')
  await p.locator('#field-reason').fill('Уточни отдел.')
  await tap(p, 'Отправить замечание')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await choose(owner, 'anna', 'waiting')
  await title(p, 'На исправлении')
  await tap(p, 'Исправить анкету')
  await tap(p, 'Видео')
  await tap(p, 'Отправить повторно')
  await title(p, 'Снова на проверке')
  await openPicker(p)
  await tap(p, 'Анкета №34 у старшего')
  await p.locator('[data-phone-role="second"]').waitFor()
  await title(p, 'Что изменилось в анкете')
  await tap(p, 'Подтвердить профиль')
  await tap(p, p.getByRole('radio', { name: 'Активист', exact: true }))
  await p.locator('#field-reason').fill('Подтверждено на учебном стенде.')
  await tap(p, 'Подтвердить уровень')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await choose(owner, 'anna', 'home')
  assert((await p.locator(switcher).innerText()).includes('Активист'))
  console.log(engine, '· варианты регистрации, черновик, исправление и решение с одного экрана · OK')
  await openPicker(p)
  await tap(p, 'Учебные часы и сброс')
  await screen(p, 'training')
  await p.locator('[data-phone-role="second"]').waitFor()
  await tap(p, 'Восстановить исходные данные')
  await tap(p, 'Начать новый сценарий')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await screen(p, 'training')
  await p.locator('[data-phone-role="senior"]').waitFor()
  await choose(owner, 'anna', 'intro')
  await choose(owner, 'self', 'intro')
  await noStaffTools(p)
  console.log(engine, '· сброс учебных данных и возврат в личный профиль · OK')
}

const browser = await { chromium, webkit }[engine].launch()
try {
  const owner = await phone(browser, 'owner', 320, 'dark')
  const { p } = owner
  await screen(p, 'intro')
  const greeting = await p.getByRole('heading', { level: 1 }).first().innerText()
  const dialog = await openPicker(p)
  await saveView(p, 'roles-dark')
  await p.waitForFunction(() => window.shown && typeof window.back === 'function')
  await p.evaluate(() => window.back())
  await dialog.waitFor({ state: 'hidden' })
  await screen(p, 'intro')
  await owner.check()
  await choose(owner, 'member', 'home')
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
  await p.locator('#field-title').fill('Учебная запись в студии')
  await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
  await p.locator('#field-note').fill('Тестовая съёмка')
  assert.equal(owner.writes(), 0)
  await tap(p, 'Отправить заявку')
  await title(p, 'Студия 628 №1')
  await seen(p, 'Ожидает согласования')
  await noStaffTools(p)
  assert.equal(owner.writes(), 1)

  await p.setViewportSize({ width: 390, height: 844 })
  await p.evaluate(() => window.Telegram.WebApp.changeTheme('light'))
  await p.locator('html[data-theme="light"]').waitFor()
  await openPicker(p)
  await saveView(p, 'roles-light')
  await tap(p, 'Открыть бронь у старшего')
  await title(p, 'Работа команды')
  await saveView(p, 'booking')
  await openPicker(p)
  await tap(p, 'Вернуться · София')
  await p.locator('[data-phone-role="member"]').waitFor()
  await title(p, 'Студия 628 №1')
  await noStaffTools(p)
  await choose(owner, 'senior', 'admin')
  await booking(p, true)
  await title(p, 'Работа команды')
  await tap(p, 'Согласовать')
  await tap(p, p.locator('dialog[open] .primary'))
  await seen(p, 'Согласована')
  await choose(owner, 'member', 'home')
  await booking(p, false)
  await seen(p, 'Согласована')
  await noStaffTools(p)
  await choose(owner, 'self', 'intro')
  assert.equal(await p.getByRole('heading', { level: 1 }).first().innerText(), greeting)
  assert.equal(owner.writes(), 1)
  await noStaffTools(p)
  await owner.check()

  await exerciseRoles(owner)
  const guest = await phone(browser, 'guest', 320, 'light')
  assert.equal(await guest.p.locator(switcher + ',' + picker + ',button[data-actor]').count(), 0)
  await noStaffTools(guest.p)
  await guest.check()
  // The host now has a confirmed profile too. Reloading a lab card must
  // return to personal home without looking up its number outside the lab.
  await startRegistration(p, 'match')
  await tap(p, 'Подтвердить и войти')
  await screen(p, 'home')
  await p.setViewportSize({ width: 1366, height: 800 })
  await choose(owner, 'senior', 'admin')
  await p.evaluate(() => {
    location.hash = 'booking/1'
  })
  await screen(p, 'booking/1')
  await p.waitForFunction(() => history.state?.training === true)
  const personalLookups = []
  p.on('request', (req) => {
    if (new URL(req.url()).pathname.includes('/rental/booking/') && !req.headers()['x-training-session'])
      personalLookups.push(true)
  })
  await p.reload()
  await p.locator('[data-phone-role="self"]').waitFor()
  await screen(p, 'home')
  await owner.check(2)
  await noStaffTools(p)
  assert.deepEqual(personalLookups, [])
  assert.equal(new URL(p.url()).hash, '#home')
  console.log(engine, '· ПК 1366 · перезагрузка учебной карточки вернула личную главную · OK')
  console.log(
    engine,
    '· телефон 320/390 · выбор ролей → 628 → согласование → автор → свой профиль и гость · OK',
  )
} finally {
  await browser.close()
}
