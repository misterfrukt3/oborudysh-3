/** Б4 Т19, 06.02 и 06.12. Повторная проверка в карточке сотрудника. */
import assert from 'node:assert/strict'
import { realpathSync, utimesSync } from 'node:fs'
import { basename, join } from 'node:path'
import { chromium, webkit } from 'playwright'
import { repeatCommand } from './repeat-command.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const marker = realpathSync(process.env.TEST_CLOCK)
assert(marker.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
assert.equal(basename(marker), 'studio.clock')
const { TEST_ENGINE: engine, TEST_FIRST: prior, TEST_BLOCKED: blocked, TEST_PREPARING: next } = process.env
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
const previous = (p) => button(p, 'Предыдущая бронь №184')
const recheck = (p) => button(p, 'Проверить ещё раз')
const mark = (p) => button(p, 'Отметить передачу студии')
async function load(p, actor, number) {
  await p.goto(new URL('/?as=' + actor + '#work/' + number, site).href)
  await p.locator('[data-screen="work/' + number + '"] .wk [data-step]').waitFor()
}
async function press(p, element) {
  await element.scrollIntoViewIfNeeded()
  await p.waitForTimeout(460)
  if (p.viewportSize().width < 700) await element.tap()
  else {
    await element.focus()
    await p.keyboard.press('Enter')
  }
}
async function fit(p) {
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [...document.querySelectorAll('body,.work,.wk,.wk .toolbar,.wk .toolbar button')]
      .filter(
        (e) =>
          e.getClientRects().length &&
          (e.scrollWidth > e.clientWidth + 2 || (e.tagName === 'BUTTON' && e.offsetHeight < 44)),
      )
      .map((e) => [e.className, e.textContent.slice(0, 50), e.scrollWidth, e.clientWidth, e.offsetHeight]),
  )
  assert.deepEqual(overflow, [], p.url())
}
try {
  for (const width of [320, 390, 1366])
    for (const colorScheme of ['light', 'dark']) {
      const p = await browser.newPage({
        viewport: { width, height: width < 700 ? 645 : 860 },
        isMobile: width < 700,
        hasTouch: width < 700,
        serviceWorkers: 'block',
        colorScheme,
        reducedMotion: 'reduce',
        timezoneId: 'America/New_York',
      })
      p.setDefaultTimeout(15000)
      p.on('pageerror', (e) => errors.push(e.message))
      await p.route('**/*', (r) =>
        new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
      )
      await load(p, 'admin', blocked)
      assert.equal(await p.locator('html').getAttribute('data-theme'), colorScheme)
      await previous(p).waitFor()
      assert.equal(await mark(p).count(), 0)
      await fit(p)
      await press(p, previous(p))
      await p.locator('[data-screen="booking/' + prior + '"]').waitFor()
      await button(p, 'Выдача и приём').waitFor()
      await load(p, 'admin', next)
      await p
        .getByText('Идёт подготовка студии. Передать её можно 18.01.2027 в 16:25 мск.', { exact: true })
        .waitFor()
      assert.equal(await previous(p).count(), 0)
      assert.equal(await mark(p).count(), 0)
      await fit(p)
      const final = width === 1366 && colorScheme === 'dark'
      if (final) {
        const ready = Date.parse('2027-01-18T16:25:00+03:00') / 1000
        utimesSync(marker, ready, ready)
      }
      await Promise.all([
        p.waitForResponse(
          (response) => response.url() === site.origin + '/api/v3/work/' + next && response.ok(),
        ),
        press(p, recheck(p)),
      ])
      if (final) {
        await mark(p).waitFor()
        await repeatCommand(
          p,
          mark(p),
          'work/' + next,
          () => p.getByText('Передача помещения записана', { exact: true }).waitFor(),
          { after: true },
        )
        await p.locator('.wk [data-step="issued"]').waitFor()
        assert.equal(await mark(p).count(), 0)
      }
      await load(p, 'manual', blocked)
      assert.equal(await previous(p).count(), 0)
      assert.equal(await recheck(p).count(), 0)
      assert.equal(await mark(p).count(), 0)
      await p.close()
      console.log(engine, width, colorScheme, '626 и 628 проверены')
    }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
