// Real HTTPS on loopback with a substitute SDK. All external traffic is denied.
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const { TEST_ORIGIN: origin, BASE_URL: review } = process.env
assert.match(origin, /^https:\/\/127\.0\.0\.1:\d+$/)
assert.match(review, /^http:\/\/127\.0\.0\.1:\d+\/$/)
const users = JSON.parse(process.env.FIXTURE_INIT)
const errors = []
const btn = (page, s) =>
  page.getByRole('button', { name: s, exact: true }).filter({ visible: true }).first()
const screen = async (page, stage) => {
  try {
    await page.locator('[data-screen="' + stage + '"]').waitFor()
  } catch (e) {
    console.error('stage', stage, 'actual', (await page.locator('body').innerText()).slice(0, 420))
    throw e
  }
}
const title = (p, s) => p.getByRole('heading', { name: s, exact: true }).first().waitFor()
const make = async (browser, actor, block = false, context = null) => {
  const p = context
    ? await context.newPage()
    : await browser.newPage({
        ignoreHTTPSErrors: true,
        viewport: { width: 390, height: 844 },
        hasTouch: true,
        isMobile: true,
        reducedMotion: 'no-preference',
        serviceWorkers: 'block',
      })
  p.setDefaultTimeout(20000)
  const attempts = []
  p.on('pageerror', (err) => errors.push(err.message))
  p.on('request', (req) => {
    if (req.url().includes('/session') && req.method() === 'POST')
      attempts.push(req.postDataJSON().transport)
    if (
      req.url().includes('/local/launch') ||
      req.url().includes('ALS-Sector') ||
      req.url().includes('auth_date')
    )
      errors.push('unsafe public path')
  })
  await p.route('**/*', async (r) => {
    const u = new URL(r.request().url())
    if (u.origin !== origin) {
      errors.push('external network')
      return r.abort()
    }
    if (u.pathname === '/') {
      const response = await r.fetch()
      const html = await response.text()
      assert(html.includes('telegram.org/js/telegram-web-app.js'))
      return r.fulfill({
        response,
        body: html.replace(/https:\/\/telegram\.org\/js\/telegram-web-app\.js\?\d+/, '/test-sdk.js'),
      })
    }
    if (u.pathname === '/test-sdk.js')
      return r.fulfill({
        contentType: 'text/javascript',
        body:
          'const events = new Map(); window.Telegram={WebApp:{isActive:true,' +
          'onEvent(k,f){events.set(k,f)},offEvent(k,f){if(events.get(k)===f)events.delete(k)},' +
          'resume(){events.get("activated")?.()},initData:' +
          JSON.stringify(users[actor] || '') +
          ',ready(){window.didReady=true},expand(){window.didExpand=true},colorScheme:"dark",safeAreaInset:{top:16,bottom:9},contentSafeAreaInset:{top:12},BackButton:{show(){window.shown=true},hide(){window.shown=false},onClick(fn){window.back=fn},offClick(){window.back=null}}}};',
      })
    if (u.pathname === '/api/v3/session' && block) {
      const res = await r.fetch()
      const headers = res.headers()
      delete headers['set-cookie']
      await p.context().clearCookies()
      return r.fulfill({ status: res.status(), body: await res.body(), headers })
    }
    return r.continue()
  })
  await p.goto(origin + '/?as=senior#tgWebAppData=placeholder&tgWebAppVersion=9.0')
  await p.waitForFunction(() => window.didReady && window.didExpand)
  assert.equal(await p.locator('html').getAttribute('data-mode'), 'telegram')
  assert.equal(await p.locator('html').getAttribute('data-theme'), 'dark')
  assert.equal(await p.evaluate(() => document.documentElement.style.getPropertyValue('--tg-top')), '28px')
  return { p, attempts }
}
const checkResume = async (p) => {
  // The host can activate a Mini App while the WebView still reports a hidden page.
  await p.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, value: true }))
  const updated = p.waitForResponse((r) => r.url().endsWith('/api/v3/bootstrap') && r.ok(), {
    timeout: 3500,
  })
  await p.evaluate(() => window.Telegram.WebApp.resume())
  await updated
  await p.evaluate(() => delete document.hidden)
  console.log('✓', p.context().browser().browserType().name(), '· возврат из свёрнутого Mini App')
}
// Same account, through the private gateway and a separate reviewer origin.
// No test-only role selector, demo token or local impersonation on the guest side.
const pilotThroughBridge = async (p, staff) => {
  const stage = new URL(p.url())
  assert.equal(stage.origin, origin)
  const tap = async (item) => {
    const target = typeof item === 'string' ? btn(p, item) : item
    await target.waitFor()
    await p.waitForTimeout(460)
    await target.tap()
  }
  await tap(p.locator('.launch-gear'))
  await title(p, 'Техника')
  await p.locator('.model-open').first().waitFor()
  assert.equal(await p.locator('.model-open').count(), 12)
  await p.evaluate(() => window.back())
  await title(p, 'Главная')
  let roomWrites = 0
  p.on('request', (req) => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/v3/rental/bookings') roomWrites++
  })
  await tap(p.locator('.launch-628'))
  await title(p, 'Студия 628')
  await tap('Завтра')
  await p
    .getByRole('button', { name: /Студия 628 · свободно/ })
    .first()
    .waitFor()
  const start = p.getByLabel('Время · Начало', { exact: true })
  const end = p.getByLabel('Время · Конец', { exact: true })
  await start.fill('14:15')
  await end.fill('17:15')
  await tap('Далее')
  await title(p, 'Бронь студии 628')
  await p.locator('#field-title').fill('Учебная запись в студии')
  await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
  await p.locator('#field-note').fill('Нужна тишина для записи')
  await tap(p.getByRole('button', { name: 'Изменить время', exact: true }))
  await title(p, 'Студия 628')
  assert.equal(await start.inputValue(), '14:15')
  assert.equal(await end.inputValue(), '17:15')
  await end.fill('15:15')
  await tap('Далее')
  await title(p, 'Бронь студии 628')
  assert.equal(await p.locator('#field-title').inputValue(), 'Учебная запись в студии')
  assert.equal(await p.locator('#field-org').inputValue(), 'Media BMSTU')
  assert.equal(await p.locator('#field-note').inputValue(), 'Нужна тишина для записи')
  assert.equal(roomWrites, 0)
  await tap('Отправить заявку')
  await title(p, 'Студия 628 №1')
  await p
    .getByText(/14:15 – 15:15/)
    .first()
    .waitFor()
  assert.equal(roomWrites, 1)
  await p.getByText('Ожидает согласования', { exact: true }).first().waitFor()
  assert.equal(await btn(p, 'Согласовать').count(), 0)
  await staff.goto(review + '#booking/1')
  await title(staff, 'Студия 628 №1')
  await btn(staff, 'Согласовать').click()
  await staff.locator('dialog .primary').click()
  await staff.getByText('Согласована', { exact: true }).first().waitFor()
  await p.evaluate(() => window.Telegram.WebApp.resume())
  await p.getByText('Согласована', { exact: true }).first().waitFor()
  assert.equal(await p.getByText(/Хронология/).count(), 0)
  await p.reload()
  await title(p, 'Студия 628 №1')
  await p.getByText('Согласована', { exact: true }).first().waitFor()
  assert.equal(await btn(p, 'Админка').count(), 0)
  assert.equal(await btn(p, 'Согласовать').count(), 0)
  assert(
    !/auth_date|initData|Bearer|csrf/.test(
      await p.evaluate(() => JSON.stringify([localStorage, sessionStorage])),
    ),
  )
  console.log('✓ Тестовый шлюз · каталог → назад в Mini App → 628 → решение на другом адресе → перезапуск')
}

