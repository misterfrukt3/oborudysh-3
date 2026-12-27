/** Resize a live kit and a booking draft. Does not connect to a running instance. */
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { resolve } from 'node:path'
import { chromium, webkit } from 'playwright'

const portrait = { width: 390, height: 844 }
const typing = { width: 320, height: 342 }
const landscape = { width: 844, height: 390 }
const desktop = { width: 1366, height: 420 }

async function run(browser, theme) {
  const child = spawn(resolve('.venv/bin/python'), ['-m', 'tools.test_server'], {
    env: { ...process.env, TEST_PILOT_CLOCK: 'fixed' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const stream = createInterface({ input: child.stdout })
  const stopped = once(child, 'exit')
  let page
  const tag = browser.browserType().name() + '-' + theme
  try {
    const origin = await Promise.race([
      once(stream, 'line').then((v) => v[0]),
      stopped.then(() => {
        throw Error('Local server exited')
      }),
    ])
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    page = await browser.newPage({
      viewport: portrait,
      colorScheme: theme,
      hasTouch: true,
      isMobile: true,
      reducedMotion: 'reduce',
      timezoneId: 'America/Los_Angeles',
      serviceWorkers: 'block',
    })
    page.setDefaultTimeout(11000)
    const errors = [],
      writes = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.route('**/*', (r) => {
      const req = r.request(),
        url = new URL(req.url())
      if (url.origin !== origin && url.protocol !== 'data:') {
        errors.push('external')
        return r.abort()
      }
      if (req.method() === 'PUT' || (req.method() === 'POST' && url.pathname.endsWith('/rental/bookings')))
        writes.push(url.pathname)
      return r.continue()
    })
    async function fit(where, size) {
      await page.setViewportSize(size)
      await page.evaluate(() => document.fonts.ready)
      await page.waitForFunction(
        ([w, h]) => Math.abs(innerWidth - w) <= 1 && Math.abs(innerHeight - h) <= 1,
        [size.width, size.height],
      )
      await page.evaluate(
        () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
      )
      const overflow = await page.evaluate(() =>
        [
          ...document.querySelectorAll(
            'body,.work,.panel,.stack,.modal-body,dialog[open],.gear-line,.calendar-grid,.time-box,.exact-time,.date-input,.clock-input',
          ),
        ]
          .filter(
            (el) =>
              el.clientWidth && el.scrollWidth > el.clientWidth + 2 && !el.closest('details:not([open])'),
          )
          .map((el) => [el.className, el.scrollWidth, el.clientWidth]),
      )
      assert.deepEqual(overflow, [], tag + ' ' + where + JSON.stringify(overflow))
    }
    const button = (name) =>
      page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
    const field = (name) => page.getByLabel(name, { exact: true })
    const dialog = page.getByRole('dialog')
    async function tap(el) {
      if (typeof el === 'string') el = button(el)
      await el.waitFor()
      await page.waitForTimeout(475)
      await el.tap()
    }
    async function visibleInput(el) {
      const reached = await el.evaluate((field) => {
        const { x, y, width, height } = field.getBoundingClientRect()
        return (
          document.activeElement === field &&
          document.elementFromPoint(x + width / 2, y + height / 2) === field
        )
      })
      assert(reached, tag + ' · input not visible or covered: ' + (await el.getAttribute('aria-label')))
    }
    await page.goto(origin + '/?as=member#kits')
    await tap(page.locator('.kit-card').filter({ hasText: 'Интервью' }))
    await tap('Проверить наличие на дату')
    const issue = field('Дата · Выдача'),
      ret = field('Дата · Возврат')
    await issue.tap()
    await fit('keyboard', typing)
    await page.waitForTimeout(350)
    await visibleInput(issue)
    await page.keyboard.type('04092027')
    await page.keyboard.press('Tab')
    await page.waitForTimeout(250)
    await visibleInput(field('Время · Выдача'))
    await field('Время · Выдача').fill('1435')
    await ret.tap()
    await page.keyboard.type('06092027')
    await field('Время · Возврат').fill('1815')
    await dialog.getByText('На этот срок всё доступно', { exact: true }).waitFor()
    await fit('rotation', landscape)
    assert.equal(await issue.inputValue(), '04.09.2027')
    assert.equal(await ret.inputValue(), '06.09.2027')
    assert.equal(await dialog.locator('.inside').count(), 3)
    await tap('Вернуться к набору')
    await dialog.getByText('Москва · 51 ч 40 мин', { exact: true }).waitFor()
    assert.deepEqual(writes, [])
    await fit('preview', desktop)
    await tap('Добавить в корзину')
    await page.getByText('Черновик сохранён', { exact: true }).first().waitFor()
    await fit('cart', typing)
    await tap('Перейти к оформлению')
    const title = page.locator('#field-title')
    await title.fill('Проверка экрана')
    await fit('details', landscape)
    await page.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await page.locator('#field-note').fill('Два ракурса')
    await fit('return', portrait)
    assert.equal(await title.inputValue(), 'Проверка экрана')
    assert.equal(await page.locator('#field-note').inputValue(), 'Два ракурса')
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
    assert(!writes.some((x) => x.endsWith('/bookings')))
    assert.deepEqual(errors, [])
    console.log(tag, '320×342, 844×390, 1366×420, 390×844 · фокус, срок, возврат к форме · OK')
  } catch (error) {
    if (page && !page.isClosed()) {
      await page.screenshot({ path: 'tmp/compact-' + tag + '.png' }).catch(() => {})
      console.error(
        tag,
        (
          await page
            .locator('dialog[open],body:not(:has(dialog[open]))')
            .first()
            .innerText()
            .catch(() => '')
        ).slice(-360),
      )
    }
    throw error
  } finally {
    await page?.close()
    child.kill('SIGTERM')
    await stopped
  }
}
for (const engine of [chromium, webkit]) {
  const browser = await engine.launch()
  try {
    for (const theme of ['light', 'dark']) await run(browser, theme)
  } finally {
    await browser.close()
  }
}
