/** Shared, closed-network Mini App browser harness. */
import assert from 'node:assert/strict'
const { TEST_ORIGIN: origin, TEST_ENGINE: engine } = process.env
assert.match(origin, /^https:\/\/127\.0\.0\.1:\d+$/)
assert(['chromium', 'webkit'].includes(engine))
const users = JSON.parse(process.env.FIXTURE_INIT)
assert(users.owner && users.guest && users.owner !== users.guest)
const actors = [
  'member',
  'head',
  'admin',
  'tech',
  'senior',
  'second',
  'manual',
  'trainee',
  'anna',
  'nick',
  'new',
  'missing',
  'duplicate',
  'auto',
  'expired',
  'self',
]
const errors = []
const switcher = 'button[aria-label="Сменить роль"]'
const picker = 'dialog[aria-label="Тестовые роли"]'
const button = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const screen = (p, name) =>
  p
    .locator('[data-screen="' + name + '"]')
    .first()
    .waitFor()
const title = (p, name) => p.getByRole('heading', { name, exact: true }).first().waitFor()
const seen = (p, text) => p.getByText(text, { exact: true }).first().waitFor()

function sdk(initData, colorScheme) {
  const events = new Map()
  window.Telegram = {
    WebApp: {
      initData,
      colorScheme,
      isActive: true,
      safeAreaInset: { top: 16, bottom: 9 },
      contentSafeAreaInset: { top: 12 },
      ready() {
        window.ready = true
      },
      expand() {
        window.expanded = true
      },
      onEvent(name, fn) {
        events.set(name, fn)
      },
      offEvent(name, fn) {
        if (events.get(name) === fn) events.delete(name)
      },
      changeTheme(value) {
        this.colorScheme = value
        events.get('themeChanged')?.()
      },
      setActive(value) {
        this.isActive = value
        events.get(value ? 'activated' : 'deactivated')?.()
      },
      BackButton: {
        show() {
          window.shown = true
        },
        hide() {
          window.shown = false
        },
        onClick(fn) {
          window.back = fn
        },
        offClick(fn) {
          if (window.back === fn) window.back = null
        },
      },
    },
  }
}

async function phone(browser, user, width, theme, memory = false) {
  const ctx = await browser.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width, height: width === 320 ? 640 : 844 },
    hasTouch: true,
    isMobile: true,
    reducedMotion: 'reduce',
    timezoneId: 'Europe/Moscow',
    colorScheme: theme,
    serviceWorkers: 'block',
  })
  if (memory) await ctx.addInitScript(() => Object.defineProperty(navigator, 'locks', { value: undefined }))
  const p = await ctx.newPage()
  p.setDefaultTimeout(20000)
  let documents = 0
  let bookings = 0
  const secrets = new Set([users.owner, users.guest])
  const urls = new Set()
  p.on('pageerror', () => errors.push('Ошибка страницы'))
  p.on('framenavigated', (f) => urls.add(f.url()))
  await ctx.routeWebSocket('**/*', (ws) => {
    errors.push('Неожиданный WebSocket')
    return ws.close()
  })
  await ctx.route('**/*', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    urls.add(url.href)
    if (url.origin !== origin || url.pathname.startsWith('/local/')) {
      errors.push('Попытка внешнего или локального демовхода')
      return route.abort()
    }
    const headers = req.headers()
    if (headers.authorization) secrets.add(headers.authorization.replace(/^Bearer /, ''))
    if (headers['x-csrf-token']) secrets.add(headers['x-csrf-token'])
    if (headers['x-training-session']) secrets.add(headers['x-training-session'])
    if (url.pathname === '/api/v3/rental/bookings' && req.method() === 'POST') bookings++
    if (url.pathname === '/') {
      documents++
      const response = await route.fetch({ maxRedirects: 0 })
      const html = await response.text()
      const sdkUrl = /https:\/\/telegram\.org\/js\/telegram-web-app\.js\?\d+/
      assert(sdkUrl.test(html))
      return route.fulfill({ response, body: html.replace(sdkUrl, '/phone-sdk.js') })
    }
    if (url.pathname === '/phone-sdk.js')
      return route.fulfill({
        contentType: 'text/javascript',
        body: '(' + sdk.toString() + ')(' + JSON.stringify(users[user]) + ',' + JSON.stringify(theme) + ')',
      })
    return route.continue()
  })
  const boot = p.waitForResponse((res) => res.url() === origin + '/api/v3/bootstrap' && res.ok())
  await p.goto(origin + '/' + (user === 'guest' ? '?as=senior' : '') + '#tgWebAppVersion=9.0')
  const initial = await (await boot).json()
  assert(!initial.rights.admin && !initial.rights.senior)
  await p.waitForFunction(() => window.ready && window.expanded)
  await p.locator('[data-screen]').first().waitFor()
  assert.equal(await p.locator('html').getAttribute('data-mode'), 'telegram')
  assert.equal(await p.locator('html').getAttribute('data-theme'), theme)

  async function check(expectedDocuments = 1) {
    assert.equal(documents, expectedDocuments, 'Смена роли перезагрузила Mini App')
    assert.deepEqual(errors, [])
    for (const cookie of await ctx.cookies()) if (cookie.value.length >= 16) secrets.add(cookie.value)
    const state = await p.evaluate(() =>
      JSON.stringify([
        location.href,
        history.state,
        localStorage,
        sessionStorage,
        [...document.links].map((link) => link.href),
      ]),
    )
    const exposed = state + '\n' + [...urls].join('\n')
    assert(!/auth_date|initData|Bearer|csrf|token|\/local\/launch/i.test(exposed))
    for (const secret of secrets)
      assert(!exposed.includes(secret) && !exposed.includes(encodeURIComponent(secret)), 'Утечка сессии')
  }
  return { p, check, uid: initial.me.id, writes: () => bookings }
}