const checkTabs = async (browser) => {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, serviceWorkers: 'block' })
  try {
    const first = await make(browser, 'match', false, context)
    await title(first.p, 'Главная')
    const second = await make(browser, 'match', false, context)
    await title(second.p, 'Главная')
    const other = await make(browser, 'manual', false, context)
    await screen(other.p, 'intro')
    for (const tab of [first, second, other]) {
      const response = tab.p.waitForResponse((r) => r.url().endsWith('/api/v3/bootstrap'))
      await tab.p.evaluate(() => window.Telegram.WebApp.resume())
      assert.equal((await response).status(), 200, 'Вход в соседней вкладке прервал сеанс')
      assert.equal(await tab.p.getByRole('heading', { name: 'Сеанс истёк' }).count(), 0)
      assert(
        !/token|csrf|auth_date|initData/i.test(
          await tab.p.evaluate(() => JSON.stringify([localStorage, sessionStorage])),
        ),
      )
    }
    assert.deepEqual(second.attempts, ['memory'])
    assert.deepEqual(other.attempts, ['memory'])
    assert.equal(await btn(other.p, 'Мой профиль').count(), 0)
    assert.equal(await btn(first.p, 'Начать регистрацию').count(), 0)
    await Promise.all(context.pages().map((p) => p.waitForLoadState('networkidle')))
    console.log('✓', browser.browserType().name(), '· три вкладки, два аккаунта, одновременные сессии')
  } finally {
    await context.close()
  }
}
// Telegram for macOS can suspend an animation while the WebView still accepts
// input. Freeze the moving layer and check both the committed choice and paint.
const checkHelp = async (p) => {
  await btn(p, 'Помощь').tap()
  await title(p, 'Помощь')
  const settle = () =>
    p
      .locator('dialog .ob-glider, dialog .ob-fill, dialog .ob-ink, dialog .ob-pivot, dialog .ob-clipped')
      .first()
      .waitFor({ state: 'detached', timeout: 1800 })
  const visual = (name) =>
    btn(p, name).evaluate((b) => {
      const style = getComputedStyle(b)
      const staticBackground = style.transitionDuration === '0s' || style.transitionProperty === 'transform'
      return [b.getAttribute('aria-pressed'), style.backgroundColor, staticBackground]
    })
  await btn(p, 'Светлая').evaluate((b) => {
    const watch = new MutationObserver(() => {
      const layer = b.querySelector('.ob-glider')
      const move = layer?.getAnimations().find((a) => a.id === 'ob-glide')
      if (!move) return
      watch.disconnect()
      move.pause()
      move.currentTime = 140
      window.frozenTheme = [
        b.getAttribute('aria-pressed'),
        getComputedStyle(layer).backgroundColor,
        move.playState,
      ]
    })
    watch.observe(b, { childList: true })
  })
  await btn(p, 'Светлая').tap()
  assert.equal(await p.locator('html').getAttribute('data-theme'), 'light')
  assert.deepEqual(await p.evaluate(() => window.frozenTheme), ['true', 'rgb(255, 255, 255)', 'paused'])
  await settle()
  assert.deepEqual(await visual('Светлая'), ['true', 'rgb(255, 255, 255)', true])
  const active = await visual('Все')
  await btn(p, 'Вход').tap()
  assert.equal(await btn(p, 'Вход').getAttribute('aria-pressed'), 'true')
  assert.equal(await btn(p, 'Все').getAttribute('aria-pressed'), 'false')
  await settle()
  assert.deepEqual(await visual('Вход'), active)
  assert.notEqual((await visual('Все'))[1], active[1])
  const question = p.locator('.question summary').filter({ hasText: 'Что делать, если данные чужие?' })
  await question.tap()
  assert.equal(
    await question.locator('svg').evaluate((el) => getComputedStyle(el).transitionDuration),
    '0s',
  )
  assert.equal(await p.locator('.question[open]').count(), 1)
  await btn(p, 'Профиль').tap()
  assert.equal(await p.locator('.question[open]').count(), 0, 'Открылся другой вопрос с тем же номером')
  await btn(p, 'Все').tap()
  await question.tap()
  const search = p.getByRole('searchbox', { name: 'Поиск по помощи' })
  await search.fill('чужие')
  assert.equal(await p.locator('.question').count(), 1)
  assert.equal(await p.locator('.question[open]').count(), 1)
  await search.fill('отдел')
  assert.equal(await p.locator('.question[open]').count(), 0)
  await search.fill('')
  await search.blur()
  await btn(p, 'Как в Telegram').tap()
  assert.equal(await p.locator('html').getAttribute('data-theme'), 'dark')
  assert.equal((await visual('Как в Telegram'))[0], 'true')
  await p.evaluate(() => window.back())
  await p.locator('dialog').waitFor({ state: 'hidden' })
  console.log(
    '✓',
    p.context().browser().browserType().name(),
    '· темы, фильтр, раскрытие и возврат из помощи',
  )
}
const enter = async (p) => {
  await screen(p, 'intro')
  await checkResume(p)
  await checkHelp(p)
  await btn(p, 'Начать регистрацию').tap()
  await screen(p, 'rules')
  assert(await p.evaluate(() => window.shown))
  await p.evaluate(() => window.back())
  await screen(p, 'intro')
  await p.waitForTimeout(470)
  await btn(p, 'Начать регистрацию').tap()
  await screen(p, 'rules')
  await p.waitForTimeout(480)
  await btn(p, 'Принимаю правила').tap()
}
const chromiumBrowser = await chromium.launch()
try {
  const { p, attempts } = await make(chromiumBrowser, 'match')
  await enter(p)
  await screen(p, 'match')
  assert.deepEqual(attempts, ['cookie'])
  const [cookie] = await p.context().cookies()
  assert(
    cookie?.name === '__Host-oborudysh' && cookie.secure && cookie.httpOnly && cookie.sameSite === 'None',
  )
  assert.equal(await p.evaluate(() => document.cookie), '')
  await btn(p, 'В данных есть ошибка').tap()
  await btn(p, 'Фото').tap()
  await btn(p, 'Отправить на проверку').tap()
  await title(p, 'Анкета отправлена')
  console.log('✓ Telegram SDK · HTTPS, cookie, BackButton, safe area, спорная анкета')
  const staff = await chromiumBrowser.newPage({ viewport: { width: 1366, height: 800 } })
  staff.setDefaultTimeout(20000)
  await staff.route('**/*', (r) => (r.request().url().startsWith(review) ? r.continue() : r.abort()))
  await staff.goto(review + '?as=anna#queue')
  await staff.locator('.list-item').first().click()
  await btn(staff, 'Подтвердить профиль').click()
  await staff.getByRole('radio', { name: 'Активист', exact: true }).check()
  await staff.locator('#field-reason').fill('Отдел проверен по тестовому списку.')
  await p.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, value: true }))
  await btn(staff, 'Подтвердить уровень').click()
  await title(p, 'Главная')
  await p.evaluate(() => delete document.hidden)
  await p.getByText('Активист', { exact: true }).first().waitFor()
  assert.equal(await btn(p, 'Админка').count(), 0)
  await p.waitForLoadState('networkidle')
  await p.reload()
  await title(p, 'Главная')
  assert(!(await p.locator('body').innerText()).includes('Страница недоступна'))
  assert(!(await p.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).includes('auth_date'))
  console.log('✓ Локальный проверяющий → результат на экране приглашённого → повторный запуск')
  await pilotThroughBridge(p, staff)
  await Promise.all([staff.waitForLoadState('networkidle'), p.waitForLoadState('networkidle')])
  await staff.close()
  await p.close()
  await checkTabs(chromiumBrowser)
  for (const user of ['anonymous', 'outside']) {
    const { p: bad } = await make(chromiumBrowser, user)
    await title(bad, 'Вход не выполнен')
    assert.equal(await bad.locator('[data-screen]').count(), 0)
    if (user === 'anonymous')
      assert(
        (await bad.getByRole('link', { name: 'Перейти в чат бота' }).getAttribute('href')).endsWith(
          '/test_placeholder_bot',
        ),
      )
    else assert((await bad.locator('body').innerText()).includes('приглашению'))
    await bad.waitForLoadState('networkidle')
    await bad.close()
  }
  console.log('✓ Прямой вход без SDK и подписанный вход без приглашения закрыты')
} finally {
  await chromiumBrowser.close()
}
const webkitBrowser = await webkit.launch()
try {
  await checkTabs(webkitBrowser)
  const { p, attempts } = await make(webkitBrowser, 'nick', true)
  await enter(p)
  await screen(p, 'manual')
  await p.locator('#field-last').waitFor()
  assert.equal(await p.locator('#field-last').inputValue(), '')
  assert(!(await p.locator('body').innerText()).includes('Чужакова'))
  assert.deepEqual(attempts, ['cookie', 'memory'])
  assert.equal((await p.context().cookies()).length, 0)
  const storage = await p.evaluate(() => JSON.stringify([localStorage, sessionStorage]))
  assert(!/token|csrf|auth_date|initData/i.test(storage))
  await p.waitForLoadState('networkidle')
  await p.close()
  console.log('✓ WebKit · cookie заблокирована, резервная сессия в памяти, чужая строка скрыта')
} finally {
  await webkitBrowser.close()
}
assert.deepEqual(errors, [])
