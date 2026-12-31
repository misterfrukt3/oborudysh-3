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
  await p.close()
}

try {
  await keepAndDelegate()
  await occupiedStudio()
  assert.deepEqual(errors, [])
  console.log(engine, '· исходное время, передача приёма, два конфликта студии и новая проверка · OK')
} finally {
  await browser.close()
}
