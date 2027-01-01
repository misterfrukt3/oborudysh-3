/** 15.14. Disposable demo, Monday 18 January 2027 at 09:00 Moscow time. */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const here = site.origin
const api = here + '/api/v3/'
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const phone = engine === webkit
const browser = await engine.launch()
const errors = []
const meeting = 'Занятие по свету'
const title = 'Запись в студии'
const moscow = (day, time) => '2027-01-' + day + 'T' + time + ':00+03:00'

async function actor(who) {
  async function send(url, body, session, expected = 200) {
    const response = await fetch(url, {
      method: body ? 'POST' : 'GET',
      redirect: 'error',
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
      body: body && JSON.stringify(body),
    })
    const data = await response.json()
    assert.equal(response.status, expected, new URL(url).pathname + ' ' + (data.code || ''))
    return data
  }
  const login = await send(here + '/local/launch', { actor: who })
  const auth = await send(api + 'session', { transport: 'memory', initData: login.initData })
  return (path, body, status) => send(api + path, body, auth, status)
}

async function open(who, route) {
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1366, height: 880 },
    isMobile: phone,
    hasTouch: phone,
    timezoneId: 'Asia/Yekaterinburg',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (err) => errors.push(err.message))
  await page.route('**/*', (r) => (new URL(r.request().url()).origin === here ? r.continue() : r.abort()))
  await page.goto(here + '/?as=' + who + '#' + route)
  return page
}

const button = (p, name) => p.getByRole('button', { name, exact: true })
const field = (p, name) => p.getByLabel(name, { exact: true })
const clock = (p, name) => field(p, 'Время · ' + name)
async function hit(p, target) {
  const control = typeof target === 'string' ? button(p, target) : target
  await control.waitFor()
  // Separate intentional presses on successive screens from an accidental double tap.
  await p.waitForTimeout(460)
  if (phone) await control.tap()
  else await control.click()
}

async function save(editor, version, affectsMeeting = true) {
  const pending = editor.waitForResponse(
    (r) => r.url() === api + 'rental/config' && r.request().method() === 'PUT',
  )
  await hit(editor, 'Сохранить график')
  const dialog = editor.locator('dialog[open]')
  if (affectsMeeting) {
    await dialog.getByText(meeting, { exact: false }).waitFor()
    await hit(editor, 'Применить расписание')
  }
  const response = await pending
  assert.equal(response.status(), 200)
  assert.equal((await response.json()).version, version + 1)
  await dialog.waitFor({ state: 'hidden' })
  return version + 1
}

async function prepareRoom(room) {
  await hit(room, 'Завтра')
  await hit(room, 'Студия 626 · свободно 09:00 – 21:30')
  await clock(room, 'Конец').fill('10:00')
  await hit(room, 'Далее')
  await room.locator('#field-title').fill(title)
  await room.locator('#field-org').selectOption({ label: 'Media BMSTU' })
  await hit(room, 'Белый фон')
}

// Keep the real browser request in flight until the other user's PUT has committed.
// No mocked response or reload. The application must reject the obsolete interval itself.
async function overlap(room, editor, version) {
  const url = api + 'rental/bookings'
  let release
  const pause = new Promise((resolve) => (release = resolve))
  await room.route(
    url,
    async (r) => {
      await pause
      await r.continue()
    },
    { times: 1 },
  )
  const sent = room.waitForRequest(url)
  const result = room.waitForResponse(url)
  try {
    await hit(room, 'Отправить заявку')
    const body = (await sent).postDataJSON()
    assert.equal(body.kind, '626')
    assert.equal(Date.parse(body.start), Date.parse(moscow(19, '09:00')))
    await save(editor, version)
  } finally {
    release()
  }
  const response = await result
  assert.equal(response.status(), 422)
  const message = await response.json()
  assert.equal(message.code, 'FIELDS')
  assert.match(message.fields.start, /Студия закрыта/)
  await room.getByText('Другие окна той же длительности').waitFor()
  const reason = room.locator('#field-period [role="alert"]')
  await reason.getByText(message.fields.start, { exact: true }).waitFor()
  assert.equal(await reason.count(), 1)
  assert.equal(await room.getByText(message.message, { exact: true }).count(), 0)
  assert(await button(room, 'Отправить заявку').isDisabled())
  assert.equal(await room.locator('#field-title').inputValue(), title)
  assert.equal(await button(room, 'Белый фон').getAttribute('aria-pressed'), 'true')
}

