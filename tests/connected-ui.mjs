/** Две регистрации и решение старшего через отдельные сеансы одного локального HTTPS-приложения. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const origin = process.env.TEST_ORIGIN
assert.match(origin, /^https:\/\/127\.0\.0\.1:\d+$/)
const users = JSON.parse(process.env.FIXTURE_INIT)
const engine = process.env.TEST_ENGINE
const width = Number(process.env.TEST_WIDTH)
const mobile = width < 600
const theme = process.env.TEST_THEME
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const heading = (p, name) => p.getByRole('heading', { name, exact: true }).first().waitFor()
const screen = (p, name) =>
  p
    .locator('[data-screen="' + name + '"]')
    .first()
    .waitFor()
const demoLabels =
  /@demo_|Тестовая версия|Контакты вымышленные|Сменить роль|Выбрать роль|Учебные профили|Демо-режим|Учебные часы|Другой тестовый аккаунт|Команды тестового бота/i
const active = []
let stage = 'Запуск'
async function press(p, target) {
  const x = typeof target === 'string' ? button(p, target) : target
  await x.scrollIntoViewIfNeeded()
  await p.waitForTimeout(450)
  if (mobile) await x.tap()
  else await x.click()
}
async function check(p) {
  const body = await p.locator('body').innerText()
  assert(!demoLabels.test(body), stage)
  assert.equal(
    await p.locator('.contact, a[href*="t.me/demo_"], .role-bar, .inline-roles, [data-phone-role]').count(),
    0,
  )
  assert.equal(await p.locator('html').getAttribute('data-connected'), 'true')
  assert.equal(await p.locator('html').getAttribute('data-mode'), 'telegram')
  assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.onboarding,.sheet,.editor,dialog,.profile-about,.home-choices',
      ),
    ]
      .filter((x) => x.getClientRects().length && x.scrollWidth > x.clientWidth + 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [], stage)
}
function sdk(who) {
  return `const events = new Map()
  window.Telegram = { WebApp: {
    initData: ${JSON.stringify(users[who])},
    colorScheme: ${JSON.stringify(theme)},
    isActive: true, safeAreaInset:{top:16,bottom:9},contentSafeAreaInset:{top:12},
    onEvent(key,fn) {events.set(key,fn)},
    offEvent(key,fn) { if (events.get(key)===fn) events.delete(key) },
    ready(){ window.didReady=true }, expand(){ window.didExpand=true },
    resume(){ events.get("activated")?.() },
    openTelegramLink(){ throw new Error("Внешняя ссылка") },
    BackButton: {
      show(){}, hide(){}, onClick(f){window.back=f}, offClick(){window.back=null},
    },
  }}`
}
async function launch(who) {
  stage = 'Вход ' + who
  const context = await browser.newContext({
    ignoreHTTPSErrors: true,
    serviceWorkers: 'block',
    viewport: { width, height: mobile ? 700 : 860 },
    isMobile: mobile,
    hasTouch: mobile,
    colorScheme: theme,
    reducedMotion: 'reduce',
    timezoneId: 'America/New_York',
  })
  const p = await context.newPage()
  active.push(p)
  p.setDefaultTimeout(15500)
  p.on('pageerror', (err) => errors.push(err.message))
  const boots = []
  p.on('response', (r) => {
    if (r.url().endsWith('/api/v3/bootstrap') && r.ok()) boots.push(r)
  })
  const starts = []
  await context.route('**/*', async (r) => {
    const req = r.request()
    const url = new URL(req.url())
    if (
      url.origin !== origin ||
      /local\/launch|test-roles|auth_date|\/api\/v3\/(training|sim|test-table)/.test(req.url())
    ) {
      errors.push('Неожиданный адрес ' + url.origin + url.pathname)
      return r.abort()
    }
    if (url.pathname === '/') {
      const response = await r.fetch({ maxRedirects: 0 })
      const html = await response.text()
      const patched = html.replace(
        /https:\/\/telegram\.org\/js\/telegram-web-app\.js\?\d+/,
        '/fixture-sdk.js',
      )
      assert.notEqual(patched, html)
      return r.fulfill({ response, body: patched })
    }
    if (url.pathname === '/fixture-sdk.js')
      return r.fulfill({ contentType: 'text/javascript', body: sdk(who) })
    if (url.pathname === '/api/v3/session' && req.method() === 'POST')
      starts.push(req.postDataJSON().transport)
    return r.continue()
  })
  await context.routeWebSocket('**/*', (socket) => {
    errors.push('Неожиданный WebSocket')
    return socket.close()
  })
  // Поле as в ссылке для локальной версии не может подменить подписанную учётную запись.
  const path =
    '/?as=' + (who === 'reviewer' ? 'member' : 'senior') + '#tgWebAppData=placeholder&tgWebAppVersion=9.0'
  await p.goto(origin + path)
  await p.waitForFunction(() => window.didReady && window.didExpand)
  await screen(p, who === 'reviewer' ? 'home' : 'intro')
  assert.deepEqual(starts, ['cookie'])
  const cookie = (await context.cookies()).find((c) => c.name === '__Host-oborudysh')
  assert(cookie?.httpOnly && cookie.secure && cookie.sameSite === 'None')
  const boot = async () => await boots.at(-1).json()
  const b = await boot()
  assert(b.connected && !b.phoneRole && !b.training)
  assert.deepEqual(b.config.contacts, [])
  assert.equal(b.config.fallback.username, '')
  assert.equal(b.me.username, JSON.parse(new URLSearchParams(users[who]).get('user')).username)
  assert.equal(b.rights.senior, who === 'reviewer')
  assert.equal(b.rights.admin, who === 'reviewer')
  await check(p)
  return { p, boot }
}
async function enroll(who, person) {
  const actor = await launch(who)
  const { p, boot } = actor
  stage = 'Анкета ' + who
  await press(p, 'Начать регистрацию')
  await screen(p, 'rules')
  await check(p)
  await press(p, 'Принимаю правила')
  await screen(p, 'manual')
  const b = await boot()
  assert.equal(b.matchReason, 'nick')
  assert(!b.match && !b.rights.member)
  assert(!/Речная|Образцова|Полянский/.test(JSON.stringify(b)))
  await p.getByText('Совпал только ник.', { exact: false }).waitFor()
  for (const [k, v] of Object.entries(person)) {
    const field = p.locator('#field-' + k)
    assert.equal(await field.inputValue(), '')
    await field.fill(v)
  }
  await press(p, 'Media BMSTU')
  await press(p, 'Фото')
  await press(p, p.getByRole('radio', { name: 'Стажёр', exact: true }))
  await check(p)
  const [submitted] = await Promise.all([
    p.waitForResponse(
      (r) => r.url().endsWith('/registration/actions') && r.request().postDataJSON().action === 'submit',
    ),
    press(p, 'Отправить на проверку'),
  ])
  assert.equal(submitted.status(), 200)
  const data = submitted.request().postDataJSON().data
  assert.deepEqual(data.unit, ['Фотоотдел'])
  assert.equal(data.level, 'Стажёр')
  const result = await submitted.json()
  assert.equal(result.status, who === 'unique' ? 'approved' : 'pending')
  if (who === 'unique') {
    await screen(p, 'home')
    assert(!(await boot()).application)
  } else {
    await screen(p, 'waiting')
    await heading(p, 'Анкета отправлена')
    const waiting = await boot()
    assert(!waiting.rights.member && !waiting.me.verified && waiting.application.status === 'pending')
    assert(!/Образцова|Светлана/.test(JSON.stringify(waiting)))
    assert.equal(await p.locator('.launch-room').count(), 0)
    await check(p)
  }
  return actor
}
async function member({ p, boot }, unit, room) {
  stage = 'Проверка профиля ' + unit
  await heading(p, 'Главная')
  const b = await boot()
  assert(b.rights.member && !b.rights.admin && !b.rights.senior && !b.phoneRole)
  assert.deepEqual(b.me.profile.unit, [unit])
  assert.equal(b.me.profile.level, 'Активист')
  assert.equal(await button(p, 'Админка').count(), 0)
  await check(p)
  await press(p, 'Мой профиль')
  await heading(p, 'Профиль')
  const facts = p.locator('.profile-about')
  assert((await facts.innerText()).includes(unit.replace('отдел', '')))
  assert((await facts.innerText()).includes('Активист'))
  await check(p)
  await p.evaluate(() => window.back())
  await screen(p, 'home')
  await press(p, p.locator('.home-help'))
  const modal = p.getByRole('dialog')
  await button(modal, 'Написать команде').waitFor()
  assert.match(await modal.innerText(), /или отправь \/ask/)
  await check(p)
  await p.evaluate(() => window.back())
  await modal.waitFor({ state: 'hidden' })
  stage = 'Открытие студии ' + room
  await press(p, p.locator('.launch-' + room))
  await heading(p, 'Студия ' + room)
  const start = p.getByLabel('Время · Начало', { exact: true })
  const pause = p.locator('[data-booking-pause]')
  await p.locator('.studio-week').waitFor()
  if (room === '626') {
    await start.waitFor()
    assert.equal(await pause.count(), 0)
    await p.locator('.studio-week [aria-label*="свободно"]').first().waitFor()
  } else {
    await pause.waitFor()
    await p.getByText('Готовим расписание.', { exact: false }).first().waitFor()
    assert.equal(await start.count(), 0)
    assert.equal(await p.locator('.studio-week [aria-label*="свободно"]').count(), 0)
    assert.equal(await button(p, 'Далее').count(), 0)
  }
  assert.equal(await p.locator('.studio-column[aria-label="Студия 628"] .studio-slot.free').count(), 0)
  assert((await p.locator('.studio-column[aria-label="Студия 626"] .studio-slot.free').count()) > 0)
  await check(p)
  await p.evaluate(() => window.back())
  await screen(p, 'home')
  if (room === '628') {
    stage = 'Новые заявки на технику закрыты до подготовки каталога'
    await press(p, p.locator('.launch-gear'))
    await heading(p, 'Техника')
    await pause.waitFor()
    await p.getByText('Готовим расписание.', { exact: false }).first().waitFor()
    await check(p)
    await p.evaluate(() => window.back())
    await screen(p, 'home')
  }
  await p.reload()
  await screen(p, 'home')
  const again = await boot()
  assert.equal(again.me.id, b.me.id)
  assert.deepEqual(again.me.profile, b.me.profile)
  assert(
    !/auth_date|Bearer |csrf/.test(await p.evaluate(() => JSON.stringify([localStorage, sessionStorage]))),
  )
  await p.context().close()
}
async function decide(candidate) {
  const { p } = await launch('reviewer')
  stage = 'Решение проверяющего'
  await press(p, 'Админка')
  await button(p, 'Проверка анкет').waitFor()
  await check(p)
  await press(p, 'Проверка анкет')
  const row = p.locator('.list-item').filter({ hasText: 'Полянский' })
  await press(p, row.first())
  await button(p, 'Подтвердить профиль').waitFor()
  await p.getByText('Только ник', { exact: false }).first().waitFor()
  assert.equal(await button(p, 'Привязать запись').count(), 0)
  await check(p)
  await press(p, 'Подтвердить профиль')
  const modal = p.getByRole('dialog')
  await press(p, modal.getByRole('radio', { name: 'Активист', exact: true }))
  await modal.locator('#field-reason').fill('Личность и отдел проверены по учебному списку')
  await check(p)
  const [answer] = await Promise.all([
    p.waitForResponse((r) => /\/applications\/\d+\/actions$/.test(r.url())),
    press(p, button(modal, 'Подтвердить уровень')),
  ])
  assert.equal(answer.status(), 200)
  await modal.waitFor({ state: 'hidden' })
  await candidate.p.bringToFront()
  await candidate.p.evaluate(() => window.Telegram.WebApp.resume())
  await screen(candidate.p, 'home')
  await p.context().close()
}
try {
  const first = await enroll('unique', { last: 'Речная', first: 'Ольга', middle: 'Ивановна' })
  await member(first, 'Прод', '626')
  const disputed = await enroll('disputed', { last: 'Полянский', first: 'Павел', middle: 'Олегович' })
  await decide(disputed)
  await member(disputed, 'Фотоотдел', '628')
  assert.deepEqual(errors, [])
} catch (error) {
  console.error(engine, width, theme, stage, errors)
  for (const p of active) {
    if (p.isClosed()) continue
    console.error(
      await p
        .locator('[data-screen]')
        .first()
        .getAttribute('data-screen', { timeout: 1000 })
        .catch(() => null),
    )
    console.error((await p.locator('body').innerText()).slice(0, 600))
  }
  throw error
} finally {
  await browser.close()
}
