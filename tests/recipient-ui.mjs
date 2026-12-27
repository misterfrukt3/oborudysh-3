/** Т22 / 19.07. Local, synthetic author and employees. Read downloads without opening a calendar. */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const here = site.origin
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const mark = 'local-private-canary'
const text = 'Лекция, свет; съёмочная группа 🎥 и длинное название для проверки переноса строки'

async function actor(who) {
  async function send(path, body, session) {
    const res = await fetch(here + path, {
      redirect: 'error',
      method: body ? 'POST' : 'GET',
      headers: {
        Origin: here,
        'Content-Type': 'application/json',
        ...(session
          ? {
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
              'Idempotency-Key': randomUUID(),
            }
          : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    })
    const data = await res.json()
    assert.equal(res.status, 200, path + ' ' + (data.code || ''))
    return data
  }
  const login = await send('/local/launch', { actor: who })
  const auth = await send('/api/v3/session', { transport: 'memory', initData: login.initData })
  return (path, body) => send('/api/v3/' + path, body, auth)
}
const moscow = (date, t) => '2027-01-' + date + 'T' + t + ':00+03:00'
const utc = (v) => new Date(v).toISOString().replaceAll(/[-:]/g, '').slice(0, 15) + 'Z'
const local = (v) => new Date(Date.parse(v) + 3 * 3600000).toISOString().slice(11, 16)
const path = (r) => 'rental/booking/' + r.number
const change = (user, r, action, data = {}) => user(path(r), { version: r.version, action, ...data })
const exact = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()

async function open(who, route) {
  const phone = engine === webkit
  const p = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    timezoneId: 'Asia/Yekaterinburg',
    serviceWorkers: 'block',
    acceptDownloads: true,
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(25000)
  p.on('pageerror', (err) => errors.push(err.message))
  await p.route('**/*', (r) => (new URL(r.request().url()).origin === here ? r.continue() : r.abort()))
  await p.goto(here + '/?as=' + who + '&session=' + mark + '&filter=' + mark + '#' + route)
  return p
}
// Do not simulate a second physical press at the previous screen's coordinates.
async function hit(p, control) {
  await control.waitFor()
  await p.waitForTimeout(460)
  if (engine === webkit) await control.tap()
  else await control.click()
}

async function fit(p) {
  const bad = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.summary-card,.my-grid,.visit-contact,.rent-details,.panel,button',
      ),
    ]
      .filter((x) => x.clientWidth && x.scrollWidth - x.clientWidth > 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(bad, [])
}
async function verifySummaries(p, rows) {
  for (const r of rows) {
    const card = p.locator('.summary-card').filter({ hasText: r.title })
    await card.waitFor()
    const content = await card.innerText()
    assert(content.includes('Согласована') && content.includes('14:35') && content.includes('16:17'))
    assert(content.includes((r.kind === 'equipment' ? 'Выдача' : 'Открытие') + ' · Ожидается назначение'))
    assert(content.includes('Приём · ' + r.receiving.name))
    const kind = r.kind === 'equipment' ? 'Техника' : 'Студия ' + r.kind
    await exact(p, 'Чат · ' + kind + ' №' + r.displayNo).waitFor()
  }
  await fit(p)
}
async function showCalendar(p, r) {
  const calendar = p.locator('details').filter({ hasText: 'В календарь' })
  await hit(p, calendar.locator('summary'))
  await calendar.getByText(/не обновится сама/).waitFor()
  assert.equal(await calendar.getByRole('button').count(), r.kind === 'equipment' ? 2 : 1)
  await fit(p)
  return calendar
}
async function download(p, calendar, r, slot = 'start') {
  const gear = r.kind === 'equipment'
  const first = slot === 'start'
  const choice = gear ? (first ? /Получение техники/ : /Возврат техники/) : /Добавить время съёмки/
  const [file] = await Promise.all([
    p.waitForEvent('download'),
    hit(p, calendar.getByRole('button', { name: choice })),
  ])
  assert.equal(file.suggestedFilename(), 'booking-' + r.number + '-' + slot + '.ics')
  const chunks = []
  for await (const chunk of await file.createReadStream()) chunks.push(chunk)
  await file.delete()
  const data = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))
  assert(!data.includes(mark) && !data.includes(r.receiving.username) && !data.includes(r.receiving.name))
  assert(
    !/[?&](as|session|initData|token|actor|filter)=|ORGANIZER|ATTENDEE|CONTACT:|RRULE|RDATE/i.test(data),
  )
  assert(!/[\r\n]/.test(data.replaceAll('\r\n', '')))
  assert(data.split('\r\n').every((line) => Buffer.byteLength(line, 'utf8') <= 75))
  const lines = data.replaceAll('\r\n ', '').trim().split('\r\n')
  assert.deepEqual(
    lines.filter((v) => /^(BEGIN|END):/.test(v)),
    ['BEGIN:VCALENDAR', 'BEGIN:VEVENT', 'END:VEVENT', 'END:VCALENDAR'],
  )
  const read = (prop) => {
    const found = lines.filter((t) => t.startsWith(prop + ':'))
    assert.equal(found.length, 1, prop)
    return found[0].slice(prop.length + 1)
  }
  const start = first ? r.start : r.end
  const end = gear ? new Date(Date.parse(start) + 15 * 60000).toISOString() : r.end
  assert.equal(read('DTSTART'), utc(start))
  assert.equal(read('DTEND'), utc(end))
  assert(read('DESCRIPTION').includes(local(start) + ' – ' + local(end) + ' мск'))
  assert(
    read('SUMMARY').includes(
      '№' + r.displayNo + ' · ' + r.title.replaceAll(',', '\\,').replaceAll(';', '\\;'),
    ),
  )
  assert.equal(read('URL'), here + '/#booking/' + r.number)
  assert.equal(read('SEQUENCE'), String(r.version))
  return read('UID')
}

