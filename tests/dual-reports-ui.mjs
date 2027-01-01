// T21. The same account is active on two devices. Delivery is a database fixture.
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert.match(site.href, /^http:\/\/127\.0\.0\.1:\d+\/$/)
const personal = '/api/v3/reports/personal'
const send = 'Получить сводку сейчас'
const save = 'Сохранить настройки'
const button = (p, name) => p.getByRole('button', { name, exact: true })
const morning = (p) => p.getByLabel('Утро, мск')
const errors = []
const [mobile, desktop] = await Promise.all([webkit.launch(), chromium.launch()])

async function open(browser, alias, route) {
  const phone = browser === mobile
  const colorScheme = phone ? 'dark' : 'light'
  const p = await browser.newPage({
    viewport: phone ? { width: 390, height: 844 } : { width: 1280, height: 820 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(15000)
  p.on('pageerror', (e) => errors.push(e.message))
  await p.routeWebSocket('**/*', (ws) => {
    errors.push('unexpected websocket')
    return ws.close()
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    errors.push('non-loopback request blocked')
    return r.abort()
  })
  const boot = p.waitForResponse(site.origin + '/api/v3/bootstrap')
  await p.goto(site.origin + '/?as=' + alias + '#' + route)
  const { me } = await (await boot).json()
  assert.equal(me.staff, alias)
  assert.equal(await p.locator('html').getAttribute('data-theme'), colorScheme)
  assert.equal(await p.locator('script[type=module]').getAttribute('src'), process.env.ASSET)
  await button(p, alias === 'admin' ? send : 'Изменить административные права').waitFor()
  const viewport = await p.evaluate(() => [innerWidth, innerHeight])
  assert.deepEqual(viewport, phone ? [390, 844] : [1280, 820])

  return { p, id: me.id }
}

function response(p, method, path = personal) {
  return p.waitForResponse((r) => r.url() === site.origin + path && r.request().method() === method)
}
async function checkRevoked(p) {
  await p.locator('[data-screen="home"]').waitFor()
  assert.equal(await button(p, send).count(), 0)
  assert.equal(await button(p, 'Админка').count(), 0)
  assert.equal(await morning(p).count(), 0)
}

try {
  const [a, b] = await Promise.all([open(mobile, 'admin', 'digest'), open(desktop, 'admin', 'digest')])
  assert.equal(a.id, b.id)
  const { p: phone } = a,
    { p: pc } = b
  const { p: senior } = await open(desktop, 'senior', 'people/' + a.id)
  for (const p of [phone, pc]) assert.equal(await morning(p).inputValue(), '08:00')
  await morning(phone).fill('09:30')
  // WebKit can deliver touches while reporting zero navigator.maxTouchPoints.
  await phone.evaluate(() => {
    window.observedInput = []
    for (const name of ['touchstart', 'pointerdown']) {
      document.addEventListener(
        name,
        (event) => {
          if (event.isTrusted) window.observedInput.push(event.pointerType || event.type)
        },
        { capture: true, passive: true },
      )
    }
  })
  const updated = pc.waitForResponse(
    async (r) =>
      r.url() === site.origin + personal &&
      r.request().method() === 'GET' &&
      r.ok() &&
      (await r.json()).data.morningTime === '09:30',
  )
  const saved = response(phone, 'PUT')
  await button(phone, save).tap()
  assert.equal((await saved).status(), 200)
  const input = await phone.evaluate(() => window.observedInput)
  assert(input.includes('touch') || input.includes('touchstart'))
  await updated
  await pc.waitForFunction(() => document.querySelector('input[type=time]')?.value === '09:30')
  assert.equal(await morning(pc).inputValue(), '09:30')
  const sent = response(pc, 'POST')
  await button(pc, send).click()
  assert.equal((await (await sent).json()).status, 'sent')
  await button(pc, 'Открыть уведомления').waitFor()
  await button(senior, 'Изменить административные права').click()
  const dialog = senior.getByRole('dialog')
  await dialog.getByLabel('Полномочия').selectOption('none')
  await dialog.getByLabel('Срочно снять права и вернуть дела в очередь').check()
  await dialog.locator('#field-reason').fill('Учебное завершение смены')
  // Hold a real tap in transit until the senior has completed the change.
  let release
  const gate = new Promise((resolve) => {
    release = resolve
  })
  await phone.route(site.origin + personal, async (r) => {
    if (r.request().method() === 'POST') await gate
    await r.continue()
  })
  const pending = phone.waitForRequest((r) => r.url() === site.origin + personal && r.method() === 'POST')
  const denied = response(phone, 'POST')
  await button(phone, send).tap()
  await pending
  const revoked = response(senior, 'POST', '/api/v3/people/' + a.id + '/actions')
  try {
    await button(dialog, 'Сохранить права').click()
    assert.equal((await revoked).status(), 200)
  } finally {
    release()
  }
  assert.equal((await denied).status(), 403)
  await Promise.all([checkRevoked(phone), checkRevoked(pc)])
  for (const p of [phone, pc]) {
    await p.evaluate(() => {
      location.hash = 'digest'
    })
    await p.waitForFunction(() => location.hash === '#home')
    await checkRevoked(p)
  }
  assert.deepEqual(errors, [])
  console.log(
    'WebKit и Chromium · время сводки обновлено, отзыв прав остановил отправку и закрыл оба окна · OK',
  )
} finally {
  await Promise.all([mobile.close(), desktop.close()])
}