// No clicks, typing, navigation or reload in the applicant's form while the staff edit the rules.
async function checkUntouchedRoom(room, editor, version) {
  const hours = field(editor, 'Вторник')
  const submit = button(room, 'Отправить заявку')
  const reason = room.locator('#field-period [role="alert"]')
  const ready = async () => {
    await submit.and(room.locator('button:enabled')).waitFor()
    assert.equal(await reason.count(), 0)
    assert.equal(await room.locator('#field-title').inputValue(), title)
    assert.equal(await button(room, 'Белый фон').getAttribute('aria-pressed'), 'true')
  }

  const offline = (r) => r.abort('failed')
  await room.route(api + 'planning', offline)
  await hours.fill('11:15–19:00')
  version = await save(editor, version, false)
  await reason.filter({ hasText: 'Показаны данные последней проверки' }).waitFor()
  await reason.filter({ hasText: 'Студия закрыта' }).waitFor()
  assert(await submit.isDisabled())
  await room.unroute(api + 'planning', offline)

  await hours.fill('09:00–21:30')
  version = await save(editor, version, false)
  await ready()
  const options = field(editor, 'Подготовка · по одному варианту в строке')
  const original = await options.inputValue()
  await options.fill(
    original
      .split('\n')
      .filter((x) => x !== 'Белый фон')
      .join('\n'),
  )
  version = await save(editor, version, false)
  await reason.filter({ hasText: 'Часть оснащения недоступна' }).waitFor()
  assert(await submit.isDisabled())
  await options.fill(original)
  version = await save(editor, version, false)
  await ready()
  await hours.fill('11:10–19:00')
  version = await save(editor, version, false)
  await reason.filter({ hasText: 'Студия закрыта' }).waitFor()
  assert.equal(await reason.count(), 1)
  assert(await submit.isDisabled())
  return version
}

async function correctRoom(room) {
  await hit(room, button(room, 'Изменить время'))
  await room.locator('#field-start input:focus').waitFor()
  const fresh = 'Студия 626 · свободно 11:10 – 19:00'
  await button(room, fresh).waitFor()
  await button(room, 'Студия 628 · свободно 09:00 – 21:30').waitFor()
  assert.equal(await button(room, 'Студия 626 · свободно 09:00 – 21:30').count(), 0)
  assert.equal(await clock(room, 'Начало').inputValue(), '09:00')
  await room
    .locator('#field-start [role="alert"]')
    .filter({ hasText: /Студия закрыта/ })
    .waitFor()
  assert.equal(await room.getByText(/Студия закрыта/).count(), 1)
  assert(await button(room, 'Далее').isDisabled())
  await hit(room, fresh)
  await clock(room, 'Конец').fill('12:10')
  await hit(room, 'Далее')
  assert.equal(await room.locator('#field-title').inputValue(), title)
  assert.equal(await button(room, 'Белый фон').getAttribute('aria-pressed'), 'true')
  const result = room.waitForResponse(api + 'rental/bookings')
  await hit(room, 'Отправить заявку')
  const response = await result
  assert.equal(response.status(), 200)
  const { number } = await response.json()
  assert.notEqual(number, 1)
  await room.getByRole('heading', { name: 'Студия 626 №1' }).waitFor()
  return number
}

