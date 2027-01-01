/** Browser checks for shared motion. Uses the disposable Monday fixture in browser_suite. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (root, name) => root.getByRole('button', { name, exact: true })
const open = (p, alias, route) => p.goto(site.origin + '/?as=' + alias + '#' + route)
const seen = (p, id, part = '') =>
  p.waitForFunction(
    ([name, selector]) =>
      window.events.some(([id, target]) => id === name && (!selector || target.includes(selector))),
    [id, part],
  )
const clear = (p) =>
  p.evaluate(() => {
    window.events = []
  })
const pressed = (g) => g.locator(':scope > button:is([aria-pressed=true],[aria-current=page])')
const settle = (p) =>
  p.locator('.ob-glider,.ob-ink,.ob-pivot,.ob-track').first().waitFor({ state: 'detached' })

async function page(mobile, theme) {
  const p = await browser.newPage({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1366, height: 892 },
    colorScheme: theme,
    hasTouch: mobile,
    isMobile: mobile,
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'no-preference',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(9000)
  p.on('pageerror', (e) => errors.push(e.message))
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    errors.push('external request')
    return r.abort()
  })
  await p.addInitScript(() => {
    window.events = []
    const watched = new WeakSet()
    const frame = () => {
      for (const effect of document.getAnimations()) {
        if (watched.has(effect)) continue
        watched.add(effect)
        const el = effect.effect?.target
        if (!el) continue
        const part = [el.id, el.getAttribute('class'), el.parentElement?.getAttribute('class')].join(' ')
        window.events.push([effect.id || effect.animationName, part])
      }
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
  return p
}

async function navigation(p, mobile, theme) {
  await open(p, 'member', 'home')
  const scope = mobile ? '.footnav nav' : '.apphead nav'
  const nav = p.locator(scope)
  await nav.waitFor()
  await p.locator('.home-help').waitFor()
  assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
  await p.evaluate(() => document.fonts.ready)
  const mine = button(nav, 'Мои брони')
  const home = button(nav, 'Главная')
  if (mobile) await mine.tap()
  else await mine.click()
  await seen(p, 'ob-glide')
  await settle(p)
  assert.equal(await pressed(nav).innerText(), 'Мои брони')
  const strip = p.locator('.bk-tools .tab-strip')
  await clear(p)
  await button(strip, 'История').press('Enter')
  await seen(p, 'ob-glide', 'ob-pivot')
  await settle(p)
  assert.equal(await pressed(strip).innerText(), 'История')
  await button(strip, 'Активные').press('Enter')
  await p.locator('[data-screen="mine"]').first().waitFor()
  await settle(p)
  // Stop halfway, then reverse at the same paint position, before the next frame.
  const result = await nav.evaluate(async (el) => {
    const frame = () => new Promise((resolve) => requestAnimationFrame(resolve))
    const [back, next] = el.children
    back.click()
    await frame()
    await frame()
    const first = el.querySelector('.ob-glider')
    if (!first) return { error: 'first' }
    const move = first.getAnimations()[0]
    move.pause()
    move.currentTime = 165
    await frame()
    const x = first.getBoundingClientRect().x
    next.click()
    await frame()
    const second = el.querySelector('.ob-glider')
    if (!second) return { error: 'second' }
    const effect = second.getAnimations()[0]
    effect.pause()
    effect.currentTime = 0
    return {
      start: x,
      reversed: second.getBoundingClientRect().x,
      count: el.querySelectorAll('.ob-glider').length,
      time: effect.effect.getTiming().duration,
    }
  })
  assert.equal(result.count, 1, JSON.stringify(result))
  assert(Math.abs(result.start - result.reversed) < 2, JSON.stringify(result))
  assert(result.time >= 140 && result.time < 420)
  // A paused WebView must settle even if its animation clock never finishes.
  await settle(p)
  assert.equal(await pressed(nav).innerText(), 'Мои брони')
  await clear(p)
  await home.press('Enter')
  await seen(p, 'ob-glide')
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await settle(p)
  await clear(p)
  await mine.press('Enter')
  await p.locator('.bk-tools').waitFor()
  await home.press('Enter')
  await p.locator('.home-help').waitFor()
  assert.deepEqual(await p.evaluate(() => window.events.filter(([id]) => id?.startsWith('ob-'))), [])
  assert.equal(await pressed(nav).innerText(), 'Главная')
  await p.emulateMedia({ reducedMotion: 'no-preference' })
  await p.locator('.home-help').press('Enter')
  await seen(p, 'ob-popup')
  const question = p.locator('dialog .help-question').first()
  await question.locator('summary').press('Enter')
  await question.locator('p').waitFor()
  assert(await question.evaluate((el) => el.open))
  await p.keyboard.press('Escape')
  await p.locator('dialog').waitFor({ state: 'hidden' })
  await button(p, 'Мой профиль').press('Enter')
  const themes = p.locator('.profile-227 .themes')
  await clear(p)
  await button(themes, theme === 'light' ? 'Тёмная' : 'Светлая').press('Enter')
  await seen(p, 'ob-glide')
  await settle(p)
  assert.equal(await pressed(themes).count(), 1)
  assert.equal(await p.locator('html').getAttribute('data-theme'), theme === 'light' ? 'dark' : 'light')
  await button(p, 'Изменить данные').press('Enter')
  const org = p.locator('#field-org')
  const ssf = button(org, 'ССФ')
  await ssf.waitFor()
  if ((await ssf.getAttribute('aria-pressed')) === 'true') {
    await ssf.press('Enter')
    await p.locator('#field-faculty').waitFor({ state: 'detached' })
  }
  await clear(p)
  await ssf.press('Enter')
  await p.locator('#field-faculty').waitFor()
  await seen(p, 'ob-mark')
  await seen(p, 'ob-in', 'field')
  assert.equal(await button(org, 'ССФ').getAttribute('aria-pressed'), 'true')
  assert(await p.evaluate(() => document.body.scrollWidth <= innerWidth + 1))
  console.log(
    engine,
    mobile ? '390' : '1366',
    theme,
    '· разворот, остановка, минимум движения, помощь, оформление и анкета · OK',
  )
}

async function booking(p) {
  const head = await actor('head'),
    senior = await actor('senior')
  async function book(day, title, action) {
    const row = await head('rental/bookings', {
      kind: 'equipment',
      title,
      org: 'Media BMSTU',
      items: { 1: 1 },
      start: '2027-01-' + day + 'T14:00:00+03:00',
      end: '2027-01-' + day + 'T16:00:00+03:00',
      draftVersion: (await head('rental/draft')).version,
    })
    if (action)
      await senior('rental/booking/' + row.number, {
        action,
        version: row.version,
        ...(action === 'correct' ? { reason: 'Уточни комплект' } : {}),
      })
    return head('rental/booking/' + row.number)
  }
  const corrected = await book(22, 'Запись в пятницу', 'correct')
  await book(19, 'Репортаж во вторник', 'approve')
  await book(20, 'Интервью в среду', 'approve')
  const pending = await book(21, 'Выпуск в четверг')
  await open(p, 'head', 'mine')
  const cards = p.locator('.bk-list .bk-entry')
  await cards.nth(3).waitFor()
  assert.equal(await cards.first().getAttribute('data-booking'), String(corrected.number))
  await head('rental/booking/' + corrected.number, {
    action: 'edit',
    version: corrected.version,
    note: 'Комплект уточнён',
  })
  await seen(p, 'ob-reorder')
  await seen(p, 'ob-advance')
  await seen(p, 'ob-status')
  await seen(p, 'ob-clock')
  await cards.last().getByText('На повторном согласовании', { exact: true }).waitFor()
  assert.equal(await cards.last().getAttribute('data-booking'), String(corrected.number))
  assert.equal(await cards.count(), 4)
  const current = await head('rental/booking/' + corrected.number)
  await clear(p)
  await head('rental/booking/' + corrected.number, {
    action: 'edit',
    version: current.version,
    start: '2027-01-21T09:30:00+03:00',
    end: '2027-01-21T11:30:00+03:00',
  })
  await seen(p, 'ob-reorder')
  assert.equal(await cards.last().getAttribute('data-booking'), String(pending.number))
  assert.equal(await p.evaluate(() => window.events.filter(([id]) => id === 'ob-status').length), 0)
  await open(p, 'head', 'ask')
  const ask = p.locator('.tk-ask')
  const link = ask.getByRole('combobox', { name: /Бронь, если/ })
  await link.selectOption({ index: 1 })
  await ask.locator('.tk-attached').waitFor()
  await seen(p, 'ob-in', 'tk-attached')
  const anon = ask.getByLabel('Отправить анонимно')
  await anon.check()
  await seen(p, 'ob-switch-on')
  await ask.locator('.tk-privacy').waitFor()
  assert.equal(await ask.locator('.tk-attached').count(), 0)
  await anon.uncheck()
  await seen(p, 'ob-switch-off')
  assert.equal(await link.inputValue(), '0')
  await clear(p)
  await ask.getByRole('combobox', { name: 'Тема' }).selectOption('complaint')
  await ask.getByRole('combobox', { name: 'На кого жалоба' }).waitFor()
  await seen(p, 'ob-in', 'ob-disclose')
  console.log(engine, '· перестановка после исправления, анонимность, ссылка и жалоба · OK')
}

async function conversation(p) {
  const me = await actor('member')
  const { number } = await me('talk/ask', { topic: 'other', text: 'Исходная реплика', confirm: true })
  const path = 'talk/' + number
  const get = () => me(path)
  const first = (await get()).messages[0].id
  await open(p, 'member', path)
  const field = p.locator('.tk-compose textarea')
  await field.fill('Оставь мой ответ')
  await button(p.locator('.tk-log'), 'Ответить').press('Enter')
  await seen(p, 'ob-in', 'tk-quote')
  assert.equal(await field.inputValue(), 'Оставь мой ответ')
  await button(p.locator('.tk-compose'), 'Отправить').press('Enter')
  await seen(p, 'ob-message')
  const jump = p.locator('.tk-source').last()
  await jump.press('Enter')
  await seen(p, 'ob-quoted')
  assert.equal(await p.evaluate(() => document.activeElement.dataset.mid), String(first))
  assert.equal((await get()).messages.length, 2)
  await open(p, 'member', 'home')
  let version = (await get()).version
  for (let i = 0; i < 31; i++) {
    await me(path, {
      action: 'send',
      version: version++,
      text: 'Реплика ' + i,
      ...(i === 30 ? { reply: first } : {}),
    })
  }
  await open(p, 'member', path)
  await jump.waitFor()
  assert.equal(await p.locator('[data-mid="' + first + '"]').count(), 0)
  await clear(p)
  await field.fill('Черновик при чтении ранних сообщений')
  await button(p.locator('.tk-msg').last(), 'Ответить').press('Enter')
  await p.locator('.tk-quote').waitFor()
  await jump.press('Enter')
  await seen(p, 'ob-quoted')
  assert.equal(await p.evaluate(() => document.activeElement.dataset.mid), String(first))
  assert.equal(await field.inputValue(), 'Черновик при чтении ранних сообщений')
  assert.equal(await p.locator('.tk-log .tk-msg').count(), 30)
  await button(p.locator('.tk-log'), 'К последним').press('Enter')
  await jump.waitFor()
  await p
    .locator('.tk-quote')
    .getByText(/Реплика 30/)
    .waitFor()
  assert.equal(await field.inputValue(), 'Черновик при чтении ранних сообщений')
  const internal = 'Только для сотрудников'
  await open(p, 'admin', path)
  await button(p, 'Внутренний комментарий').press('Enter')
  await field.fill(internal)
  await jump.press('Enter')
  await p.locator('[data-mid="' + first + '"]').waitFor()
  assert.equal(await field.inputValue(), internal)
  assert.equal(await button(p, 'Внутренний комментарий').getAttribute('aria-pressed'), 'true')
  await button(p, 'Сохранить комментарий').press('Enter')
  await p.locator('.tk-note .tk-copy').filter({ hasText: internal }).first().waitFor()
  assert(!(await get()).messages.some((m) => m.text === internal))
  console.log(engine, '· ответ, переходы по обычной и старой цитате, сохранение черновика · OK')
}

try {
  for (const mobile of [true, false]) {
    const p = await page(mobile, mobile ? 'dark' : 'light')
    await navigation(p, mobile, mobile ? 'dark' : 'light')
    if (mobile) await booking(p)
    else await conversation(p)
    await p.close()
  }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
