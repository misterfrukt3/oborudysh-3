/** Т22. Active contacts follow the live assignment. History keeps the actual handover. */
import assert from 'node:assert/strict'
import { realpathSync, utimesSync } from 'node:fs'
import { basename, join } from 'node:path'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const marker = realpathSync(process.env.TEST_CLOCK)
assert(marker.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
assert.equal(basename(marker), engine + '.clock')
const at = (clock) => '2027-01-18T' + clock + ':00+03:00'
function jump(time) {
  const t = Date.parse(at(time)) / 1000
  utimesSync(marker, t, t)
}

const [author, senior, receiver, substitute] = await Promise.all(
  ['member', 'senior', 'admin', 'tech'].map(actor),
)
const person = async (send) => (await send('bootstrap')).me
const [curator, first, second] = await Promise.all([senior, receiver, substitute].map(person))
const name = (user) => user.profile.first + ' ' + user.profile.last
const path = (r) => 'rental/booking/' + r.number
const act = (who, r, action, data = {}) => who(path(r), { action, version: r.version, ...data })
const rows = []

async function revoke(id) {
  const subject = await senior('people/' + id)
  await senior('people/' + id + '/actions', {
    version: subject.version,
    action: 'rights',
    staff: 'none',
    head: false,
    mediaTech: false,
    reason: 'Учебное завершение смены',
    plan: { urgent: true },
  })
}

async function setup() {
  for (const [i, kind] of ['equipment', '626', '628'].entries()) {
    const r = await author('rental/bookings', {
      kind,
      start: at('14:' + ['00', '20', '40'][i]),
      end: at('16:' + ['00', '20', '40'][i]),
      title: 'Пробный кадр ' + (i + 1),
      org: 'Media BMSTU',
      ...(i ? {} : { items: { 3: 1 } }),
    })
    const approved = await act(senior, r, 'approve')
    await act(receiver, approved, 'take', { slot: 'receiver' })
    rows.push(await author(path(r)))
  }
}

async function finish(image) {
  const run = async (who, r, action, data = {}, photo = false) => {
    const target = 'work/' + r.number
    const { version } = await who(target)
    if (photo) {
      const { number } = await who(target + '/photos', { version, purpose: action, image })
      data.photos = [number]
    }
    return who(target, { action, version, ...data })
  }
  jump('14:50')
  await run(senior, rows[0], 'issue', { units: [{ id: 6, model: 3, number: 1 }] })
  for (const room of rows.slice(1)) await run(senior, room, 'open')
  jump('15:05')
  await run(receiver, rows[0], 'receive', { units: [6] }, true)
  for (const room of rows.slice(1)) {
    await run(author, room, 'submit', {}, true)
    await run(receiver, room, 'studio', { outcome: 'accept' })
  }
  await revoke(first.id)
}

const browser = await { chromium, webkit }[engine].launch()
const errors = []
const phone = engine === 'webkit'
async function open(theme) {
  const p = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: theme,
    reducedMotion: 'reduce',
    timezoneId: 'America/New_York',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(25000)
  p.on('pageerror', (err) => errors.push(err.message))
  await p.route('**/*', (r) => (new URL(r.request().url()).origin === site ? r.continue() : r.abort()))
  await p.goto(site + '/?as=member#home')
  await p.locator('.bk-list .summary-card').first().waitFor()
  assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
  return p
}

async function fit(p) {
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    Array.from(
      document.querySelectorAll('body,.summary-card,.bk-more,.panel,.visit-contact,.subcard,button'),
    )
      .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 2)
      .map((e) => [e.className, e.scrollWidth, e.clientWidth]),
  )
  assert.deepEqual(overflow, [])
}