try {
  const owner = await actor('member')
  const senior = await actor('senior')
  const booking = await owner('rental/bookings', {
    kind: 'equipment',
    start: moscow(18, '09:30'),
    end: moscow(18, '10:30'),
    title: meeting,
    org: 'Media BMSTU',
    items: { 3: 1 },
  })
  const path = 'rental/booking/' + booking.number
  const work = 'work/' + booking.number
  await senior(path, { action: 'approve_take', version: booking.version })
  const before = await owner(path)
  assert.equal(before.status, 'approved')
  const { version } = await senior('rental/config')
  const [editor, room, calendar, employee, desk] = await Promise.all([
    open('senior', 'schedule'),
    open('member', 'studio/626'),
    open('member', 'gear-time'),
    open('senior', work),
    open('admin', 'desk'),
  ])
  const issue = button(employee, 'Сверить и выдать')
  const close = button(desk, 'До закрытия')
  const until = field(desk, 'До какого времени · мск')
  const today = calendar.locator('[data-day="2027-01-18"]')
  await issue.waitFor()
  await close.filter({ hasText: '21:30' }).waitFor()
  await hit(desk, close)
  assert.equal(await until.inputValue(), '21:30')
  await hit(calendar, today)
  await hit(calendar, today)
  await calendar.getByText('Передача разрешена. Выбери состав.').waitFor()
  assert.equal(await today.getAttribute('title'), 'Открыто по графику')
  assert.equal(await today.getAttribute('data-mark'), 'schedule')
  assert.equal(await today.getAttribute('data-agreement'), null)
  await clock(calendar, 'Возврат').fill('22:00')
  await calendar.getByText(/Согласуй встречу с куратором/).waitFor()
  assert.equal(await today.getAttribute('title'), 'Передача по согласованию')
  assert.equal(await today.getAttribute('data-mark'), 'schedule')
  assert.equal(await today.getAttribute('data-agreement'), 'true')
  assert.match(await today.getAttribute('aria-label'), /Передача по согласованию/)
  assert(await button(calendar, 'Применить срок').isEnabled())
  const saturday = calendar.locator('[data-day="2027-01-23"]')
  assert.equal(await saturday.getAttribute('title'), 'Передача закрыта')
  assert.equal(await saturday.getAttribute('data-agreement'), null)
  await clock(calendar, 'Возврат').fill('18:00')
  await calendar.getByText('Передача разрешена. Выбери состав.').waitFor()
  assert.equal(await today.getAttribute('data-agreement'), null)
  await prepareRoom(room)
  await hit(editor, 'Добавить исключение')
  assert.equal(await field(editor, 'Выдача').inputValue(), '')
  assert.equal(await field(editor, 'Приём').inputValue(), '')
  await hit(editor, 'Студия 626')
  await field(editor, 'Вторник').fill('11:10–19:00')
  await overlap(room, editor, version)

  // All of these screens were already open when the schedule changed.
  assert.deepEqual(
    (await owner('rental/mine')).items.map((r) => r.number),
    [booking.number],
  )
  await calendar.getByText('Выдача · закрыта').waitFor()
  await calendar
    .getByText(/Выдача в это время закрыта/)
    .first()
    .waitFor()
  assert.equal(await today.getAttribute('title'), 'Передача закрыта')
  assert.equal(await clock(calendar, 'Выдача').inputValue(), '10:00')
  assert.equal(await clock(calendar, 'Возврат').inputValue(), '18:00')
  await employee
    .getByText(/Выдача в это время закрыта/)
    .first()
    .waitFor()
  assert.equal(await issue.count(), 0)
  await desk.locator('button:disabled').filter({ hasText: 'До закрытия' }).waitFor()
  const issueCommand = { action: 'issue', version: before.version, units: [{ id: 6, model: 3, number: 1 }] }
  assert.equal((await senior(work, issueCommand, 422)).code, 'SCHEDULE')
  const saved = await owner(path)
  for (const key of ['start', 'end', 'status', 'version']) assert.equal(saved[key], before[key])
  assert.deepEqual((await senior(work)).held, [])
  const restored = await checkUntouchedRoom(room, editor, version + 1)
  const validNumber = await correctRoom(room)
  const valid = await owner('rental/booking/' + validNumber)
  assert.equal(Date.parse(valid.start), Date.parse(moscow(19, '11:10')))
  assert.equal(Date.parse(valid.end), Date.parse(moscow(19, '12:10')))

  // Issue and receipt have separate windows. Desk follows the latest closing time.
  await hit(editor, 'Техника')
  await field(editor, 'Выдача').fill('09:00–14:00')
  await save(editor, restored)
  await issue.waitFor()
  await calendar
    .getByText(/Приём в это время закрыт/)
    .first()
    .waitFor()
  await close.filter({ hasText: '14:00' }).waitFor()
  await hit(desk, close)
  assert.equal(await until.inputValue(), '14:00')
  await senior(work, issueCommand)
  await employee
    .getByText(/Приём в это время закрыт/)
    .first()
    .waitFor()
  const issued = await senior(work)
  assert.equal(issued.status, 'issued')
  assert.equal(
    (await senior(work, { action: 'receive', version: issued.version, units: [6] }, 422)).code,
    'SCHEDULE',
  )
  assert.equal((await senior(work)).held.length, 1)
  await field(editor, 'Приём').fill('09:00–18:25')
  await save(editor, restored + 1)
  await employee.locator('.wk-check').first().waitFor()
  await calendar.getByText('Передача разрешена. Выбери состав.').waitFor()
  assert.equal(await today.getAttribute('title'), 'Открыто по графику')
  assert.equal(await today.getAttribute('data-mark'), 'schedule')
  await close.filter({ hasText: '18:25' }).waitFor()
  await hit(desk, close)
  assert.equal(await until.inputValue(), '18:25')
  assert.deepEqual(errors, [])
  console.log(
    engine.name(),
    '15.14 schedule · calendar, studio, in-flight booking, staff actions and desk OK',
  )
} finally {
  await browser.close()
}
