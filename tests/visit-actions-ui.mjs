/** 04.14, 04.19, 07.01. Real appointments on the per-engine loopback fixture. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const [member, admin, tech, senior] = await Promise.all(['member', 'admin', 'tech', 'senior'].map(actor))
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const at = (day, time) => '2027-01-' + day + 'T' + time + ':00+03:00'
const route = (r) => 'rental/booking/' + r.number
const act = (who, r, action, data = {}) => who(route(r), { version: r.version, action, ...data })
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
const visit = (page, label) =>
  page.locator('section.subcard').filter({ has: page.getByRole('heading', { name: label }) })

async function open(alias, r) {
  const phone = engine === 'webkit'
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    timezoneId: 'America/New_York',
    serviceWorkers: 'block',
    colorScheme: phone ? 'light' : 'dark',
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (error) => errors.push(error.message))
  await page.route('**/*', (r) => (new URL(r.request().url()).origin === site ? r.continue() : r.abort()))
  await page.goto(site + '/?as=' + alias + '#booking/' + r.number)
  await page.getByRole('heading', { name: 'Работа команды' }).waitFor()
  return page
}

async function fit(page) {
  await page.evaluate(() => document.fonts.ready)
  const overflow = await page.evaluate(() =>
    Array.from(document.querySelectorAll('body,.panel,.subcard,.modal-body,button'))
      .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
      .map((el) => [el.className, el.scrollWidth, el.clientWidth]),
  )
  assert.deepEqual(overflow, [])
}

async function press(el) {
  await el.waitFor()
  // The app rejects repeated physical presses at the same coordinates within 420 ms.
  await el.page().waitForTimeout(460)
  await el.tap()
}

async function release(page, what, visits, effect, apply = false) {
  const title = 'Освободить ' + what
  await press(button(page, title))
  const modal = page.getByRole('dialog')
  await modal.getByRole('heading', { name: new RegExp('^' + title + ' · ') }).waitFor()
  const rows = modal.locator('.subcard')
  assert.equal(await rows.count(), visits.length)
  for (const [i, [name, day, time]] of visits.entries()) {
    const row = rows.nth(i)
    await row.getByText(name, { exact: true }).waitFor()
    const text = (await row.innerText()).replace(/\s+/g, ' ')
    assert(text.includes(day + ' января 2027') && text.includes(time + ' мск'), text)
  }
  await modal.getByText(effect, { exact: false }).waitFor()
  await modal.getByText(/Бронь и согласование сохранятся/).waitFor()
  await fit(page)
  await press(button(modal, apply ? title : 'Назад'))
  await modal.waitFor({ state: 'hidden' })
}

async function gear() {
  const start = at(18, '09:00')
  const created = await member('rental/bookings', {
    kind: 'equipment',
    start,
    end: at(19, '17:20'),
    items: { 3: 1 },
    title: 'Смена в разных павильонах',
    org: 'Media BMSTU',
  })
  const approved = await act(admin, created, 'approve_take')
  const original = await admin(route(approved))
  const first = await open('admin', approved)
  const issue = ['Выдача', 18, '09:00']
  const receive = ['Приём', 19, '17:20']
  await release(first, 'оба визита', [issue, receive], 'Оба визита вернутся в очередь.')
  await release(first, 'выдачу', [issue], 'Приём остаётся за тобой.')
  assert.equal((await admin(route(approved))).version, original.version)
  await release(first, 'приём', [receive], 'Выдача остаётся за тобой.', true)
  await first.close()
  const freed = await admin(route(approved))
  assert.equal(freed.staff.opener, original.staff.opener)
  assert.equal(freed.staff.receiver, null)
  assert.equal(freed.approved, original.approved)
  assert.equal(freed.status, 'approved')

  const split = await act(tech, freed, 'take', { slot: 'receiver' })
  const moved = await act(member, split, 'edit', { start, end: at(19, '17:40') })
  const renewed = await act(admin, moved, 'approve')
  const card = await admin(route(renewed))
  assert.deepEqual(card.reconfirm.sort(), ['opener', 'receiver'])
  const p = await open('admin', renewed)
  const a = visit(p, 'Выдача · ' + card.opener)
  const b = visit(p, 'Приём · ' + card.receiver)
  await a.getByText('Подтверди время визита.').waitFor()
  await b.getByText('Ждём подтверждения времени.').waitFor()
  await b.getByText(/17:40 мск/).waitFor()
  assert.equal(await button(b, 'Подтверждаю').count(), 0)
  await fit(p)
  await press(button(a, 'Подтверждаю'))
  const modal = p.getByRole('dialog')
  await press(button(modal, 'Подтвердить новое время'))
  await modal.waitFor({ state: 'hidden' })
  await button(a, 'Подтверждаю').waitFor({ state: 'detached' })
  await b.getByText('Ждём подтверждения времени.').waitFor()
  await p.close()
  const pending = await tech(route(renewed))
  assert.deepEqual(pending.reconfirm, ['receiver'])
  const colleague = await open('tech', renewed)
  const updated = ['Приём', 19, '17:40']
  await release(colleague, 'приём', [updated], 'Выдача без изменений · ' + card.opener, true)
  await colleague.close()
  const after = await admin(route(renewed))
  assert.deepEqual(after.reconfirm, [])
  assert.equal(after.staff.opener, original.staff.opener)
  assert.equal(after.staff.receiver, null)

  const both = await act(admin, after, 'take', { slot: 'receiver' })
  await admin('work/' + both.number, {
    version: both.version,
    action: 'issue',
    units: [{ id: 6, model: 3, number: 1 }],
  })
  const issued = await open('admin', both)
  assert.equal(await issued.getByRole('button', { name: /^Освободить/ }).count(), 1)
  await release(issued, 'приём', [updated], 'Техника уже выдана.', true)
  await issued.close()
  const current = await admin(route(both))
  assert.equal(current.status, 'issued')
  assert.equal(current.staff.opener, original.staff.opener)
  assert.equal(current.staff.receiver, null)
}

async function studio() {
  const created = await member('rental/bookings', {
    kind: '628',
    start: at(20, '14:00'),
    end: at(20, '16:00'),
    title: 'Встреча в студии',
    org: 'Media BMSTU',
  })
  const approved = await act(senior, created, 'approve_take')
  const page = await open('senior', approved)
  const opening = ['Открытие', 20, '14:00']
  await release(page, 'открытие', [opening], 'Приём остаётся за тобой.')
  await release(
    page,
    'оба визита',
    [opening, ['Приём', 20, '16:00']],
    'Оба визита вернутся в очередь.',
    true,
  )
  await page.close()
  const current = await senior(route(approved))
  assert.equal(current.status, 'approved')
  assert.equal(current.staff.opener, null)
  assert.equal(current.staff.receiver, null)
}

try {
  await gear()
  await studio()
  assert.deepEqual(errors, [])
  console.log(engine, '· выдача, открытие, приём, оба визита и раздельное подтверждение времени · OK')
} finally {
  await browser.close()
}
