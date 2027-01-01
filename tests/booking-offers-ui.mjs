/** Real, isolated bookings. No Telegram, external assets or mocked API responses. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const [member, admin, tech, senior, other] = await Promise.all(
  ['member', 'admin', 'tech', 'senior', 'head'].map(actor),
)
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const at = (time) => '2027-01-19T' + time + ':00+03:00'
const route = (r) => 'rental/booking/' + r.number
const change = (user, r, action, data = {}) => user(route(r), { version: r.version, action, ...data })
const slot = (kind, start, end) => ({ kind, start: at(start), end: at(end) })
const order = (user, interval, data = {}) =>
  user('rental/bookings', { title: 'Свет в кадре', org: 'Media BMSTU', ...interval, ...data })
const propose = (user, r, option) =>
  change(user, r, 'propose', { reason: 'Обсудим удобное время', options: [option] })
const button = (p, name) => p.getByRole('button', { name, exact: true })
const hit = async (control) => {
  await control.waitFor()
  // The app guards against a repeated physical press at the previous coordinates for 420 ms.
  await control.page().waitForTimeout(460)
  if (engine === 'webkit') await control.tap()
  else await control.click()
}

async function open(alias, r) {
  const phone = engine === 'webkit'
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    serviceWorkers: 'block',
    timezoneId: 'Asia/Yekaterinburg',
    reducedMotion: 'reduce',
    colorScheme: phone ? 'light' : 'dark',
  })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (error) => errors.push(error.message))
  await page.route('**/*', (r) => (new URL(r.request().url()).origin === site ? r.continue() : r.abort()))
  await page.goto(site + '/?as=' + alias + '#booking/' + r.number)
  return page
}

async function fit(page) {
  assert.deepEqual(
    await page.evaluate(() =>
      Array.from(document.querySelectorAll('body,.panel,.subcard,.modal-body,button'))
        .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
        .map((el) => [el.className, el.scrollWidth, el.clientWidth]),
    ),
    [],
  )
}

async function keepAndDelegate() {
  let r = await order(member, slot('equipment', '16:00', '18:00'), { items: { 3: 1 } })
  r = await propose(admin, r, slot('equipment', '16:30', '18:30'))
  const keep = 'Оставить исходное время'
  const author = await open('member', r)
  await button(author, 'Принять время').waitFor()
  assert.equal(await button(author, keep).count(), 0)
  await author.close()
  const p = await open('admin', r)
  await button(p, keep).waitFor()
  assert.equal(await button(p, 'Согласовать').count(), 0)
  await hit(button(p, keep))
  const modal = p.getByRole('dialog')
  await modal.getByText(/Заявку ещё нужно согласовать/).waitFor()
  await fit(p)
  await hit(button(modal, 'Назад'))
  assert((await member(route(r))).offer)
  await hit(button(p, keep))
  await hit(button(modal, keep))
  await button(p, 'Согласовать и взять').waitFor()
  const kept = await member(route(r))
  assert.equal(kept.offer, null)
  assert.equal(kept.status, 'pending')
  assert.equal(Date.parse(kept.start), Date.parse(at('16:00')))
  await p.close()

  const next = await change(admin, kept, 'approve_take')
  const target = (await tech('bootstrap')).me.id
  const sent = await change(admin, next, 'transfer', { slot: 'receiver', target })
  const colleague = await open('tech', sent)
  await colleague.getByText(/предлагает передачу · Приём/).waitFor()
  const history = colleague.locator('.rent-details').filter({ hasText: 'Хронология' })
  await hit(history.locator('summary'))
  const transfer = history.locator('.timeline-item').filter({ hasText: 'Предложена передача' })
  const pending = (await admin(route(sent))).staff
  await transfer.getByText('Задача · Приём техники', { exact: true }).waitFor()
  await transfer
    .getByText('Кому · ' + pending.team.find((x) => x.id === target).name, { exact: true })
    .waitFor()
  assert.equal(pending.receiver, (await admin('bootstrap')).me.id)
  await fit(colleague)
  await hit(button(colleague, 'Принять'))
  const invitation = colleague.getByRole('dialog')
  await invitation.getByText('Приём', { exact: true }).first().waitFor()
  await invitation.getByText(/18:00/).first().waitFor()
  await fit(colleague)
  await hit(button(invitation, 'Принять визит'))
  await invitation.waitFor({ state: 'hidden' })
  const assigned = (await admin(route(sent))).staff
  assert.equal(assigned.receiver, target)
  assert.equal(assigned.opener, (await admin('bootstrap')).me.id)
  await colleague.close()

  const cancellation = await open('admin', sent)
  const dialog = cancellation.getByRole('dialog')
  const team = dialog.getByRole('checkbox', { name: 'Команда не может провести встречу' })
  await hit(button(cancellation, 'Отказать'))
  await dialog.getByRole('textbox').waitFor()
  assert.equal(await team.count(), 0)
  await hit(button(dialog, 'Назад'))
  await dialog.waitFor({ state: 'hidden' })
  await hit(button(cancellation, 'Отменить бронь'))
  await hit(team)
  assert(await team.isChecked())
  await dialog.getByRole('textbox').fill('Сотрудники уехали на съёмку')
  await fit(cancellation)
  await hit(button(dialog, 'Отменить бронь'))
  await dialog.waitFor({ state: 'hidden' })
  const cancelled = await admin(route(sent))
  assert.equal(cancelled.status, 'cancelled')
  assert.equal(cancelled.staff.history[0].detail.teamUnavailable, true)
  assert.equal((await member(route(sent))).reason, 'Сотрудники уехали на съёмку')
  await cancellation.close()
}