try {
  const owner = await actor('member'),
    senior = await actor('senior'),
    receiver = await actor('admin')
  const rows = []
  for (const [i, kind] of ['equipment', '626', '628'].entries()) {
    const data = {
      kind,
      start: moscow(19 + i, '14:35'),
      end: moscow(19 + i, '16:17'),
      title: text + ' ' + (i + 1),
      org: 'Media BMSTU',
      note: mark,
      ...(i ? {} : { items: { 1: 1 } }),
    }
    const created = await owner('rental/bookings', data)
    const approved = await change(senior, created, 'approve')
    await change(receiver, approved, 'take', { slot: 'receiver' })
    rows.push(await owner(path(created)))
  }
  const p = await open('member', 'home')
  await verifySummaries(p, rows)
  assert.deepEqual(
    rows.map((x) => x.displayNo),
    [1, 1, 1],
  )
  assert.equal(new Set(rows.map((x) => x.number)).size, 3)
  await hit(p, exact(p, 'Чат · Техника №1'))
  await p.waitForURL(/#chat\/1$/)
  await hit(p, exact(p, 'Мои брони'))
  await p.locator('.my-grid').waitFor()
  await verifySummaries(p, rows)
  const ids = new Set()
  let first
  for (const r of rows) {
    await hit(p, p.locator('.summary-card').filter({ hasText: r.title }))
    await p.locator('.visit-contact').first().waitFor()
    assert.equal(await p.locator('.visit-contact').count(), 2)
    assert((await p.locator('.visit-contact').first().innerText()).includes('Ожидается назначение'))
    assert((await p.locator('.visit-contact').last().innerText()).includes('@' + r.receiving.username))
    const calendar = await showCalendar(p, r)
    const id = await download(p, calendar, r)
    ids.add(id)
    if (r.kind === 'equipment') {
      first = id
      ids.add(await download(p, calendar, r, 'end'))
    }
    await hit(p, exact(p, 'Мои брони'))
    await p.locator('.my-grid').waitFor()
  }
  assert.equal(ids.size, 4)
  const moved = await change(owner, rows[0], 'edit', {
    start: moscow(19, '16:57'),
    end: moscow(19, '18:02'),
  })
  await hit(p, p.locator('.summary-card').filter({ hasText: rows[0].title }))
  await p.getByText('На повторном согласовании', { exact: true }).first().waitFor()
  assert.equal(await p.getByText('В календарь', { exact: true }).count(), 0)
  await change(senior, moved, 'approve')
  const current = await owner(path(moved))
  await p.reload()
  const calendar = await showCalendar(p, current)
  assert.equal(await download(p, calendar, current), first)
  await change(owner, current, 'cancel')
  await p.reload()
  await p.getByText(/удали сохранённую запись вручную/).waitFor()
  assert.equal(await p.getByText('В календарь', { exact: true }).count(), 0)
  await p.close()
  const outsider = await open('manual', 'booking/1')
  await outsider.getByText('Эта страница недоступна.', { exact: true }).first().waitFor()
  assert.equal(await outsider.getByText('В календарь', { exact: true }).count(), 0)
  assert(!(await outsider.locator('body').innerText()).includes(rows[0].title))
  assert.deepEqual(errors, [])
  console.log(
    engine.name(),
    'Т22 и 19.07 · приём без выдающего, чат, 5 файлов календаря, перенос и отмена · OK',
  )
} catch (error) {
  for (const context of browser.contexts())
    for (const p of context.pages()) {
      console.error(new URL(p.url()).hash, (await p.locator('body').innerText()).slice(-800))
    }
  throw error
} finally {
  await browser.close()
}
