/** The dashboard suite calls this after its employee counters, on its own temporary database. */
import assert from 'node:assert/strict'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
const day = (n, h) => '2027-01-' + n + 'T' + h + ':00:00+03:00'

export async function checkOverview(browser) {
  const author = await actor('head')
  const senior = await actor('senior')
  async function book(date, title, action) {
    const row = await author('rental/bookings', {
      kind: 'equipment',
      title,
      org: 'Media BMSTU',
      start: day(date, 14),
      end: day(date, 16),
      items: { 1: 1 },
      draftVersion: (await author('rental/draft')).version,
    })
    if (action)
      await senior('rental/booking/' + row.number, {
        action,
        version: row.version,
        ...(action === 'correct' ? { reason: 'Проверь время' } : {}),
      })
    return author('rental/booking/' + row.number)
  }

  const p = await browser.newPage({
    viewport: { width: 390, height: 844 },
    colorScheme: 'dark',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const errors = []
  p.setDefaultTimeout(15000)
  try {
    p.on('pageerror', (err) => errors.push(err.message))
    await p.route('**/*', (r) => {
      if (new URL(r.request().url()).origin === site.origin) return r.continue()
      errors.push('external request')
      return r.abort()
    })
    await p.goto(site.origin + '/?as=head#home')
    await p.getByRole('heading', { name: 'Пока нет броней' }).waitFor()
    assert.equal(await p.locator('.bk-all').count(), 0)
    const correction = await book(19, 'Интервью во вторник', 'correct')
    await book(20, 'Съёмка в среду', 'approve')
    await book(21, 'Запись в четверг')
    await p.reload()
    await p.locator('.bk-entry').nth(2).waitFor()
    const deadline = p.locator('.bk-card').filter({ hasText: correction.title })
    await deadline.getByText('До 17:00 мск', { exact: true }).waitFor()
    assert.equal(await deadline.locator('time').innerText(), '17:00')
    assert.equal(await p.locator('.bk-more').count(), 0)
    assert.equal(await p.locator('.bk-chat').count(), 3)
    await p.evaluate(() => document.fonts.ready)
    for (const width of [390, 320, 1400]) {
      await p.setViewportSize({ width, height: 844 })
      const g = await p.evaluate(() => {
        const rect = (selector) => document.querySelector(selector).getBoundingClientRect()
        const cards = [...document.querySelectorAll('.bk-entry')]
        const controls = [...document.querySelectorAll('.home-227 button,.apphead button,.footnav button')]
        return {
          x: rect('.launch-gear').x,
          header: rect('.brand-link').x,
          gear: rect('.launch-gear').height,
          room: rect('.launch-room').height,
          fits: cards.at(-1).getBoundingClientRect().bottom <= rect('.work').bottom + 1,
          small: controls.filter((e) => e.offsetWidth && e.offsetHeight < 44).map((e) => e.className),
          overflow: document.querySelector('.work').scrollWidth - innerWidth,
        }
      })
      assert.deepEqual(g.small, [])
      assert(g.overflow < 2)
      if (width === 390) {
        assert(Math.abs(g.gear - 122) < 2 && Math.abs(g.room - 104) < 2)
        assert(g.fits, 'Третья бронь должна помещаться над навигацией')
      }
      if (width === 1400) assert(Math.abs(g.x - 113) < 2 && Math.abs(g.header - g.x) < 2)
    }
    const chat = p.getByRole('button', { name: 'Чат · Техника №' + correction.displayNo, exact: true })
    await chat.focus()
    await p.keyboard.press('Enter')
    await p.waitForURL((u) => u.hash === '#chat/' + correction.number)
    await p.goBack()
    await deadline.waitFor()
    await p.locator('.bk-all').press('Enter')
    await p.waitForURL(/#mine$/)
    await p.locator('.bk-more').filter({ hasText: 'Исправь заявку до' }).waitFor()
    await p.locator('.bk-more').filter({ hasText: 'Приём · Ожидается назначение' }).waitFor()
    assert.deepEqual(errors, [])
    console.log(
      browser.browserType().name(),
      '· старт без броней, три карточки, срок, чат и клавиатура · OK',
    )
  } finally {
    await p.close()
  }
}
