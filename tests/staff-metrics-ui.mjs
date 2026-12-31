import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
const employee = 'Ольга Туманова'
const group = (p, name) => p.locator('.rp-breakdown > summary').filter({ hasText: name })
async function open(who, width, colorScheme = 'light') {
  const page = await browser.newPage({
    viewport: { width, height: width < 400 ? 650 : 850 },
    isMobile: width <= 720,
    hasTouch: width <= 720,
    serviceWorkers: 'block',
    colorScheme,
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(9000)
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  await page.goto(new URL('/?as=' + who + '#reports', site).href)
  await page.locator('[data-screen]').first().waitFor()
  return page
}
async function fit(p) {
  await p.evaluate(() => document.fonts.ready)
  const problems = await p.evaluate(() => {
    const visible = (el) => !!el.getClientRects().length
    const overflow = [
      ...document.querySelectorAll(
        'body,.work,.rp,.rp-breakdown,.rp-compact-fields,.rp-compact-rows,.rp-staff-card,dialog,.rp-source,.rp-sources',
      ),
    ]
      .filter((e) => visible(e) && e.scrollWidth > e.clientWidth + 2)
      .map((e) => [e.className, e.scrollWidth, e.clientWidth])
    const tiny = [...document.querySelectorAll('button.rp-metric,.rp-source')]
      .filter((e) => visible(e) && (e.offsetWidth < 44 || e.offsetHeight < 44))
      .map((e) => [e.innerText, e.offsetWidth, e.offsetHeight])
    const broken = []
    for (const th of document.querySelectorAll('.rp-breakdown th')) {
      if (!visible(th)) continue
      for (const word of th.textContent.matchAll(/\S+/g)) {
        const range = document.createRange()
        range.setStart(th.firstChild, word.index)
        range.setEnd(th.firstChild, word.index + word[0].length)
        if (range.getClientRects().length > 1) broken.push(word[0])
      }
    }
    return [...overflow, ...tiny, ...broken]
  })
  assert.deepEqual(problems, [], p.url())
}
async function reveal(p, name, width) {
  if (width <= 720) {
    const summary = p.locator('.rp-staff-card > summary').filter({ hasText: name })
    if (!(await summary.evaluate((s) => s.parentElement.open))) await summary.click()
  }
}
async function sources(p, name, count) {
  const target = button(p, name)
  if (p.viewportSize().width <= 720) await target.tap()
  else if (name.includes('Ср. приём')) {
    await target.focus()
    await p.keyboard.press('Enter')
  } else await target.click()
  const modal = p.getByRole('dialog')
  await modal.waitFor()
  assert.equal(await modal.locator('.rp-source').count(), count)
  await fit(p)
  return modal
}
async function close(p) {
  await button(p.getByRole('dialog'), 'Закрыть').click()
  await p.getByRole('dialog').waitFor({ state: 'hidden' })
}
try {
  for (const color of ['light', 'dark'])
    for (const width of [320, 390, 1366]) {
      const p = await open('senior', width, color)
      assert.equal(await p.locator('html').getAttribute('data-theme'), color)
      await button(p, 'Сотрудники').click()
      await group(p, 'Работа команды').waitFor()
      await reveal(p, employee, width)
      await fit(p)
      const details = await sources(p, employee + ' · Приёмы · 2', 2)
      const text = await details.innerText()
      assert(!/Выдача|Студия|Техника №186|Согласование/.test(text), text)
      assert.equal((text.match(/Техника №184/g) || []).length, 2)
      assert.match(text, /1 шт\./)
      assert.match(text, /2 шт\./)
      await close(p)
      await sources(p, employee + ' · Ср. приём · 1,5', 2)
      await p.keyboard.press('Escape')
      await p.getByRole('dialog').waitFor({ state: 'hidden' })
      const opened = await sources(p, employee + ' · Открытия 628 · 1', 1)
      assert.match(await opened.innerText(), /время открытия неизвестно/)
      await close(p)
      await reveal(p, 'Команда', width)
      const team = await sources(p, 'Команда · Выдано шт. · 6', 2)
      assert.match(await team.innerText(), /Марк Мирный/)
      await close(p)
      await group(p, 'Топ по отказам').click()
      const inspected = await sources(p, employee + ' · Рассмотрено · 2', 2)
      assert.match(await inspected.innerText(), /Студия 626 №184/)
      assert.match(await inspected.innerText(), /Техника №184/)
      await close(p)
      const rejected = await sources(p, 'Топ по отказам · ' + employee, 1)
      assert.match(await rejected.innerText(), /Нет времени/)
      await rejected.locator('.rp-source').click()
      await p.locator('[data-screen="booking/' + process.env.TEST_ROOM + '"]').waitFor()
      await p.locator('main h1').first().waitFor()
      await p.goBack()
      await group(p, 'Работа команды').waitFor()
      assert(await button(p, employee + ' · Рассмотрено · 2').isVisible())
      await group(p, 'Причины отказов').click()
      await sources(p, 'Причины отказов · Нет времени', 2)
      await close(p)
      await group(p, 'Другие исходы и доработка').click()
      await sources(p, 'Другие исходы и доработка · Команда недоступна', 1)
      await close(p)
      await reveal(p, employee, width)
      const receipt = await sources(p, employee + ' · Принято шт. · 3', 2)
      await receipt.locator('.rp-source').first().click()
      await p.locator('[data-screen="booking/' + process.env.TEST_GEAR + '"]').waitFor()
      await p.locator('main h1').first().waitFor()
      await p.goBack()
      await group(p, 'Работа команды').waitFor()
      assert(await button(p, employee + ' · Принято шт. · 3').isVisible())
      const points = await sources(p, employee + ' · Баллы · 0,025', 1)
      await points.locator('.rp-source').click()
      await p.locator('[data-screen="scores"]').waitFor()
      const field = p.getByLabel('Сотрудник, заявка или событие')
      assert.match(await field.inputValue(), /^v3:628:\d+:open:/)
      assert.equal(await p.locator('[data-screen="scores"] article').count(), 1)
      await p.close()
      console.log(
        '✓',
        engine.name(),
        width,
        color,
        'приёмы, среднее, открытие, команда, решения, причины, отмена, баллы',
      )
    }
  for (const who of ['admin', 'member']) {
    const p = await open(who, 390)
    assert.notEqual(new URL(p.url()).hash, '#reports')
    assert.equal(await p.locator('.rp-breakdown').count(), 0)
    await p.close()
  }
  assert.deepEqual(errors, [])
} catch (error) {
  for (const ctx of browser.contexts()) {
    const p = ctx.pages()[0]
    if (p)
      console.log(
        new URL(p.url()).hash,
        (
          await p
            .locator('main')
            .innerText()
            .catch(() => '')
        ).slice(-600),
      )
  }
  console.error(errors)
  throw error
} finally {
  await browser.close()
}
