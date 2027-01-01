import assert from 'node:assert/strict'
import { repeatCommand } from './repeat-command.mjs'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium, webkit } from 'playwright'
const run = process.env.CASE || ''
const output = 'tmp/rental-ui'
mkdirSync(output, { recursive: true })
const report = {
  build: readFileSync('dist-pilot/index.html', 'utf8').match(/assets\/index-[^"]+\.js/)?.[0],
  cases: [],
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const locate = (p, n) => p.getByRole('button', { name: n, exact: true }).filter({ visible: true }).first()
const seen = (p, t) => p.getByText(t, { exact: true }).filter({ visible: true }).first().waitFor()
const title = (p, t) => p.getByRole('heading', { name: t, exact: true }).first().waitFor()
const pointer = new WeakMap()
async function hit(p, target) {
  const link = typeof target === 'string' ? locate(p, target) : target
  await link.waitFor()
  await link.scrollIntoViewIfNeeded()
  const box = await link.boundingBox(),
    old = pointer.get(p)
  if (old && box && Math.hypot(box.x + box.width / 2 - old.x, box.y + box.height / 2 - old.y) < 35)
    await sleep(470)
  if (p.viewportSize().width <= 430) await link.tap()
  else await link.click()
  if (box) pointer.set(p, { x: box.x + box.width / 2, y: box.y + box.height / 2 })
}
function selection(p, role, label) {
  return p.getByRole(role, { name: label, exact: true }).first()
}
async function confirmCancellation(p) {
  // The dialog can put its confirmation at the same spot as the opening
  // button. Confirm deliberately, then repeat the physical tap while pending.
  const booking = new URL(p.url()).hash.match(/^#booking\/(\d+)$/)
  assert(booking)
  await repeatCommand(p, p.locator('dialog .danger'), 'rental/booking/' + booking[1], async () => {
    await p.locator('dialog').waitFor({ state: 'hidden' })
    await seen(p, 'Отменена')
  })
}
async function repeatApproval(p) {
  const original = p.url()
  const endpoint = 'rental/booking/1'
  const path = new URL('/api/v3/' + endpoint, original).href
  const closed = Promise.withResolvers()
  const slowRead = async (route) => {
    if (route.request().method() === 'GET') {
      await closed.promise
      await sleep(700)
    }
    await route.fallback()
  }
  await p.route(path, slowRead)
  try {
    await repeatCommand(
      p,
      p.locator('dialog .primary'),
      endpoint,
      async () => {
        await p.locator('dialog').waitFor({ state: 'hidden' })
        // Time the visible result independently of the application's data-step marker.
        await p.evaluate(() => {
          const timing = (window.approvalTiming = { closed: performance.now() })
          const observer = new MutationObserver(() => {
            const tags = document.querySelectorAll('.rent-page .tag')
            if (![...tags].some((tag) => tag.textContent === 'Согласована')) return
            observer.disconnect()
            timing.approved = performance.now()
            window.addEventListener('pointerdown', () => (timing.pressed = performance.now()), {
              capture: true,
              once: true,
            })
          })
          observer.observe(document.body, { subtree: true, childList: true, characterData: true })
        })
        closed.resolve()
        // Avoid locator polling backoff eating the 420 ms repeat window on slow hosts.
        await p.waitForFunction(() => window.approvalTiming.approved !== undefined)
        await seen(p, 'Согласована')
        assert.equal(p.url(), original)
      },
      { after: true },
    )
    const { closed: start, approved, pressed } = await p.evaluate(() => window.approvalTiming)
    assert(approved - start > 650, 'Карточка должна обновиться после истечения защиты окна')
    const elapsed = pressed - approved
    assert(elapsed >= 0 && elapsed < 420, 'Повтор после согласования через ' + Math.round(elapsed) + ' мс')
    assert.equal(p.url(), original)
  } finally {
    closed.resolve()
    await p.unroute(path, slowRead)
  }
}
async function checkStudioDrag(p) {
  const start = selection(p, 'slider', 'Начало брони')
  const preview = (time) => p.locator(`.studio-handle.start[aria-valuetext="${time}"]`).waitFor()
  await preview('09:00')
  await start.scrollIntoViewIfNeeded()
  const box = await start.boundingBox()
  const x = Math.floor(box.x + box.width / 2)
  const y = Math.floor(box.y + box.height / 2)
  // The fixture opens 09:00–21:30 on Tuesday.
  const hour = (await p.locator('.studio-track').evaluate((el) => el.clientHeight)) / 12.5
  await p.mouse.move(x, y)
  await p.mouse.down()
  await p.mouse.move(x, y + Math.round(hour))
  await preview('10:00')
  await p.mouse.move(x, y + 1)
  await preview('09:00')
  await p.mouse.move(x, y)
  await p.mouse.up()
  assert.equal(await p.getByLabel('Время · Начало').inputValue(), '09:00')

  // Simulate a final movement that the browser did not deliver before release.
  await p.mouse.down()
  await p.mouse.move(x, y + Math.round(hour))
  await preview('10:00')
  await p.evaluate(() =>
    window.addEventListener('pointermove', (e) => e.stopPropagation(), { capture: true, once: true }),
  )
  await p.mouse.move(x, y + Math.round(hour * 2))
  await p.mouse.up()
  await preview('11:00')
  await p.waitForFunction(() => document.querySelector('#field-start input')?.value === '11:00')
  assert.equal(await p.getByLabel('Время · Начало').inputValue(), '11:00')
  await start.press('Home')
  await preview('09:00')
  await p.waitForFunction(() => document.querySelector('#field-start input')?.value === '09:00')
}

async function checkStudioAmendment(p, phone) {
  let writes = 0
  const count = (request) => {
    if (request.method() !== 'GET' && /\/rental\/bookings?(\/\d+)?$/.test(new URL(request.url()).pathname))
      writes++
  }
  p.on('request', count)
  await hit(p, 'Изменить заявку')
  await title(p, 'Бронь студии 626')
  const amendment = new URL(p.url()).hash.slice(1)
  assert.match(amendment, /^amend\/\d+$/)
  await p.locator('#field-note').fill('Нужны два стула')
  await hit(p, 'Другое')
  await p.locator('#field-assistance').fill('Подготовить стойку')
  const returns = [
    () => p.goBack(),
    () => p.keyboard.press('Escape'),
    () => hit(p, 'Назад'),
    () => hit(p, 'Далее'),
  ]
  if (phone) returns.push(() => p.evaluate(() => window.telegramBack()))
  const end = p.getByLabel('Время · Конец')
  for (const [i, goBack] of returns.entries()) {
    await hit(p, 'Изменить время')
    await p.locator('[data-screen="' + amendment + '/time"] .studio-track').waitFor()
    assert.equal(await end.inputValue(), i ? '14:00' : '15:00')
    if (!i) {
      if (!phone) await checkStudioDrag(p)
      await end.fill('14:00')
    }
    await p.getByRole('button', { name: 'Далее', exact: true, disabled: false }).waitFor()
    await goBack()
    await title(p, 'Бронь студии 626')
    await seen(p, 'Москва · 5 ч')
    assert.equal(await p.locator('#field-note').inputValue(), 'Нужны два стула')
    assert.equal(await p.locator('#field-assistance').inputValue(), 'Подготовить стойку')
    assert.equal(await locate(p, 'Белый фон').getAttribute('aria-pressed'), 'true')
    assert.equal(await locate(p, 'Другое').getAttribute('aria-pressed'), 'true')
  }
  await hit(p, 'Назад')
  await title(p, 'Студия 626 №1')
  await seen(p, 'Москва · 6 ч')
  p.off('request', count)
  assert.equal(writes, 0, 'Переходы между шагами не меняют исходную бронь')
}

async function scenario(browser, engine, width, theme) {
  const phone = width < 600,
    height = width === 320 ? 640 : phone ? 844 : 840
  const child = spawn(resolve('.venv/bin/python'), ['-m', 'tools.test_server'], {
    env: { ...process.env, TEST_PILOT_CLOCK: 'fixed' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const rl = createInterface({ input: child.stdout })
  const url = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(child, 'exit').then(() => {
      throw Error('server startup failure')
    }),
  ])
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
  const tag = [engine, width, theme].join('-')
  const rec = { engine, width, theme, checks: [], status: 'running' }
  report.cases.push(rec)
  const errors = [],
    pages = []
  const check = async (p, where, shot = false) => {
    await p.evaluate(() => document.fonts.ready)
    const errors = await p.evaluate(() => {
      const bad = []
      for (const el of document.querySelectorAll(
        'body,main,.stack,.panel,dialog[open],.calendar-grid,.model-grid,.model-tile,.gear-line,.rent-counter,.app-shell,.time-scroll,.summary-card,fieldset,.field,button',
      )) {
        const box = el.getBoundingClientRect()
        if (!box.width || !box.height || el.closest('details:not([open])')) continue
        if (el.scrollWidth > el.clientWidth + 3 && !el.classList.contains('studio-slot'))
          bad.push([el.tagName, el.className, el.scrollWidth, el.clientWidth])
        const strip = el.closest('.category-rail')
        if (strip && el.matches('button')) {
          const viewport = strip.getBoundingClientRect()
          if (
            viewport.left < -2 ||
            viewport.right > innerWidth + 2 ||
            box.width > viewport.width ||
            !['auto', 'scroll'].includes(getComputedStyle(strip).overflowX)
          )
            bad.push([el.className, 'unreachable category', box.width, viewport.width])
        } else if (box.left < -2 || box.right > innerWidth + 2)
          bad.push([el.className, 'offscreen', box.left, box.right])
      }
      return bad
    })
    assert.deepEqual(errors, [], where + ' · ' + JSON.stringify(errors.slice(0, 6)))
    rec.checks.push(where)
    if (shot && (run || theme === (width === 390 ? 'light' : 'dark')))
      await p.screenshot({ path: output + '/' + tag + '-' + where + '.png' })
  }
  async function page(actor) {
    const p = await browser.newPage({
      viewport: { width, height },
      colorScheme: theme,
      timezoneId: 'Asia/Yekaterinburg',
      isMobile: phone,
      hasTouch: phone,
      reducedMotion: 'reduce',
    })
    pages.push(p)
    p.setDefaultTimeout(25000)
    p.on('pageerror', (e) => errors.push(e.message))
    p.on('response', (r) => {
      if (r.status() >= 500) errors.push('HTTP ' + r.status() + ' ' + new URL(r.url()).pathname)
    })
    if (phone && actor === 'member')
      await p.addInitScript(() => {
        window.Telegram = {
          WebApp: {
            initData: '',
            BackButton: {
              show() {},
              hide() {},
              onClick(fn) {
                window.telegramBack = fn
              },
              offClick(fn) {
                if (window.telegramBack === fn) window.telegramBack = null
              },
            },
          },
        }
      })
    await p.route('**/*', (r) => {
      const target = new URL(r.request().url())
      if (target.origin === url || target.protocol === 'data:') return r.continue()
      errors.push('external request')
      return r.abort()
    })
    await p.goto(url + '/?as=' + actor)
    await p.locator('[data-screen]').waitFor()
    assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
    return p
  }
  try {
    const p = await page('member')
    await title(p, 'Главная')
    await seen(p, 'Здесь появятся твои заявки на технику и студии.')
    await check(p, '01-home', true)
    await hit(p, p.locator('.launch-gear'))
    await title(p, 'Техника')
    await p.locator('.model-tile').first().waitFor()
    await check(p, '02-catalog', true)
    const strip = p.locator('.category-rail')
    const last = strip.getByRole('button').last()
    const category = (await last.innerText()).trim()
    await hit(p, last)
    await title(p, category)
    await p.locator('.model-open').first().waitFor()
    const offset = await strip.evaluate((el) => el.scrollLeft)
    if (phone) assert(offset > 0)
    await hit(p, p.locator('.model-open').first())
    await title(p, 'Карточка модели')
    // While the catalog reloads, a lone "Все" would let a second tap clear the
    // selected filter before the other categories have even been restored.
    const plan = url + '/api/v3/planning'
    const ready = Promise.withResolvers()
    const waitForCatalog = async (route) => {
      if (route.request().postDataJSON().view === 'catalog') await ready.promise
      await route.fallback()
    }
    await p.route(plan, waitForCatalog)
    try {
      const [request] = await Promise.all([
        p.waitForRequest((r) => r.url() === plan && r.postDataJSON().view === 'catalog'),
        hit(p, 'Назад'),
      ])
      assert.equal(request.postDataJSON().category, category)
      await title(p, 'Техника')
      await p.locator('.category-rail[aria-busy=true]').waitFor()
      assert.equal(await strip.getByRole('button').count(), 0)
    } finally {
      ready.resolve()
      await p.unroute(plan, waitForCatalog)
    }
    await last.waitFor()
    assert.equal((await last.innerText()).trim(), category)
    assert.equal(await last.getAttribute('aria-pressed'), 'true')
    if (phone) await p.waitForFunction(() => document.querySelector('.category-rail')?.scrollLeft > 0)
    await hit(p, strip.getByRole('button').first())
    const search = p.getByRole('searchbox').first()
    await search.fill('  Сони  ')
    await p.getByRole('button', { name: 'Открыть · Sony α7 IV', exact: true }).waitFor()
    assert((await p.locator('.model-open').count()) > 0)
    await search.fill('A7M4')
    await p.waitForFunction(() => document.querySelectorAll('.model-open').length === 1)
    const item = p.locator('.model-tile').first()
    await hit(p, item.locator('.model-open'))
    await title(p, 'Карточка модели')
    await check(p, '03-model', true)
    await hit(p, p.getByRole('button', { name: /Добавить в корзину ·/ }).first())
    await hit(p, p.getByRole('button', { name: /Увеличить ·/ }).first())
    await hit(p, 'Корзина · 2')
    await title(p, 'Корзина')
    await check(p, '04-cart', true)
    await hit(p, 'Сохранить как набор')
    await p.getByLabel('Название набора').fill('Лекция')
    await hit(p, 'Сохранить')
    await p.locator('dialog').waitFor({ state: 'hidden' })
    await p.reload()
    await title(p, 'Корзина')
    await seen(p, '1 поз. · 2 шт.')
    await title(p, 'Срок выдачи')
    assert.equal(await locate(p, 'Перейти к оформлению').isDisabled(), true)
    assert.equal(await locate(p, 'Указать срок').count(), 0)
    await hit(p, p.locator('[data-day="2027-09-04"]'))
    await hit(p, p.locator('[data-day="2027-09-06"]'))
    await seen(p, 'На этот срок всё доступно')
    assert.equal(await p.locator('.calendar-grid .inside').count(), 3)
    const sunday = p.locator('[data-day="2027-09-05"]')
    assert(await sunday.isDisabled())
    assert.equal(await sunday.evaluate((el) => getComputedStyle(el).opacity), '1')
    await p.getByRole('heading', { name: 'Срок выдачи', exact: true }).evaluate((x) => {
      x.scrollIntoView({ block: 'start' })
      document.querySelector('.work').scrollTop -= 14
    })
    await check(p, '05-days', true)
    assert.equal(await locate(p, 'Применить срок').count(), 0)
    await title(p, 'Корзина')
    await hit(p, 'Перейти к оформлению')
    await title(p, 'Детали и отправка')
    await p.locator('#field-title').fill('Прямой эфир · МГТУ')
    await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await hit(p, 'Трансляция')
    const comment = p.locator('#field-note')
    await comment.fill('Уже введено')
    const cancelled = await comment.evaluate((el) => {
      el.focus()
      el.setSelectionRange(el.value.length, el.value.length)
      const e = new Event('paste', { cancelable: true, bubbles: true })
      Object.defineProperty(e, 'clipboardData', { value: { getData: () => '🎥'.repeat(40000) } })
      return !el.dispatchEvent(e)
    })
    assert(cancelled)
    assert.equal(await comment.inputValue(), 'Уже введено')
    const fullNote = '🎥'.repeat(200)
    await comment.fill(fullNote)
    assert.equal(await comment.inputValue(), fullNote)
    await seen(p, '400 / 400')
    await comment.fill('Снимаем лекцию с двух точек. Штативы привезём свои.')
    await comment.blur()
    await p.locator('.toast').waitFor({ state: 'hidden' })
    await p.getByRole('button', { name: 'Отправить заявку', exact: true }).scrollIntoViewIfNeeded()
    await seen(p, 'Москва · 56 ч')
    await check(p, '06-confirm', true)
    await repeatCommand(p, locate(p, 'Отправить заявку'), 'rental/bookings', () => title(p, 'Техника №1'), {
      after: true,
    })
    await seen(p, 'Ожидает согласования')
    await seen(p, 'Москва · 56 ч')
    await check(p, '07-booking', true)
    assert(!(await p.getByText(/Хронология/).count()))
    const s = await page('senior#booking/1')
    await title(s, 'Техника №1')
    await seen(s, 'Москва · 56 ч')
    await check(s, '08-staff', true)
    await hit(s, 'Согласовать и взять')
    await repeatApproval(s)
    await seen(p, 'Согласована')
    await check(p, '09-approved', true)
    await hit(p, 'Изменить заявку')
    await title(p, 'Корзина')
    await hit(p, p.getByRole('button', { name: /Уменьшить ·/ }).first())
    await hit(p, 'Перейти к оформлению')
    await seen(p, 'Решение по заявке сохранится.')
    await hit(p, 'Сохранить изменения')
    await title(p, 'Техника №1')
    await seen(p, 'Согласована')
    await hit(p, 'Отменить заявку')
    await confirmCancellation(p)
    await hit(p, 'Мои брони')
    await hit(p, 'История')
    await seen(p, 'Прямой эфир · МГТУ')
    await check(p, '10-history', true)
    await hit(p, 'Главная')
    await hit(p, p.locator('.launch-626'))
    await title(p, 'Студия 626')
    await hit(p, p.locator('[data-day="2027-09-07"]'))
    const freeSlot = p.getByRole('button', { name: /Студия 626 · свободно 09:00/ }).first()
    await freeSlot.waitFor()
    await check(p, '11-studio', true)
    let studioWrites = 0
    p.on('request', (r) => {
      if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/v3/rental/bookings') studioWrites++
    })
    if (!phone) {
      // With reduced motion the Next button must stop moving before it becomes actionable.
      await locate(p, 'Далее').evaluate((btn) => {
        const top = () => btn.getBoundingClientRect().top
        let enabledAt
        const watcher = new MutationObserver(() => {
          if (!btn.disabled) enabledAt = top()
        })
        watcher.observe(btn, { attributes: true, attributeFilter: ['disabled'] })
        btn.addEventListener(
          'pointerdown',
          () => {
            window.nextShift = Math.abs(top() - enabledAt)
            watcher.disconnect()
          },
          { once: true },
        )
      })
    }
    await hit(p, freeSlot)
    await p.getByLabel('Время · Конец').fill('19:00')
    // Chromium retries a click on a disabled button by scrolling it to
    // different alignments. Wait for the new interval's availability first.
    await p.getByRole('button', { name: 'Далее', exact: true, disabled: false }).waitFor()
    await hit(p, 'Далее')
    await title(p, 'Бронь студии 626')
    if (!phone) {
      const shift = await p.evaluate(() => window.nextShift)
      assert(shift <= 2, 'Активная кнопка сдвинулась на ' + shift + ' px')
    }
    await p.locator('#field-title').fill('Разговор с гостем')
    await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await hit(p, 'Белый фон')
    const changeTime = p.getByRole('button', { name: 'Изменить время', exact: true })
    assert.equal(await changeTime.count(), 1, 'Под отправкой нужна одна кнопка изменения времени')
    assert.equal(
      await changeTime.evaluate((el) => el.previousElementSibling?.textContent?.trim()),
      'Отправить заявку',
    )
    await hit(p, changeTime)
    await title(p, 'Студия 626')
    await p.getByLabel('Время · Конец').fill('15:00')
    // Chromium retries a click on a disabled button by scrolling it to
    // different alignments. Wait for the new interval's availability first.
    await p.getByRole('button', { name: 'Далее', exact: true, disabled: false }).waitFor()
    await hit(p, 'Далее')
    await title(p, 'Бронь студии 626')
    assert.equal(await p.locator('#field-title').inputValue(), 'Разговор с гостем')
    assert.equal(await locate(p, 'Белый фон').getAttribute('aria-pressed'), 'true')
    assert.equal(await p.locator('#field-org').inputValue(), 'Media BMSTU')
    assert.equal(await changeTime.count(), 1)
    await seen(p, 'Москва · 6 ч')
    await check(p, '12-details', true)
    assert.equal(studioWrites, 0, 'Выбор и изменение интервала не резервируют студию')
    await repeatCommand(
      p,
      locate(p, 'Отправить заявку'),
      'rental/bookings',
      () => title(p, 'Студия 626 №1'),
      { after: true },
    )
    await p
      .getByText(/09:00 – 15:00/)
      .first()
      .waitFor()
    await seen(p, 'Москва · 6 ч')
    assert.equal(studioWrites, 1, 'Ровно одна отправка итогового интервала')
    await check(p, '13-studio-card', true)
    await hit(p, 'Подобрать оборудование')
    if (tag === 'webkit-1366-dark' || tag === 'chromium-320-light') {
      // Changing the destination while a copy dialog is open invalidates the first choice.
      await locate(p, 'Продолжить').waitFor()
      const other = await page('member#model/1')
      const writeOther = async (name) => {
        const [response] = await Promise.all([
          other.waitForResponse(
            (r) => r.url().endsWith('/api/v3/rental/draft') && r.request().method() === 'PUT',
          ),
          locate(other, name).press('Enter'),
        ])
        assert.equal(response.status(), 200)
        return response.request().postDataJSON().data
      }
      assert.deepEqual((await writeOther('Добавить в корзину · Sony α7 IV')).items, { 1: 1 })
      await p.bringToFront()
      await seen(p, 'Заявка или корзина изменилась. Проверь данные и открой выбор заново.')
      assert.equal(await locate(p, 'Продолжить').count(), 0)
      assert.equal(await locate(p, 'Заменить черновик').count(), 0)
      await hit(p, 'Не менять')
      await other.bringToFront()
      await hit(other, 'Корзина · 1')
      assert.equal(await writeOther('Уменьшить · Sony α7 IV'), null)
      await p.bringToFront()
      await hit(p, 'Подобрать оборудование')
    }
    const linkedDraft = p.waitForResponse(
      (r) => r.url().endsWith('/api/v3/rental/draft') && r.request().method() === 'PUT',
    )
    await hit(p, 'Продолжить')
    const copy = await linkedDraft
    assert.equal(copy.status(), 200)
    const linked = copy.request().postDataJSON().data
    assert(linked.linked)
    assert.deepEqual(linked.items, {})
    assert.equal(linked.title, 'Разговор с гостем')
    await title(p, 'Техника')
    await p.locator('.model-tile').first().waitFor()
    await p
      .getByText(/09:00 – 15:00/)
      .first()
      .waitFor()
    await hit(p, p.locator('.kit-shortcut'))
    await title(p, 'Готовые наборы')
    await check(p, '14-kits', true)
    await hit(p, 'Мои наборы')
    await seen(p, 'Лекция')
    await hit(p, p.locator('.kit-card').first())
    await hit(p, 'Добавить в корзину')
    await title(p, 'Корзина')
    await hit(p, 'Перейти к оформлению')
    assert.equal(await p.locator('#field-title').inputValue(), 'Разговор с гостем')
    // On small phones the two screens place both actions under the same fingertip.
    await repeatCommand(p, locate(p, 'Отправить заявку'), 'rental/bookings', () => title(p, 'Техника №2'), {
      after: true,
    })
    await seen(p, 'Та же съёмка')
    await check(p, '15-linked')
    await hit(p, 'Отменить заявку')
    await confirmCancellation(p)
    await seen(p, 'Студия 626 №1 остаётся в силе')
    await hit(p, 'Открыть для отмены №1')
    await title(p, 'Студия 626 №1')
    await seen(p, 'Ожидает согласования')
    assert.equal(await p.getByRole('button', { name: /Открыть для отмены/ }).count(), 0)
    await hit(p, 'Отменить заявку')
    await hit(p, 'Оставить')
    await p.locator('dialog').waitFor({ state: 'hidden' })
    await seen(p, 'Ожидает согласования')
    await check(p, '16-separate')
    await checkStudioAmendment(p, phone)
    await check(p, '16-studio-back')
    const stranger = await page('manual#booking/2')
    await seen(stranger, 'Эта страница недоступна.')
    assert(!(await stranger.locator('body').innerText()).includes('Разговор с гостем'))
    await check(stranger, '17-private')
    assert.deepEqual(errors, [])
    rec.status = 'passed'
    console.log('✓', tag, rec.checks.length)
  } catch (e) {
    rec.status = 'failed'
    const p = pages[0]
    console.log('FAIL', tag, 'after', rec.checks.at(-1), e.message.slice(0, 450), errors.slice(0, 3))
    if (p) {
      console.log((await p.locator('body').innerText()).slice(-400))
      await p.screenshot({ path: output + '/error-' + tag + '.png', timeout: 5000 }).catch(() => {})
    }
    process.exitCode = 1
  } finally {
    await Promise.all(pages.map((p) => p.close()))
    child.kill('SIGTERM')
    await once(child, 'exit')
    writeFileSync(output + '/results' + run + '.json', JSON.stringify(report, null, 2))
  }
}
for (const [engine, b] of Object.entries({ chromium, webkit })) {
  const browser = await b.launch()
  try {
    for (const width of [320, 390, 1366])
      for (const theme of ['light', 'dark']) {
        if (run && ![engine, width, theme].join('-').includes(run)) continue
        await scenario(browser, engine, width, theme)
        if (run && process.exitCode) break
      }
  } finally {
    await browser.close()
  }
}