const card = (p, r) => p.locator('button.summary-card').filter({ hasText: r.title })
const contact = (p) => p.locator('.visit-contact').last()
async function press(el) {
  await el.waitFor()
  await el.page().waitForTimeout(460)
  if (phone) await el.tap()
  else await el.click()
}
async function list(p, history = false) {
  for (const r of rows) {
    const start = r.kind === 'equipment' ? 'Выдача' : 'Открытие'
    const entry = card(p, r)
    await entry.getByText('Приём · ' + name(first), { exact: true }).waitFor()
    await entry
      .getByText(start + ' · ' + (history ? name(curator) : 'Ожидается назначение'), { exact: true })
      .waitFor()
    const text = await entry.innerText()
    assert(!text.includes(first.username) && !text.includes(second.username))
    if (!history) {
      assert(text.includes('Согласована'))
      await entry
        .locator('..')
        .getByRole('button', { name: /^Чат · / })
        .waitFor()
    } else assert(!text.includes('Ожидается назначение'))
  }
  await fit(p)
}

async function active(p) {
  await list(p)
  await press(p.getByRole('button', { name: 'Мои брони', exact: true }).first())
  await p.locator('.my-grid').waitFor()
  await list(p)
  for (const r of [...rows].reverse()) {
    await press(card(p, r))
    await contact(p)
      .getByText('@' + first.username, { exact: true })
      .waitFor()
    assert((await contact(p).innerText()).includes(name(first)))
    assert((await p.locator('.visit-contact').first().innerText()).includes('Ожидается назначение'))
    await p.getByRole('button', { name: /^Чат заявки/ }).waitFor()
    await fit(p)
    if (r !== rows[0]) await press(p.getByRole('button', { name: 'Мои брони', exact: true }).first())
  }
}

async function archive(p) {
  await press(p.getByRole('button', { name: 'Мои брони', exact: true }).first())
  await press(p.getByRole('button', { name: 'История', exact: true }))
  await list(p, true)
  for (const r of rows) {
    await press(card(p, r))
    await p
      .locator('.bk-followup')
      .getByText(/Приём · .*15:05 мск/)
      .first()
      .waitFor()
    const body = await p.locator('.bk-followup').innerText()
    assert(body.includes(name(first)) && body.includes(name(curator)))
    assert(body.includes('14:50 мск') && !body.includes(first.username))
    assert.equal(await p.locator('.visit-contact').count(), 0)
    await fit(p)
    await press(p.getByRole('button', { name: 'Назад', exact: true }).first())
    await card(p, r).waitFor()
  }
}

