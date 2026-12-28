/** Disposable demo, 25.01.2027 at 09:00 MSK. Sunday falls on the last day of the month. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()

const display = (day) => day.split('-').reverse().join('.')
const digits = (day) => display(day).replaceAll('.', '')
const shift = (day, offset) =>
  new Date(Date.parse(day + 'T00:00:00Z') + offset * 86400000).toISOString().slice(0, 10)

async function typeDate(field, day) {
  await field.fill('')
  await field.pressSequentially(digits(day))
  assert.equal(await field.inputValue(), display(day))
  await field.press('Enter')
}

// Drive the paste handlers without depending on the host clipboard or its permissions.
async function paste(field, text) {
  const prevented = await field.evaluate((input, value) => {
    input.focus()
    input.select()
    const event = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'clipboardData', { value: { getData: () => value } })
    return !input.dispatchEvent(event)
  }, text)
  assert(prevented)
}

async function check(width) {
  const mobile = width === 320
  const p = await browser.newPage({
    viewport: { width, height: mobile ? 680 : 850 },
    timezoneId: mobile ? 'Pacific/Honolulu' : 'Asia/Tokyo',
    isMobile: mobile,
    hasTouch: mobile,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(25000)
  const errors = []
  p.on('pageerror', (e) => errors.push(String(e)))
  await p.route('**/*', (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.origin !== site.origin) return route.abort()
    if (req.method() === 'POST' && url.pathname === '/api/v3/rental/bookings') {
      errors.push('Попытка отправить заявку')
      return route.abort()
    }
    return route.continue()
  })
  const button = (name) => p.getByRole('button', { name, exact: true })
  const input = (name) => p.getByLabel(name, { exact: true })
  const start = input('Дата · Выдача')
  const end = input('Дата · Возврат')
  const startClock = input('Время · Выдача')
  const endClock = input('Время · Возврат')
  const apply = button('Применить срок')
  const proceed = button('Перейти к оформлению')
  const ready = () =>
    p
      .getByText(/Передача разрешена|На этот срок всё доступно/)
      .first()
      .waitFor()
  const cell = (day, selector = '') => p.locator('.calendar-grid [data-day="' + day + '"]' + selector)
  async function clocks() {
    assert.equal(await startClock.inputValue(), '14:35')
    assert.equal(await endClock.inputValue(), '16:40')
  }
  async function fits() {
    const overflow = await p.evaluate(() =>
      [
        ...document.querySelectorAll(
          'body,.work,.cols,.calendar-grid,.exact-time,.date-input,.exact-time input,.gear-line,.rent-counter',
        ),
      ]
        .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2)
        .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
    )
    assert.deepEqual(overflow, [])
  }
  try {
    await p.goto(new URL('/?as=member#gear-time', site).href)
    await p.getByRole('heading', { name: 'Срок выдачи', exact: true }).waitFor()
    const today = await p.locator('.today[data-day]').getAttribute('data-day')
    const sunday = shift(today, 7 - new Date(today + 'T00:00:00Z').getUTCDay())
    const saturday = shift(sunday, -1)
    const monday = shift(sunday, 1)
    assert.notEqual(saturday.slice(0, 7), monday.slice(0, 7), 'Нужна неделя на стыке месяцев')
    for (const field of [start, end]) {
      assert.equal(await field.getAttribute('type'), 'text')
      assert.equal(await field.getAttribute('inputmode'), 'numeric')
      assert.equal(await field.getAttribute('maxlength'), '10')
      assert.equal(await field.getAttribute('placeholder'), 'ДД.ММ.ГГГГ')
    }

    await startClock.fill('1435')
    await endClock.fill('1640')
    await typeDate(start, saturday)
    await typeDate(end, monday)
    await ready()
    await clocks()
    assert(await apply.isEnabled())
    await fits()

    // After typing the return date, the calendar follows it into the new month.
    await cell(monday, '.edge.inside.to:not(.other)').waitFor()
    await button('Показать неделю').click()
    await p.locator('[data-scale=week]').waitFor()
    const week = () =>
      p.locator('.calendar-grid [data-day]').evaluateAll((xs) => xs.map((x) => x.dataset.day))
    assert.deepEqual(
      await week(),
      Array.from({ length: 7 }, (_, i) => shift(monday, i)),
    )
    await fits()
    await button('Предыдущая неделя').click()
    await cell(saturday, '.edge.inside.from').waitFor()
    assert.deepEqual(
      await week(),
      Array.from({ length: 7 }, (_, i) => shift(monday, i - 7)),
    )
    assert(await button('Предыдущая неделя').isDisabled())
    assert(await cell(sunday, '.inside').isDisabled())
    await fits()
    await button('Следующая неделя').click()
    await cell(monday, '.edge.inside.to').waitFor()
    await button('Показать месяц').click()
    await p.locator('[data-scale=month]').waitFor()
    assert.equal((await week()).length, 42)
    await clocks()
    await button('Предыдущий месяц').click()
    await cell(saturday, '.edge.inside.from:not(.other)').waitFor()
    await ready()
    const closed = cell(sunday, '.inside[data-mark="closed"]')
    await closed.waitFor()
    assert(await closed.isDisabled())
    assert.equal(await closed.getAttribute('aria-pressed'), 'false')
    assert.deepEqual(
      await p.locator('.calendar-grid .inside').evaluateAll((xs) => xs.map((x) => x.dataset.day)),
      [saturday, sunday, monday],
    )
    await button('Следующий месяц').click()
    await cell(monday, '.edge.inside.to:not(.other)').waitFor()
    await ready()
    assert.equal(await start.inputValue(), display(saturday))
    assert.equal(await end.inputValue(), display(monday))
    await clocks()

    for (const [value, reason] of [
      ['31.02.' + today.slice(0, 4), /Такой даты нет/],
      [shift(today, -1), /прошла по Москве/],
    ]) {
      await paste(start, value)
      await start.press('Tab')
      const hint = p.locator('#field-start .date-input [role=alert]').filter({ hasText: reason })
      await hint.waitFor()
      assert.equal(await start.getAttribute('aria-invalid'), 'true')
      assert.equal(await start.getAttribute('aria-describedby'), await hint.getAttribute('id'))
      assert.equal(await start.inputValue(), value.includes('-') ? display(value) : value)
      assert(await apply.isDisabled())
      await clocks()
      await fits()
    }

    await paste(start, saturday)
    await ready()
    assert.equal(await start.getAttribute('aria-invalid'), 'false')
    await paste(start, digits(sunday) + '9')
    await p.getByText(/Для даты нужно восемь цифр/).waitFor()
    assert.equal(await start.inputValue(), display(saturday))
    await paste(end, sunday + '9')
    await p
      .getByText(/Максимум 10 символов/)
      .first()
      .waitFor()
    assert.equal(await end.inputValue(), display(monday))
    await clocks()

    async function checkSunday(action, hash) {
      await paste(start, sunday)
      await start.press('Enter')
      await p
        .getByText(/Выдача в это время закрыта/)
        .first()
        .waitFor()
      assert.equal(await start.inputValue(), display(sunday))
      assert.equal(await end.inputValue(), display(monday))
      await clocks()
      assert(await action.isDisabled())
      assert.equal(new URL(p.url()).hash, hash)
      assert.equal(await p.getByRole('heading', { name: 'Детали и отправка' }).count(), 0)
      await fits()
      await paste(start, saturday)
      await ready()
      await clocks()
      assert(await action.isEnabled())
    }
    await checkSunday(apply, '#gear-time')

    // A real item makes the checkout check independent of the empty-cart guard.
    await apply.click()
    await p.waitForURL(/#(catalog|gear-cart)$/)
    if (new URL(p.url()).hash === '#catalog') {
      const add = p.locator('.model-tile button[aria-label^="Добавить ·"]:enabled').first()
      await add.waitFor()
      await p.waitForTimeout(460)
      await add.click()
      await button('Корзина · 1').first().click()
    }
    await p.waitForURL(/#gear-cart$/)
    await proceed.waitFor()
    await p.waitForTimeout(460)
    await p.locator('.time-box').getByRole('button', { name: 'Изменить', exact: true }).click()
    await ready()
    assert(await proceed.isEnabled())
    await checkSunday(proceed, '#gear-cart')
    await p.getByText('Черновик сохранён', { exact: true }).waitFor()
    assert.deepEqual(errors, [])
    console.log(engine.name(), width, today, 'ввод дат, смена месяца, закрытая выдача и оформление — OK')
  } catch (error) {
    console.error(engine.name(), width, (await p.locator('body').innerText()).slice(-720))
    throw error
  } finally {
    await p.context().close()
  }
}

try {
  for (const width of [320, 1366]) await check(width)
} finally {
  await browser.close()
}
