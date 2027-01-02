/** Functional fixtures for pilot cart flows. All HTTP is restricted to this temporary origin. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

export const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const mobile = engine === 'webkit'
const api = site.origin + '/api/v3/'
const draft = api + 'rental/draft'

export async function scenarios(task) {
  const browser = await { chromium, webkit }[engine].launch()
  try {
    for (const scheme of ['light', 'dark']) {
      const page = await browser.newPage({
        viewport: mobile
          ? { width: scheme === 'light' ? 320 : 390, height: 780 }
          : { width: 1366, height: 844 },
        isMobile: mobile,
        hasTouch: mobile,
        colorScheme: scheme,
        reducedMotion: 'reduce',
        serviceWorkers: 'block',
        timezoneId: 'Asia/Yekaterinburg',
      })
      const writes = [],
        errors = []
      page.setDefaultTimeout(20000)
      page.on('pageerror', (e) => errors.push(e.message))
      page.on('response', (r) => {
        if (r.status() >= 500) errors.push([new URL(r.url()).pathname, r.status()])
      })
      await page.route('**/*', (r) => {
        const q = r.request()
        if (new URL(q.url()).origin !== site.origin) {
          errors.push('Внешняя сеть')
          return r.abort()
        }
        if (q.url() === api + 'rental/bookings' && q.method() === 'POST') errors.push('Лишняя бронь')
        if (q.url() === draft && q.method() === 'PUT') writes.push(q.postDataJSON())
        return r.continue()
      })
      const button = (name) =>
        page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
      const act = async (name) => {
        const target = button(name)
        await target.waitFor()
        // The studio button and the dialog action can land at the same spot.
        // Each action here is distinct. rental-ui separately tests the 420 ms repeat guard.
        await page.waitForTimeout(460)
        return mobile ? target.tap() : target.click()
      }
      const goto = (path) => page.goto(site.origin + '/?as=member#' + path)
      async function save(change) {
        const [response] = await Promise.all([
          page.waitForResponse((r) => r.url() === draft && r.request().method() === 'PUT'),
          change(),
        ])
        assert.equal(response.status(), 200)
        const sent = response.request().postDataJSON()
        assert.equal((await response.json()).version, sent.version + 1)
        return sent
      }
      async function fit(name) {
        await page.evaluate(() => document.fonts.ready)
        const overflowing = await page
          .locator('body,.work,.gear-line,.gear-replacement,.gear-basket,.modal-body,[data-draft-window]')
          .evaluateAll((nodes) =>
            nodes
              .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
              .map((el) => [el.className, el.clientWidth, el.scrollWidth]),
          )
        assert.deepEqual(overflowing, [], name)
        if (process.env.CAPTURE_CART === '1') {
          await page.screenshot({
            path: 'tmp/' + name + '-' + engine + '-' + scheme + '.png',
            animations: 'disabled',
          })
        }
      }
      try {
        await task({ page, scheme, goto, button, act, save, fit, writes })
        assert.deepEqual(errors, [])
      } finally {
        await page.close()
      }
      console.log(engine, scheme, mobile ? 'телефон' : 'ПК', '·', task.name, '· OK')
    }
  } finally {
    await browser.close()
  }
}