// Т22. Сдача до конца брони без отметки открытия не закрывает студию.
async function earlyReturn([p, staff], image, kind, start, end, now) {
  const moved = kind === '628'
  const created = await author('rental/bookings', {
    kind,
    start: at(start),
    end: at(end),
    title: 'Ранняя сдача ' + kind,
    org: 'Media BMSTU',
  })
  const approved = await act(senior, created, 'approve_take')
  if (moved) {
    const changed = await act(author, approved, 'edit', { start: at(start), end: at('19:15') })
    await act(senior, changed, 'approve')
  } else {
    await act(senior, approved, 'propose', {
      reason: 'Обсудим другое время',
      options: [{ kind, start: at('19:00'), end: at('20:00') }],
    })
  }
  const before = await author(path(created))
  if (moved) assert.deepEqual([...before.reconfirm].sort(), ['opener', 'receiver'])
  else assert(before.offer)
  jump(now)
  const url = (role) => site + '/?as=' + role + '#booking/' + created.number
  const btn = (page, name) => page.getByRole('button', { name, exact: true })
  await p.goto(url('member'))
  await press(btn(p, 'Сдать студию'))
  await p
    .locator('.wk-photos input[type=file][multiple]')
    .first()
    .setInputFiles({
      name: 'studio.png',
      mimeType: 'image/png',
      buffer: Buffer.from(image.split(',')[1], 'base64'),
    })
  await p.locator('.wk-frame img').first().waitFor()
  await press(btn(p, 'Отправить на проверку'))
  await p.getByRole('heading', { name: 'Фото от автора' }).waitFor()
  await press(btn(p, 'К брони'))
  await p
    .locator('.bk-guidance')
    .getByText(/Сдача зафиксирована/)
    .waitFor()
  await contact(p)
    .getByText('@' + curator.username, { exact: true })
    .waitFor()
  assert.doesNotMatch(await p.locator('.bk-actions').innerText(), /Предложен перенос|Выбери другое время/)
  await fit(p)

  const waiting = await author(path(created))
  assert.equal(waiting.status, 'returned')
  assert(waiting.submitted && !waiting.closed && !waiting.issued)
  assert.equal(waiting.offer, null)
  assert(!waiting.action && !waiting.canEdit)
  assert.deepEqual(waiting.reconfirm, moved ? ['receiver'] : [])
  for (const key of ['number', 'displayNo', 'kind', 'start', 'end', 'approved', 'receiving'])
    assert.deepEqual(waiting[key], before[key], key)
  const summary = (await author('rental')).items.find((x) => x.number === created.number)
  assert.equal(summary.next, waiting.next)
  assert(!summary.action && !summary.closed)

  await staff.goto(url('senior'))
  await btn(staff, 'Освободить приём').waitFor()
  assert.equal(
    await staff
      .getByRole('button', {
        name: /Освободить открытие|Освободить оба визита|Предложить перенос|Оставить исходное время/,
      })
      .count(),
    0,
  )
  if (moved) {
    await press(btn(staff, 'Подтверждаю'))
    await press(btn(staff.getByRole('dialog'), 'Подтвердить новое время'))
    await btn(staff, 'Подтверждаю').waitFor({ state: 'detached' })
    const confirmed = await author(path(created))
    assert.deepEqual(confirmed.reconfirm, [])
    assert.equal(confirmed.status, 'returned')
    assert.deepEqual(confirmed.receiving, before.receiving)
  }
  await press(btn(staff, 'Выдача и приём'))
  await btn(staff, 'Принять студию').waitFor()
  assert.equal(await btn(staff, 'Отметить передачу студии').count(), 0)
  await press(btn(staff, 'Принять студию'))
  await press(btn(staff, 'Подтвердить приём'))
  await staff.locator('.wk [data-step="closed"]').waitFor()
  assert.equal((await author(path(created))).status, 'closed')
  console.log(engine, kind, '· ранняя сдача без отметки открытия, контакт и приём · OK')
}

try {
  await setup()
  const pages = []
  for (const theme of ['dark', 'light']) {
    const p = await open(theme)
    pages.push(p)
    await active(p)
  }
  await act(senior, rows[0], 'assign', { slot: 'receiver', target: second.id })
  for (const p of pages) {
    await contact(p)
      .getByText('@' + second.username, { exact: true })
      .waitFor()
    assert(!(await contact(p).innerText()).includes(first.username))
  }
  await revoke(second.id)
  for (const p of pages) {
    await contact(p).getByText('Ожидается назначение', { exact: true }).waitFor()
    assert(!(await contact(p).innerText()).includes(second.username))
  }
  const restored = await act(receiver, await author(path(rows[0])), 'take', { slot: 'receiver' })
  await act(senior, restored, 'take', { slot: 'opener' })
  const image = await pages[0].evaluate(() => {
    const c = document.createElement('canvas')
    c.width = c.height = 32
    const ctx = c.getContext('2d')
    ctx.fillStyle = '#7243c4'
    ctx.fillRect(0, 0, c.width, c.height)
    return c.toDataURL('image/png')
  })
  await finish(image)
  for (const p of pages) await archive(p)
  await earlyReturn(pages, image, '626', '17:00', '18:00', '17:10')
  await earlyReturn(pages, image, '628', '18:15', '19:00', '18:25')
  assert.deepEqual(errors, [])
  console.log(engine, '· обе темы, только приём, передача, отзыв прав, архив техники и обеих студий · OK')
} finally {
  await browser.close()
}