async function occupiedStudio() {
  const room = await order(member, slot('626', '09:00', '11:00'), { needs: ['Белый фон', 'Хромакей'] })
  const gear = await order(member, slot('equipment', '09:00', '11:00'), {
    items: { 3: 1 },
    draftVersion: (await member('rental/draft')).version,
    linked: room.number,
  })
  const r = await propose(senior, await change(senior, room, 'approve_take'), slot('628', '11:15', '13:15'))
  await order(other, slot('628', '11:15', '13:15'))
  const p = await open('member', r)
  await p.getByText('Без опций · Хромакей', { exact: true }).waitFor()
  await hit(button(p, 'Принять время'))
  await p.getByText('Другие окна той же длительности').waitFor()
  await p.getByText(/Исходная бронь сохранена/).waitFor()
  assert.equal((await member(route(r))).version, r.version)
  const alternative = p.getByRole('button', { name: /Студия 628 .*13:30 – 15:30/ })
  await hit(alternative)
  const dialog = p.getByRole('dialog')
  const confirm = button(dialog, 'Отправить на согласование')
  await dialog.getByText(/Проверь сроки связанной техники/).waitFor()
  await fit(p)
  await hit(button(dialog, 'Назад'))
  await dialog.waitFor({ state: 'hidden' })
  assert.equal((await member(route(r))).version, r.version)
  await hit(alternative)
  await confirm.waitFor()
  await order(other, slot('628', '13:30', '15:30'))
  await dialog.getByText(/Это окно уже недоступно/).waitFor()
  assert(await confirm.isDisabled())
  await hit(button(dialog, 'Назад'))
  await dialog.waitFor({ state: 'hidden' })
  assert.equal((await member(route(r))).version, r.version)
  await hit(p.getByRole('button', { name: /Студия 628 .*15:45 – 17:45/ }))
  await hit(confirm)
  await dialog.waitFor({ state: 'hidden' })
  await p.getByText('На повторном согласовании', { exact: true }).first().waitFor()
  const after = await member(route(r))
  assert.equal(after.status, 'pending')
  assert.equal(after.kind, '628')
  assert.equal(after.offer, null)
  assert.equal(Date.parse(after.start), Date.parse(at('15:45')))
  assert.deepEqual(after.needs, ['Белый фон'])
  assert.deepEqual(after.reconfirm.sort(), ['opener', 'receiver'])
  assert.equal((await member(route(gear))).version, gear.version)
  assert.equal(await p.locator('.timeline-item').count(), 0)
  await p.close()
  const assistance = 'Поставить свет ' + 'Ф'.repeat(380)
  const extra = await change(member, after, 'edit', {
    needs: ['Белый фон', 'Помощь Media Tech'],
    assistance,
  })
  await change(member, extra, 'edit', { needs: [] })
  assert.equal((await member(route(r))).assistance, '')
  const staff = await open('senior', r)
  const history = staff.locator('.rent-details').filter({ hasText: 'Хронология' })
  await hit(history.locator('summary'))
  await history.getByText('Что понадобится · Белый фон, Хромакей → Белый фон', { exact: true }).waitFor()
  const cleared = history.locator('.timeline-item').filter({ hasText: 'Белый фон, Помощь Media Tech → —' })
  await cleared.getByText('Было · ' + assistance, { exact: true }).waitFor()
  await cleared.getByText('Стало · —', { exact: true }).waitFor()
  await hit(button(cleared, 'Показать полностью'))
  await fit(staff)
  await staff.close()
}

