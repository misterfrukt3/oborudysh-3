/** Т20. Общая очередь в сводке, группировка, возврат из карточки. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
async function press(p, target) {
  await target.waitFor()
  await target.scrollIntoViewIfNeeded()
  await p.waitForTimeout(460)
  if (p.viewportSize().width < 700) await target.tap()
  else {
    await target.focus()
    await p.keyboard.press('Enter')
  }
}
async function fit(p) {
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.task-screen,.task-register,.task-register td,.task-orders-mobile,.task-screen button',
      ),
    ]
      .filter((e) => e.getClientRects().length && e.scrollWidth > e.clientWidth + 2)
      .map((e) => [e.className, e.textContent.slice(0, 24), e.clientWidth, e.scrollWidth]),
  )
  assert.deepEqual(overflow, [], p.url())
}
try {
  for (const [width, colorScheme] of [
    [320, 'dark'],
    [390, 'light'],
    [1366, 'dark'],
    [1366, 'light'],
  ]) {
    const mobile = width < 700
    const p = await browser.newPage({
      viewport: { width, height: mobile ? 670 : 820 },
      isMobile: mobile,
      hasTouch: mobile,
      serviceWorkers: 'block',
      reducedMotion: 'reduce',
      timezoneId: 'America/New_York',
      colorScheme,
    })
    p.setDefaultTimeout(11000)
    p.on('pageerror', (e) => errors.push(e.message))
    await p.route('**/*', (r) =>
      new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
    )
    await p.goto(site.origin + '/?as=senior#digest')
    await press(p, button(p, 'Открыть очередь'))
    await p.locator('[data-screen="orders/decisions"]').waitFor()
    await button(p, 'Первичное согласование · 4').waitFor()
    await fit(p)
    await press(p, button(p, 'Первичное согласование · 4'))
    const rows = p.locator(mobile ? '.task-orders-mobile > .panel' : '.task-register tbody tr')
    await rows.nth(3).waitFor()
    assert.deepEqual(
      (await rows.allInnerTexts()).map((t) => t.match(/Проверка очереди (\d+)/)[1]),
      ['102', '100', '103', '101'],
    )
    assert.match(await rows.nth(0).innerText(), /Срочно/)
    assert.match(await rows.nth(1).innerText(), /В приоритете/)
    assert.match(await rows.nth(3).innerText(), /Ждёт 13 ч/)
    await fit(p)
    const select = p.getByLabel('Раздел заявок', { exact: true }).filter({ visible: true })
    if (mobile) await p.locator('.task-mobile-tabs select').selectOption('attention')
    else await press(p, button(p, 'Срочные и приоритетные'))
    await p.getByText('Срочные и приоритетные · 2', { exact: true }).waitFor()
    assert.equal(await rows.count(), 2)
    await press(p, mobile ? rows.first().locator('.summary-card') : button(p, 'Открыть заявку'))
    await p.locator('[data-screen="booking/' + process.env.TEST_URGENT + '"]').waitFor()
    await p.goBack()
    await p.getByText('Срочные и приоритетные · 2', { exact: true }).waitFor()
    assert.equal(await rows.count(), 2)
    if (mobile) assert.equal(await select.inputValue(), 'attention')
    await fit(p)
    // A counter opens its entire queue again, even after filtering on this same route.
    await p.goBack()
    await p.locator('[data-screen="orders/decisions"]').waitFor()
    await p.goBack()
    await p.locator('[data-screen="digest"]').waitFor()
    const direct = button(p, 'Первичное согласование · 4')
    await press(p, direct)
    await p.locator('[data-screen="orders/first"]').waitFor()
    await rows.first().waitFor()
    assert.equal(await rows.count(), 4, 'Повторный прямой вход по счётчику')
    if (mobile) assert.equal(await select.inputValue(), 'first')
    // Repeat through the personal plan, this time with a search term hiding three orders.
    const search = p.getByLabel('Поиск по заявкам', { exact: true })
    await search.fill('Проверка очереди 102')
    await p.getByText('Первичное согласование · 1', { exact: true }).waitFor()
    assert.equal(await rows.count(), 1)
    await p.goBack()
    await p.locator('[data-screen="digest"]').waitFor()
    await press(p, button(p, 'Открыть мои задачи'))
    await p.locator('[data-screen^="tasks/"]').waitFor()
    await press(p, direct)
    await p.locator('[data-screen="orders/first"]').waitFor()
    await rows.first().waitFor()
    assert.equal(await rows.count(), 4, 'Счётчик в личном плане')
    assert.equal(await search.inputValue(), '')
    await p.goto(site.origin + '/?as=admin#orders/decisions')
    await p.locator('[data-screen="home"]').waitFor()
    assert.equal(await button(p, 'Первичное согласование · 4').count(), 0)
    await p.close()
    console.log(engine, width, colorScheme, 'общая очередь, срочность, возврат и доступ проверены')
  }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
