/** Signed loopback launch, one Mini App document for every role in the booking flow. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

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

async function phone(browser, user, width, theme) {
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
  return { p, check, writes: () => bookings }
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

async function saveView(p, name) {
  await p.screenshot({
    path: 'docs/результаты/роли/' + engine + '-' + name + '.png',
    animations: 'disabled',
  })
}

async function startRegistration(p, stage) {
  await tap(p, 'Начать регистрацию')
  await screen(p, 'rules')
  await tap(p, 'Принимаю правила')
  await screen(p, stage)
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
    ['manual', 'СО/ССФ'],
    ['head', 'Глава'],
    ['admin', 'Администратор'],
    ['tech', 'Админ Media Tech'],
    ['second', 'Старший'],
  ]) {
    await choose(owner, id, id === 'second' ? 'admin' : 'home')
    assert((await p.locator(switcher).innerText()).includes(label), id)
    if (id === 'tech') await saveView(p, 'tech')
  }
  console.log(engine, '· восемь ролей и проверка срока входа · OK')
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
  await tap(p, 'Открыть у старшего')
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
  await tap(p, 'Восстановить исходные данные')
  await tap(p, 'Начать новый сценарий')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await screen(p, 'training')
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