async function shortCorrection() {
  const today = (kind, start, end) => ({
    kind,
    start: '2027-01-18T' + start + ':00+03:00',
    end: '2027-01-18T' + end + ':00+03:00',
  })
  const correction = 'Вернуть на доработку'
  // The server clock is 09:00 Moscow. The WebView itself uses another time zone.
  for (const [kind, start, end] of [
    ['626', '17:00', '18:00'],
    ['628', '15:00', '16:00'],
  ]) {
    const r = await order(member, today(kind, start, end))
    const p = await open('senior', r)
    await p.getByText(/До начала брони осталось 8 часов или меньше/).waitFor()
    assert.equal(await button(p, correction).count(), 0)
    await button(p, 'Предложить перенос').waitFor()
    await button(p, 'Чат заявки').waitFor()
    await fit(p)
    await p.close()
  }
  const r = await order(member, today('628', '17:01', '19:00'))
  const p = await open('senior', r)
  await hit(button(p, correction))
  const popup = p.getByRole('dialog')
  await popup.getByRole('textbox').fill('Нужны ли стойки?')
  await hit(button(popup, correction))
  await popup.waitFor({ state: 'hidden' })
  await p.close()
  const author = await open('member', r)
  await author.getByText(/Исправь заявку до .*17:00 мск/).waitFor()
  await button(author, 'Исправить заявку').waitFor()
  await fit(author)
  await author.close()
  console.log(engine, '· 626 и 628, граница восьми часов по Москве · OK')
}

async function occupiedEquipment() {
  const stamp = (time) => '2027-01-21T' + time + ':00+03:00'
  const when = (start, end) => ({ kind: 'equipment', start: stamp(start), end: stamp(end) })
  const gear = async (user, start, end, items, extra = {}) =>
    order(user, when(start, end), {
      items,
      draftVersion: (await user('rental/draft')).version,
      ...extra,
    })
  const studio = await order(member, { ...when('11:00', '13:00'), kind: '626' })
  const items = { 1: 2, 2: 3 }
  const initial = await gear(member, '14:45', '16:45', items, { linked: studio.number })
  const r = await propose(admin, await change(admin, initial, 'approve_take'), when('11:15', '13:15'))
  await gear(other, '11:15', '13:15', { 1: 1 })
  await gear(tech, '13:15', '14:00', { 2: 1 })
  const p = await open('member', r)
  const preview = p.waitForRequest(
    (req) => req.url().endsWith('/planning') && req.postDataJSON()?.exclude === r.number,
  )
  await hit(button(p, 'Принять время'))
  const query = (await preview).postDataJSON()
  assert.deepEqual(query.items, items)
  assert.equal(query.view, 'cart')
  await p.getByText('Свободное время для всего состава').waitFor()
  await p.getByText(/Исходная бронь сохранена/).waitFor()
  const original = await member(route(r))
  assert.equal(original.version, r.version)
  assert.equal(original.status, 'approved')
  const choice = p.getByRole('button', { name: /Техника .*14:30 – 16:30/ })
  await hit(choice)
  const dialog = p.getByRole('dialog')
  const confirm = button(dialog, 'Отправить на согласование')
  await dialog.getByText(/Проверь время связанной студии отдельно/).waitFor()
  await fit(p)
  await hit(button(dialog, 'Назад'))
  await dialog.waitFor({ state: 'hidden' })
  assert.equal((await member(route(r))).version, r.version)
  await hit(choice)
  await confirm.waitFor()
  // A second booking now overlaps only our proposed hours including preparation.
  await gear(other, '13:45', '14:15', { 1: 1 })
  await dialog.getByText(/Это окно уже недоступно/).waitFor()
  assert(await confirm.isDisabled())
  await hit(button(dialog, 'Назад'))
  await dialog.waitFor({ state: 'hidden' })
  assert.equal((await member(route(r))).version, r.version)
  await hit(p.getByRole('button', { name: /Техника .*14:46 – 16:46/ }))
  await hit(confirm)
  await dialog.waitFor({ state: 'hidden' })
  await p.getByText('На повторном согласовании', { exact: true }).first().waitFor()
  const after = await member(route(r))
  assert.deepEqual(after.items, items)
  assert.equal(after.status, 'pending')
  assert.equal(after.offer, null)
  assert.equal(Date.parse(after.start), Date.parse(stamp('14:46')))
  assert.deepEqual(after.reconfirm.sort(), ['opener', 'receiver'])
  assert.equal((await member(route(studio))).version, studio.version)
  await fit(p)
  await p.close()
  console.log(engine, '· две модели, два конфликта, подтверждение и сохранение связанной студии · OK')
}

