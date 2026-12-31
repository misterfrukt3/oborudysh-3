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
  assert.deepEqual(errors, [])
  console.log(engine, '· обе темы, только приём, передача, отзыв прав, архив техники и обеих студий · OK')
} finally {
  await browser.close()
}
