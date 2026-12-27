/** Б4 Т19. Hold the outgoing command until a second physical press at the same spot.
 * The original request falls through to other handlers, including the lost-response fixtures.
 * No request bodies, tokens, cookies or idempotency keys are logged.
 */
import assert from 'node:assert/strict'

export async function repeatCommand(page, button, endpoint, done, { after = false } = {}) {
  const url = new URL('/api/v3/' + endpoint, page.url())
  assert.equal(url.hostname, '127.0.0.1')
  const gate = Promise.withResolvers()
  const touch = page.viewportSize().width < 600
  const requests = []
  const isWrite = (request) => request.method() === 'POST' && request.url() === url.href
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
    const request = page.waitForRequest(isWrite, { timeout: 15000 })
    const spot = await button.boundingBox()
    assert(spot, endpoint)
    const x = Math.floor(spot.x + spot.width / 2)
    const y = Math.floor(spot.y + spot.height / 2)
    const press = () => (touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y))
    try {
      await Promise.all([request, touch ? button.tap() : button.click()])
      await press()
    } finally {
      gate.resolve()
    }
    await done()
    if (after) {
      // A new button under the pointer must not inherit the previous action.
      const current = page.url()
      await press()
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