// A room may be blocked while a responsible employee is confirming the old time.
// The proposed room can also change its hours before the author decides.
async function closedStudio() {
  const day = '2027-01-20'
  const stamp = (time) => day + 'T' + time + ':00+03:00'
  const original = { kind: '626', start: stamp('10:00'), end: stamp('11:00') }
  const proposed = { kind: '628', start: stamp('11:30'), end: stamp('12:30') }
  const confirmed = await change(senior, await order(member, original), 'approve_take')
  const r = await propose(senior, confirmed, proposed)
  const [staff, author] = await Promise.all([open('senior', r), open('member', r)])
  const keep = 'Оставить исходное время'
  const accept = button(author, 'Принять время')
  await accept.waitFor()
  const calendar = author.getByText('В календарь', { exact: true })
  await calendar.waitFor()
  await hit(calendar)
  await author.getByText(/Запись разовая/).waitFor()
  const transfer = await open('member', r)
  await hit(button(transfer, 'Передача и возврат'))
  await transfer.getByText(/Снимки можно отправить с начала брони/).waitFor()
  await hit(button(staff, keep))
  const popup = staff.getByRole('dialog')
  await button(popup, keep).waitFor()
  const reason = 'Учебная закрытая подготовка'
  await senior('rental/blocks', { room: '626', start: original.start, end: original.end, reason })
  await popup.getByText(/Студия закрыта на это время/).waitFor()
  assert(await button(popup, keep).isDisabled())
  await hit(button(popup, 'Назад'))
  await popup.waitFor({ state: 'hidden' })
  assert.equal(await button(staff, keep).count(), 0)
  await author.getByText(/На выбранное время студия закрыта/).waitFor()
  for (const page of [author, staff, transfer])
    await page.getByText('Студия закрыта', { exact: true }).first().waitFor()
  for (const page of [author, staff]) {
    assert.equal(await page.getByText('В календарь', { exact: true }).count(), 0)
    assert.equal(await button(page, 'Передача и возврат').count(), 0)
    assert.equal(await button(page, 'Выдача и приём').count(), 0)
    await page.getByText(/старая запись не обновится сама/).waitFor()
    await fit(page)
  }
  assert.equal(await transfer.getByText(/Снимки можно отправить с начала брони/).count(), 0)
  assert(!(await transfer.locator('body').innerText()).includes(reason))
  await hit(button(transfer, 'К брони'))
  await transfer.getByText('Студия закрыта', { exact: true }).first().waitFor()
  await transfer.close()
  assert(!(await author.locator('body').innerText()).includes(reason))
  assert.equal((await member(route(r))).version, r.version)

  const schedule = await senior('rental/config')
  schedule.data['628'].exceptions[day] = { open: '13:00–21:30' }
  await senior('rental/config', { data: schedule.data, version: schedule.version }, 'PUT')
  const denied = author.waitForResponse(
    (res) => res.url().endsWith('/' + route(r)) && res.request().method() === 'POST',
  )
  await hit(accept)
  assert.equal((await denied).status(), 422)
  await author.getByText('Другие окна той же длительности').waitFor()
  await author.getByText(/Это окно тоже недоступно/).waitFor()
  assert.doesNotMatch(await author.locator('body').innerText(), /Исходная бронь сохранена/)
  const choice = author.getByRole('button', { name: /Студия 628 .*13:00 – 14:00/ })
  await hit(choice)
  const dialog = author.getByRole('dialog')
  await dialog.getByText(/Исходное время недоступно/).waitFor()
  assert.equal((await member(route(r))).version, r.version)
  await fit(author)
  await hit(button(dialog, 'Отправить на согласование'))
  await dialog.waitFor({ state: 'hidden' })
  await author.getByText('На повторном согласовании', { exact: true }).first().waitFor()
  const after = await member(route(r))
  assert.equal(after.status, 'pending')
  assert.equal(after.kind, '628')
  assert.equal(after.originalStudioClosed, false)
  assert.equal(after.offer, null)
  assert.equal(Date.parse(after.start), Date.parse(stamp('13:00')))
  await Promise.all([staff.close(), author.close()])
  console.log(engine, '· закрыли 626, поменяли часы 628, автор выбрал новое время · OK')
}

try {
  await keepAndDelegate()
  await occupiedStudio()
  await closedStudio()
  await shortCorrection()
  await occupiedEquipment()
  assert.deepEqual(errors, [])
  console.log(engine, '· исходное время, передача приёма, два конфликта студии и новая проверка · OK')
} finally {
  await browser.close()
}
