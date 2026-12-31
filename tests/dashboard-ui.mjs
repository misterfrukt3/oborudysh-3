/** Dashboard shortcuts and the working 2.27 interface. Local synthetic records only. */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'
import { checkOverview } from './home-overview-ui.mjs'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const here = site.origin
const api = here + '/api/v3/'
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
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

const getByButton = (p, name) =>
  p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
async function hit(p, target) {
  const button = typeof target === 'string' ? getByButton(p, target) : target
  await button.waitFor()
  // Separate deliberate gestures on two screens from an accidental double tap.
  await p.waitForTimeout(455)
  if (p.viewportSize().width < 800) await button.tap()
  else await button.click()
}
const path = 'docs/результаты/интерфейс/'
const errors = []
const response = (p, endpoint) =>
  p.waitForResponse(
    (r) =>
      r.url() === api + endpoint &&
      r.request().method() === (endpoint === 'tasks/query' ? 'POST' : 'GET') &&
      r.ok(),
  )
async function visit(p, actor, route) {
  await p.goto(here + '/?as=' + actor + '#' + route)
  await p
    .locator('[data-screen="' + route + '"]')
    .first()
    .waitFor()
}
async function inspect(p, name, theme) {
  await p.evaluate(() => document.fonts.ready.then(() => true))
  const width = p.viewportSize().width
  const issues = await p.evaluate(() => {
    const problems = []
    for (const element of document.querySelectorAll(
      'body,.work,.apphead,.home-choices,.launch-grid, .admin-227, .admin-stats, .home-upcoming,.profile-227,nav,.bk-time, .bk-card, .launch-room, .launch-board, .launch-kits, .admin-stats button, .apphead button, .footnav button',
    )) {
      if (!element.offsetWidth) continue
      const { x, right } = element.getBoundingClientRect()
      if (x < -1 || right > innerWidth + 1 || element.scrollWidth > element.clientWidth + 2)
        problems.push([
          element.tagName,
          element.className,
          x,
          right,
          element.scrollWidth - element.clientWidth,
        ])
    }
    for (const time of document.querySelectorAll('.bk-time time')) {
      if (!time.offsetWidth || getComputedStyle(time).visibility !== 'visible') continue
      const range = document.createRange()
      range.selectNodeContents(time)
      const lines = new Set(
        [...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)),
      )
      if (lines.size !== 1) problems.push(['.bk-time time', time.textContent, 'lines', lines.size])
    }
    const nav = document.querySelector('nav[aria-label="Основное меню"]')
    if (nav && nav.getBoundingClientRect().bottom > innerHeight + 1) problems.push(['navigation'])
    return problems
  })
  assert.deepEqual(issues, [], [engine.name(), theme, width, name, JSON.stringify(issues)].join(' '))
  await p.screenshot({
    path: path + [engine.name(), name, width, theme].join('-') + '.png',
    animations: 'disabled',
  })
}

