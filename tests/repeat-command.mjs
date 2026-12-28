/** Б4 Т19. Hold the outgoing command until a second physical press at the same spot.
 * The original request falls through to other handlers, including the lost-response fixtures.
 * No request bodies, tokens, cookies or idempotency keys are logged.
 */
import assert from 'node:assert/strict'

export async function repeatCommand(
  page,
  button,
  endpoint,
  done,
  { after = false, delay = 0, hold = 0, method = 'POST' } = {},
) {
  const url = new URL('/api/v3/' + endpoint, page.url())
  assert.equal(url.hostname, '127.0.0.1')
  const gate = Promise.withResolvers()
  const touch = page.viewportSize().width < 600
  const requests = []
  const isWrite = (request) => request.method() === method && request.url() === url.href
  const handler = async (r) => {
    if (isWrite(r.request())) {
      requests.push(r.request())
      await gate.promise
    }
    await r.fallback()
  }
  await page.route(url.href, handler)
  try {
    await button.waitFor()
    await button.scrollIntoViewIfNeeded()
    await page.waitForTimeout(460)
    // Wait for a usable control before starting the network deadline. The
    // action itself still runs exactly once and has to start a real request.
    if (touch) await button.tap({ trial: true })
    else await button.click({ trial: true })
    // Playwright can scroll before the click. Replay the real press (including touch rounding).
    await button.evaluate((el) => {
      delete window.repeatPoint
      el.addEventListener(
        'pointerdown',
        (e) => {
          window.repeatPoint = { x: e.clientX, y: e.clientY }
        },
        { capture: true, once: true },
      )
    })
    let point
    const press = (delay = 0) =>
      touch ? page.touchscreen.tap(point.x, point.y) : page.mouse.click(point.x, point.y, { delay })
    try {
      await Promise.all([
        page.waitForRequest(isWrite, { timeout: 15000 }),
        touch ? button.tap() : button.click(),
      ])
      point = await page.evaluate(() => window.repeatPoint)
      assert(point, endpoint)
      await press()
      // Keep the operation pending beyond the initial double press window.
      if (delay) await page.waitForTimeout(delay)
    } finally {
      gate.resolve()
    }
    await done()
    if (after) {
      // A new button under the pointer must not inherit the previous action.
      const current = page.url()
      await press(hold)
      await page.waitForTimeout(175)
      assert.equal(page.url(), current, endpoint)
      assert.equal(await page.locator('dialog[open]').count(), 0, endpoint)
    }
    assert.equal(requests.length, 1, 'Повторная команда ' + endpoint)
    assert(requests[0].headers()['idempotency-key'], endpoint)
  } finally {
    gate.resolve()
    await page.unroute(url.href, handler)
  }
}
