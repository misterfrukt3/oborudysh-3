// Run from Основа after source tools/env.sh against a newly seeded local instance.
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium, webkit } from 'playwright'

const mainSite = new URL(process.env.BASE_URL || 'http://127.0.0.1:8863/')
const isolated = JSON.parse(process.env.UI_SITES || '[]')
let site = mainSite
assert(site.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(site.hostname))
process.env.TMPDIR = resolve('tmp/ui-agent-run')
mkdirSync(process.env.TMPDIR, { recursive: true })
const failures = []
let build = ''
const button = (p, name) => p.getByRole('button', { name, exact: true })
const screen = (p, id) => p.locator('[data-screen="' + id + '"]').waitFor()
const field = (p, id) => p.locator('#field-' + id)
const pressed = async (p, name, yes) =>
  assert.equal(await button(p, name).getAttribute('aria-pressed'), String(yes), name)
const idle = (p) =>
  p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r()))))
async function focused(p, selector) {
  await p.waitForFunction((s) => document.activeElement?.matches(s), selector, { timeout: 6000 })
}
async function page(browser, id, width, theme = 'light') {
  const mobile = width < 600
  const p = await browser.newPage({
    viewport: { width, height: width === 320 ? 635 : width === 390 ? 844 : 840 },
    isMobile: mobile,
    hasTouch: mobile,
    colorScheme: theme,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  p.setDefaultTimeout(25000)
  p.on('pageerror', (e) => failures.push(id + ' ' + String(e)))
  await p.addInitScript(() => {
    window.whenStage = 0
    window.whenPointer = 0
    new MutationObserver((list) => {
      if (list.some((x) => x.attributeName === 'data-screen')) window.whenStage = performance.now()
    }).observe(document, { subtree: true, attributes: true, attributeFilter: ['data-screen'] })
    window.addEventListener(
      'pointerdown',
      () => {
        window.whenPointer = performance.now()
      },
      true,
    )
  })
  await p.goto(new URL('/?as=' + id, site).href)
  const bundle = await p.locator('script[src*="assets/index-"]').getAttribute('src')
  if (!build) {
    build = bundle
    console.log('Build', build)
  }
  assert.equal(bundle, build, 'Сборка изменилась во время теста')
  await p.locator('[data-screen]').waitFor()
  return p
}
async function run(label, fn) {
  try {
    await fn()
    console.log('✓', label)
  } catch (e) {
    failures.push(label)
    console.error('✗', label, e.stack.slice(0, 760))
  }
}
async function hold(p, name, dest) {
  await button(p, name).focus()
  await p.keyboard.down('Enter')
  try {
    await screen(p, dest)
    await focused(p, 'h1')
    for (let i = 0; i < 4; i++) await p.keyboard.down('Enter')
  } finally {
    await p.keyboard.up('Enter')
  }
  await screen(p, dest)
}
async function repeat(p, name, dest) {
  const b = button(p, name)
  await b.scrollIntoViewIfNeeded()
  const box = await b.boundingBox()
  const x = Math.floor(box.x + box.width / 2),
    y = Math.floor(box.y + box.height / 2)
  const press = () => (p.viewportSize().width < 600 ? p.touchscreen.tap(x, y) : p.mouse.click(x, y))
  await press()
  await screen(p, dest)
  await press()
  const delta = await p.evaluate(() => window.whenPointer - window.whenStage)
  assert(
    delta >= 0 && delta < 420,
    'Повтор должен произойти в первые 420 мс после показа экрана. Получено ' + Math.round(delta) + ' мс',
  )
  await idle(p)
  await screen(p, dest)
  await focused(p, 'h1')
  assert.equal(await p.locator('dialog[open]').count(), 0)
}
async function help(p) {
  const open = button(p, 'Помощь')
  await open.press('Enter')
  const dialog = p.getByRole('dialog', { name: 'Помощь' })
  await dialog.waitFor()
  await focused(p, 'dialog [aria-label="Закрыть"]')
  await p.keyboard.press('Tab')
  await focused(p, 'dialog button:not([aria-label="Закрыть"])')
  await p.keyboard.press('Shift+Tab')
  await focused(p, 'dialog [aria-label="Закрыть"]')
  await dialog.getByRole('searchbox').fill('чужие')
  await dialog.getByText('Что делать, если данные чужие?').click()
  await dialog.getByText(/Откроется пустая анкета/).waitFor()
  await p.keyboard.press('Escape')
  await dialog.waitFor({ state: 'hidden' })
  assert(await open.evaluate((el) => el === document.activeElement), 'Фокус после помощи')
}
async function matrix(browser, width, theme) {
  const p = await page(browser, 'auto', width, theme)
  try {
    assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
    await screen(p, 'intro')
    const actions = []
    p.on('request', (r) => {
      if (r.url().endsWith('/registration/actions')) actions.push(r.postDataJSON().action)
    })
    await repeat(p, 'Начать регистрацию', 'rules')
    assert.equal(await p.locator('.docs details').count(), 3)
    assert.equal(await p.locator('.docs details[open]').count(), 0)
    await help(p)
    await repeat(p, 'Принимаю правила', 'match')
    assert.deepEqual(actions, ['start', 'accept'])
    assert(
      await p.locator('main').evaluate((el) => el.scrollWidth <= el.clientWidth),
      'Горизонтальная прокрутка',
    )
    await p.keyboard.press('Escape')
    await screen(p, 'rules')
    await p.keyboard.press('Escape')
    await screen(p, 'intro')
    await hold(p, 'Начать регистрацию', 'rules')
    await hold(p, 'Принимаю правила', 'match')
    assert.deepEqual(actions, ['start', 'accept', 'back', 'back', 'start', 'accept'])
  } finally {
    if (await p.locator('dialog[open]').count()) await p.keyboard.press('Escape')
    for (const [from, to] of [
      ['match', 'rules'],
      ['rules', 'intro'],
    ])
      if (await p.locator('[data-screen="' + from + '"]').count()) {
        await p.keyboard.press('Escape')
        await screen(p, to)
      }
    await p.close()
  }
}
const act = (p, name) => button(p, name).press('Enter')
const fill = (p, id, value) => field(p, id).fill(value)
const value = (p, id) => field(p, id).inputValue()
async function start(p, stage) {
  await hold(p, 'Начать регистрацию', 'rules')
  await hold(p, 'Принимаю правила', stage)
}
async function clean(p) {
  await field(p, 'first').waitFor()
  for (const id of ['first', 'middle', 'last', 'note']) assert.equal(await value(p, id), '')
  assert.equal(await p.locator('form :checked,form [aria-pressed=true]').count(), 0)
  assert.equal(await field(p, 'unit').count(), 0)
}
async function nickname(browser) {
  const nick = await page(browser, 'nick', 320, 'dark')
  await start(nick, 'manual')
  await clean(nick)
  assert.doesNotMatch(await nick.locator('main').innerText(), /Чужакова|Алина/)
  await fill(nick, 'last', '12345')
  await fill(nick, 'note', 'Спасибо! '.repeat(130))
  await nick.setViewportSize({ width: 320, height: 342 })
  await field(nick, 'note').press('End')
  await nick.keyboard.press('Enter')
  await nick.keyboard.insertText('Вторая строка')
  await idle(nick)
  const note = await value(nick, 'note')
  assert(note.endsWith('\nВторая строка'))
  const rect = await field(nick, 'note').boundingBox()
  assert(rect.y >= 0 && rect.y + rect.height <= 342, JSON.stringify(rect))
  await act(nick, 'Отправить на проверку')
  await focused(nick, '#field-last')
  assert.equal(await field(nick, 'last').getAttribute('aria-describedby'), 'err-last')
  await nick.getByText('Проверь написание фамилии').waitFor()
  await nick.getByText('Укажи имя').waitFor()
  assert.equal(await value(nick, 'note'), note)
  await nick.setViewportSize({ width: 320, height: 635 })
  await fill(nick, 'last', 'Петрова')
  assert.equal(await nick.locator('#err-last').count(), 0)
  await fill(nick, 'first', 'Полина')
  await act(nick, 'Media BMSTU')
  await act(nick, 'Фото')
  await act(nick, 'Другая')
  await fill(nick, 'other', 'Мой клуб')
  await act(nick, 'Другая')
  await act(nick, 'Media BMSTU')
  await act(nick, 'СО')
  await nick.getByRole('radio', { name: 'СО/ССФ' }).check()
  const submit = nick.waitForRequest(
    (r) => r.url().endsWith('/registration/actions') && r.postDataJSON().action === 'submit',
  )
  await act(nick, 'Отправить на проверку')
  const data = (await submit).postDataJSON().data
  assert(!('unit' in data) && !('other' in data))
  await screen(nick, 'waiting')
  await nick.close()
}
async function missing(browser) {
  const p = await page(browser, 'missing', 390)
  await start(p, 'username')
  await act(p, 'Проверить ещё раз')
  await p.getByText(/Имя пользователя пока не появилось/).waitFor()
  await p.getByRole('radio', { name: 'Имя появилось' }).check()
  await act(p, 'Проверить ещё раз')
  await screen(p, 'manual')
  await clean(p)
  await p.close()
}
async function returnFor(senior, fields, reason) {
  await act(senior, 'Вернуть на исправление')
  const modal = senior.getByRole('dialog')
  for (const name of fields) await act(modal, name)
  await fill(modal, 'reason', reason)
  await act(modal, 'Отправить замечание')
  await modal.waitFor({ state: 'hidden' })
  await button(senior, 'К очереди').waitFor()
}
async function branches(p) {
  await act(p, 'В данных есть ошибка')
  await screen(p, 'wrong')
  assert.equal(await value(p, 'first'), 'Анна')
  await pressed(p, 'Видео', true)
  await fill(p, 'note', 'Проверьте мой отдел')
  await act(p, 'Другая')
  await fill(p, 'other', 'Дополнительная организация')
  await act(p, 'Другая')
  await act(p, 'Media BMSTU')
  assert.equal(await field(p, 'unit').count(), 0)
  await help(p)
  await act(p, 'Сменить тему')
  await p.getByText('Черновик сохранён').waitFor()
  await p.reload()
  await screen(p, 'wrong')
  assert.equal(await p.locator('html').getAttribute('data-theme'), 'dark')
  await act(p, 'Media BMSTU')
  await pressed(p, 'Видео', true)
  await act(p, 'Другая')
  assert.equal(await value(p, 'other'), 'Дополнительная организация')
  await act(p, 'Другая')
  await p.keyboard.press('Escape')
  await screen(p, 'match')
  await act(p, 'Нашли не меня')
  await screen(p, 'other')
  await clean(p)
  await fill(p, 'first', 'Мария')
  await fill(p, 'last', 'Белова')
  await p.getByText('Черновик сохранён').waitFor()
  await p.reload()
  await screen(p, 'other')
  assert.equal(await value(p, 'first'), 'Мария')
  await act(p, 'Назад')
  await screen(p, 'match')
  await act(p, 'В данных есть ошибка')
  await screen(p, 'wrong')
  assert.equal(await value(p, 'note'), 'Проверьте мой отдел')
  assert.equal(await value(p, 'first'), 'Анна')
  await pressed(p, 'Видео', true)
}
const unit = 'Отделы Media BMSTU'
async function anna(phone, desktop) {
  const p = await page(phone, 'anna', 390)
  await start(p, 'match')
  const oldLink = p.url()
  await branches(p)
  const submit = p.waitForRequest(
    (r) => r.url().endsWith('/registration/actions') && r.postDataJSON().action === 'submit',
  )
  await act(p, 'Отправить на проверку')
  assert(!('other' in (await submit).postDataJSON().data))
  await screen(p, 'waiting')
  const number = await p.locator('.number').innerText()
  await p.getByText('Старший ответит до', { exact: false }).waitFor()
  await act(p, 'Исправить анкету')
  await screen(p, 'correct')
  await fill(p, 'first', 'Изменённый черновик')
  await p.keyboard.press('Escape')
  await screen(p, 'waiting')
  await act(p, 'Исправить анкету')
  assert.equal(await value(p, 'first'), 'Изменённый черновик')
  await fill(p, 'first', 'Анна')
  await p.goBack()
  await screen(p, 'waiting')
  await p.goBack()
  await screen(p, 'waiting')
  await p.goto(oldLink + '#match')
  await screen(p, 'waiting')
  await p.reload()
  await screen(p, 'waiting')
  assert.equal(await button(p, 'Подтвердить и войти').count(), 0)
  const s = await page(desktop, 'senior#queue', 1366, 'dark')
  await s.locator('.list-item').filter({ hasText: 'Смирнова' }).click()
  await s.getByText('Анкета ' + number, { exact: true }).waitFor()
  await returnFor(s, [unit], 'Проверь фотоотдел')
  await p.getByRole('heading', { name: 'На исправлении' }).waitFor()
  await act(p, 'Исправить анкету')
  await focused(p, '#field-unit button')
  await act(p, 'Отправить повторно')
  await p.locator('#err-unit').waitFor()
  // Move to a second control in the same frame as the validation failure.
  // An older scheduled focus must not redirect the next Enter back to Видео.
  await p.evaluate(() => {
    const form = document.querySelector('#member-form')
    form.requestSubmit()
    const other = [...form.querySelectorAll('#field-unit button')].find(
      (x) => x.textContent.trim() === 'Фото',
    )
    other.focus()
  })
  await idle(p)
  assert.equal(await p.evaluate(() => document.activeElement?.textContent?.trim()), 'Фото')
  await act(p, 'Видео')
  await act(p, 'Фото')
  await pressed(p, 'Фото', true)
  await pressed(p, 'Видео', false)
  await act(p, 'Отправить повторно')
  await screen(p, 'waiting')
  assert.equal(await p.locator('.number').innerText(), number)
  const diff = s.locator('.subcard').filter({ hasText: 'Что изменилось в анкете' })
  await diff.locator('.diff').getByText('Фотоотдел', { exact: false }).waitFor()
  assert.deepEqual(await diff.locator('.diff strong').allTextContents(), [unit])
  await returnFor(s, ['Имя', unit], 'Уточни имя и отдел')
  await p.getByRole('heading', { name: 'На исправлении' }).waitFor()
  await act(p, 'Исправить анкету')
  await focused(p, '#field-first')
  assert.equal(await p.getByText('Необходимо исправить', { exact: true }).count(), 2)
  await fill(p, 'first', ' Анна  ')
  await act(p, 'Отправить повторно')
  await p.locator('#err-first').waitFor()
  await p.locator('#err-unit').waitFor()
  await fill(p, 'explanation', 'Анна, в фотоотделе с сентября.')
  await act(p, 'Отправить повторно')
  await screen(p, 'waiting')
  await diff.getByText('Анна, в фотоотделе с сентября.').waitFor()
  await act(s, 'Подтвердить профиль')
  assert.equal(await s.locator('dialog input:checked').count(), 0)
  await act(s, 'Подтвердить уровень')
  await focused(s, '#field-level input')
  await s.locator('#err-reason').waitFor()
  await s.getByRole('radio', { name: 'Активист' }).check()
  await fill(s, 'reason', 'Подтверждено руководителем отдела')
  await act(s, 'Подтвердить уровень')
  await screen(p, 'home')
  await act(p, 'Мой профиль')
  await screen(p, 'profile')
  const text = await p.locator('main').innerText()
  for (const word of ['Анна', 'Фотоотдел', 'Активист']) assert(text.includes(word), word)
  await p.goto(oldLink + '#match')
  await screen(p, 'home')
  await p.close()
  await s.close()
}
async function profile(phone, desktop) {
  const p = await page(phone, 'member#profile', 320, 'dark')
  await screen(p, 'profile')
  const original = await p.locator('.facts').innerText()
  const access = await p.locator('.access').innerText()
  await act(p, 'Изменить данные')
  await screen(p, 'edit')
  assert.equal(await p.locator('form input[name=username],form input[name=level]').count(), 0)
  await fill(p, 'first', '')
  await act(p, 'Отправить изменения')
  await focused(p, '#field-first')
  assert.equal(await p.locator('#err-first').innerText(), 'Укажи имя')
  await fill(p, 'first', 'Софья')
  await p.getByText('Предлагается', { exact: true }).waitFor()
  assert.equal(await p.locator('#err-first').count(), 0)
  const attempts = []
  let release
  const pause = new Promise((done) => {
    release = done
  })
  await p.route('**/api/v3/me/changes', async (route) => {
    const req = route.request()
    attempts.push({ key: req.headers()['idempotency-key'], body: req.postDataJSON() })
    if (attempts.length === 1) return route.abort()
    await pause
    await route.fetch({ maxRedirects: 0 })
    await route.abort()
  })
  await p.route('**/api/v3/operations/*', (r) => r.abort(), { times: 1 })
  await act(p, 'Отправить изменения')
  await p.locator('#field-form').waitFor()
  assert.equal(await value(p, 'first'), 'Софья')
  await act(p, 'Отправить изменения')
  const sending = button(p, 'Отправляем…')
  await sending.waitFor()
  try {
    assert(await sending.isDisabled())
    assert.equal(await sending.locator('[aria-live]').getAttribute('aria-live'), 'polite')
    await field(p, 'first').focus()
    await p.keyboard.down('Enter')
    await p.keyboard.down('Enter')
    await p.keyboard.up('Enter')
    const box = await sending.boundingBox()
    await p.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2)
  } finally {
    release()
  }
  await screen(p, 'status')
  const no = await p.locator('.number').innerText()
  assert.equal(attempts.length, 2)
  assert(attempts[0].key)
  assert.deepEqual(attempts[0], attempts[1])
  const s = await page(desktop, 'senior#queue', 1366)
  const req = s.locator('.list-item').filter({ hasText: 'Ясная' })
  await req.waitFor()
  assert.equal(await req.count(), 1)
  await req.click()
  await s.getByText('Изменение профиля ' + no, { exact: true }).waitFor()
  await returnFor(s, ['Имя'], 'Уточни написание имени')
  await p.getByText('На исправлении', { exact: true }).waitFor()
  await act(p, 'Исправить запрос')
  await focused(p, '#field-first')
  await fill(p, 'first', 'Соня')
  await act(p, 'Отправить повторно')
  await screen(p, 'status')
  await s.getByText('Что изменилось в анкете').waitFor()
  await act(s, 'Отклонить запрос')
  await fill(s, 'reason', 'Не подтвердили смену имени')
  await act(s, 'Подтвердить отказ')
  await p.getByText('Изменения отклонены').waitFor()
  await p.getByText('Не подтвердили смену имени', { exact: true }).first().waitFor()
  assert.equal(await p.locator('.number').innerText(), no)
  await p.keyboard.press('Escape')
  await screen(p, 'profile')
  assert.equal(await p.locator('.facts').innerText(), original)
  assert.equal(await p.locator('.access').innerText(), access)
  await p.close()
  await s.close()
}
async function main() {
  const desktop = await chromium.launch()
  const phone = await webkit.launch()
  try {
    for (const browser of [desktop, phone]) {
      for (const width of [320, 390, 1366])
        for (const theme of ['light', 'dark']) {
          site = new URL(isolated.shift() || mainSite)
          assert(site.protocol === 'http:' && site.hostname === mainSite.hostname)
          await run([browser.browserType().name(), width, theme].join(' '), () =>
            matrix(browser, width, theme),
          )
        }
    }
    site = mainSite
    await run('Т17 · анкета при совпадении ника, клавиатура и скрытые поля', () => nickname(phone))
    await run('Т17 · оба исхода проверки имени пользователя', () => missing(desktop))
    await run('Т15–Т17 · разные черновики, возврат, замечания и решение старшего', () =>
      anna(phone, desktop),
    )
    await run('Т18–Т19 · потеря ответа, повтор и отказ в изменении профиля', () => profile(phone, desktop))
    await run('Т19 · намеренное нажатие после защитного интервала', async () => {
      const p = await page(desktop, 'auto', 390)
      await hold(p, 'Начать регистрацию', 'rules')
      await repeat(p, 'Принимаю правила', 'match')
      await p.waitForTimeout(465)
      await button(p, 'Подтвердить и войти').tap()
      await screen(p, 'home')
    })
  } finally {
    await desktop.close()
    await phone.close()
  }
}
await main()
assert.deepEqual(failures, [])