async function checkPlanNavigation(p, today, touch) {
  // Start with an inherited dashboard filter and change both the day and the resource.
  await hit(p, 'Завтра')
  const date = p.getByLabel('Дата плана', { exact: true })
  assert.equal(await date.inputValue(), '2027-01-19')
  await hit(p, p.locator('.tp-more'))
  await hit(p, p.getByRole('group', { name: 'Ресурсы' }).getByRole('button', { name: 'Техника' }))
  await hit(p, 'Админка')
  await p.waitForURL(/#admin$/)
  const [fresh] = await Promise.all([response(p, 'tasks/query'), hit(p, 'Расписание')])
  const body = fresh.request().postDataJSON()
  assert.equal(body.view, 'day')
  assert.equal(body.date, today)
  assert.equal(body.quick, 'all')
  assert.equal(body.resource, 'all')
  assert.equal(body.staff, '')
  assert.equal(await p.locator('.tp-more').getAttribute('aria-expanded'), 'false')

  const title = 'Интервью с выпускником'
  const visit = p.locator('.tp-visit').filter({ hasText: title }).filter({ hasText: 'Возврат' })
  if (touch) {
    // Tuesday is initially open. Expand Monday by hand, then visit its booking.
    await hit(p, 'Завтра')
    await hit(p, 'Неделя')
    const days = p.locator('.task-week-mobile .tp-week-detail')
    await days.nth(1).locator('summary').waitFor()
    assert.equal(await days.nth(1).getAttribute('open'), '')
    await hit(p, days.first().locator('summary'))
    await p.locator('.tp-week-pick button[aria-pressed=true]').filter({ hasText: '18' }).waitFor()
    await hit(p, visit)
    await hit(p, p.locator('dialog[open] .task-open').filter({ hasText: title }))
    await p.waitForURL(/#booking\/\d+$/)
    await hit(p, 'Назад')
    await p.waitForURL(/#week$/)
    await visit.waitFor()
    assert.equal(await days.first().getAttribute('open'), '')
    assert.equal(await days.nth(1).getAttribute('open'), '')
    await hit(p, 'День')
    await p.waitForURL(/#day$/)
    assert.equal(await date.inputValue(), today)
  } else {
    // The booking has two visits. The selection must include the action, not just its number.
    await hit(p, visit)
    await hit(p, p.locator('.tp-preview .task-open').filter({ hasText: title }))
    await p.waitForURL(/#booking\/\d+$/)
    await hit(p, 'Назад')
    await p.waitForURL(/#day$/)
    await visit.waitFor()
    assert.equal(await visit.getAttribute('aria-pressed'), 'true')
    await p.locator('.tp-preview .task-open').filter({ hasText: title }).waitFor()
  }
}

async function exercise(width, height, theme, expected) {
  const touch = width < 800
  const p = await browser.newPage({
    viewport: { width, height },
    colorScheme: theme,
    isMobile: touch,
    hasTouch: touch,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
    timezoneId: 'Asia/Yekaterinburg',
  })
  p.setDefaultTimeout(25000)
  try {
    p.on('pageerror', (err) => errors.push(err.message))
    await p.route('**/*', (r) => (new URL(r.request().url()).origin === here ? r.continue() : r.abort()))
    await visit(p, 'member', 'home')
    const gear = p.locator('.launch-gear')
    await gear.waitFor()
    await p.locator('.bk-card').first().waitFor()
    assert.equal(await p.locator('.launch-room').count(), 2)
    assert.equal(await getByButton(p, 'Админка').count(), 0)
    const coords = await p.locator('.launch-grid>button').evaluateAll((nodes) =>
      nodes.map((x) => {
        const r = x.getBoundingClientRect()
        return [r.x, r.y, r.width, r.height]
      }),
    )
    assert.equal(coords.length, 5)
    assert(coords.every((r) => r[3] >= 44))
    assert.equal(coords[1][1], coords[2][1])
    assert(coords[1][0] + coords[1][2] <= coords[2][0])
    if (touch) assert.equal(coords[3][1], coords[4][1])
    else assert(coords[4][1] >= coords[3][1] + coords[3][3])
    if (touch) assert(Math.abs(coords[0][2] - (width - (width === 320 ? 22 : 32))) <= 2)
    await inspect(p, 'home', theme)
    await hit(p, p.locator('.bk-card').filter({ hasText: 'Интервью с выпускником' }))
    await p.waitForURL(/#booking\/\d+$/)
    await p.getByText('Интервью с выпускником', { exact: true }).first().waitFor()
    await inspect(p, 'pending', theme)
    await hit(p, 'Назад')
    await p.waitForURL(/#home$/)
    await hit(p, p.getByRole('button', { name: /^Профиль ·/ }).first())
    await p.getByRole('heading', { name: 'Профиль', exact: true }).waitFor()
    await inspect(p, 'profile', theme)
    await hit(p, 'Помощь и правила')
    const glossary = p.locator('dialog .rental-glossary')
    await hit(p, glossary.locator('summary'))
    await glossary.getByText('Куратор.', { exact: true }).waitFor()
    await hit(p, 'Закрыть')
    await hit(p, 'Мои брони')
    await p.locator('.bk-card').first().waitFor()
    await inspect(p, 'mine', theme)

    await visit(p, 'senior', 'admin')
    const pending = '1 На проверке'
    await getByButton(p, pending).waitFor()
    await inspect(p, 'admin', theme)
    for (const [label, slug] of [
      ['К выдаче · 2', 'issue'],
      ['К приёму · 2', 'receive'],
      [pending, 'pending'],
      ['0 На доработке', 'correction'],
      ['1 Согласованы', 'approved'],
      [pending, 'pending'],
    ]) {
      await getByButton(p, pending).waitFor()
      const [r] = await Promise.all([
        response(p, 'tasks/query'),
        (async () => {
          await hit(p, label)
          await p.waitForURL(new RegExp('#(?:orders/|day/[^/]+/)' + slug + '$'), { timeout: 8000 })
        })(),
      ])
      const body = r.request().postDataJSON()
      const results = await r.json()
      if (slug === 'receive' || slug === 'issue') {
        assert.equal(body.quick, slug)
        assert.equal(body.date, expected.date)
        assert.equal(body.view, 'day')
        assert.equal(body.resource, 'all')
        assert.equal(results.rows.length, expected[slug])
        assert(results.rows.every((t) => t.kind === 'equipment'))
        if (slug === 'issue' && theme === 'light' && width !== 320)
          await checkPlanNavigation(p, expected.date, touch)
      } else {
        assert.equal(body.view, 'orders')
        assert.equal(body.group, 'active')
        assert.deepEqual(body.filters, { kind: 'equipment', status: slug })
        assert.equal(results.counts.active, expected[slug])
        if (slug === 'pending') {
          const field = p.getByLabel('Поиск по заявкам', { exact: true })
          assert.equal(await field.inputValue(), '')
          // Typing into a filtered list should not alter the next dashboard shortcut.
          await field.fill('Другой поиск')
          await field.blur()
        }
      }
      await hit(p, 'Админка')
      await p.waitForURL(/#admin$/)
    }
    console.log(
      engine.name(),
      width,
      theme,
      '· главная, карточка, профиль, словарь, мои брони, админка и пять счётчиков · OK',
    )
  } catch (issue) {
    console.error('Ошибка перехода в тесте', engine.name(), width, theme, new URL(p.url()).hash, errors)
    await p.screenshot({ path: path + 'error-dashboard.png', animations: 'disabled' }).catch(() => {})
    throw issue
  } finally {
    await p.close()
  }
}
try {
  const owner = await actor('member')
  const senior = await actor('senior')
  assert.equal((await owner('tasks/overview', undefined, 404)).code, 'NOT_FOUND')
  const book = async (kind, title, hour, items) =>
    owner('rental/bookings', {
      kind,
      title,
      org: 'Media BMSTU',
      start: moscow(18, hour + ':00'),
      end: moscow(18, hour + ':45'),
      ...(items ? { items, draftVersion: (await owner('rental')).draft.version } : {}),
    })
  const r = await book('equipment', 'Съёмка лекции', '10', { 3: 1 })
  await senior('rental/booking/' + r.number, { action: 'approve_take', version: r.version })
  await book('equipment', 'Интервью с выпускником', '12', { 1: 1 })
  await book('628', 'Запись подкаста', '16')
  const counts = await senior('tasks/overview')
  assert.deepEqual(counts, {
    date: '2027-01-18',
    issue: 2,
    receive: 2,
    pending: 1,
    approved: 1,
    correction: 0,
  })
  for (const [w, h] of [
    [390, 786],
    [320, 640],
    [1280, 820],
  ])
    for (const theme of ['dark', 'light']) await exercise(w, h, theme, counts)
  await checkOverview(browser)
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