async function tap(p, target) {
  const item = typeof target === 'string' ? button(p, target) : target
  await item.waitFor()
  // Distinct deliberate taps may land at the same point after replacing a dialog.
  await p.waitForTimeout(460)
  await item.tap()
}

async function geometry(p) {
  const role = p.locator(switcher)
  await role.waitFor()
  assert.equal(await role.count(), 1)
  const fits = await role.evaluate((el) => {
    const box = el.getBoundingClientRect()
    const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
    return (
      box.left >= 0 &&
      box.right <= innerWidth + 1 &&
      box.top >= 27 &&
      box.bottom <= innerHeight - 8 &&
      el.contains(hit) &&
      document.documentElement.scrollWidth <= innerWidth + 1 &&
      [...document.querySelectorAll('.work,.sheet-scroll,.apphead')].every(
        (node) => node.scrollWidth <= node.clientWidth + 2,
      )
    )
  })
  assert(fits, 'Переключатель перекрыт, выходит за безопасную область или экран прокручивается по ширине')
}

async function openPicker(p) {
  await geometry(p)
  await tap(p, p.locator(switcher))
  const dialog = p.locator(picker)
  await dialog.waitFor()
  const more = button(p, 'Сценарии с другими людьми')
  if (await more.isVisible()) await tap(p, more)
  const rows = dialog.locator('button[data-actor]')
  await rows.first().waitFor()
  const ids = await rows.evaluateAll((items) => items.map((item) => item.dataset.actor))
  assert.deepEqual(ids.sort(), [...actors].sort())
  assert(
    await dialog.evaluate((el) => {
      const box = el.getBoundingClientRect()
      return (
        box.left >= 0 &&
        box.right <= innerWidth + 1 &&
        box.top >= 0 &&
        box.bottom <= innerHeight + 1 &&
        [...el.querySelectorAll('.modal-body,button[data-actor]')].every((item) => {
          const r = item.getBoundingClientRect()
          return r.left >= 0 && r.right <= innerWidth + 1 && item.scrollWidth <= item.clientWidth + 2
        })
      )
    }),
    'Список ролей не помещается на телефоне',
  )
  return dialog
}

async function choose(session, actor, destination) {
  const { p } = session
  const dialog = await openPicker(p)
  await tap(p, dialog.locator('button[data-actor="' + actor + '"]'))
  await dialog.waitFor({ state: 'hidden' })
  await p
    .locator('[data-phone-role="' + actor + '"]')
    .first()
    .waitFor()
  await screen(p, destination)
  await geometry(p)
  await session.check()
}

async function noStaffTools(p) {
  for (const label of [
    'Админка',
    'Согласовать',
    'Согласовать и взять',
    'Назначить',
    'Вернуть на доработку',
  ])
    assert.equal(await button(p, label).count(), 0, label)
  assert.equal(await p.getByText(/Работа команды|Хронология/).count(), 0)
}

async function startRegistration(p, stage) {
  await tap(p, 'Начать регистрацию')
  await screen(p, 'rules')
  await tap(p, 'Принимаю правила')
  await screen(p, stage)
}

export {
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
  geometry,
  openPicker,
  choose,
  noStaffTools,
  startRegistration,
}
