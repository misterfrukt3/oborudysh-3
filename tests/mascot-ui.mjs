/** Run only against the isolated test copy. All writes below are fictional bookings. */
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { chromium, webkit } from 'playwright'

const local = existsSync('dist-pilot/art/hand-00.webp')

async function test(engine) {
  const child = spawn(resolve('.venv/bin/python'), ['-m', 'tools.test_server'], {
    env: { ...process.env, TEST_PILOT_CLOCK: 'fixed' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const stream = createInterface({ input: child.stdout })
  const closed = once(child, 'exit')
  let browser
  const tag = engine.name() + (local ? '-local' : '-public')
  try {
    const [origin] = await Promise.race([
      once(stream, 'line'),
      closed.then(() => {
        throw Error('Test server stopped')
      }),
    ])
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    browser = await engine.launch()
    const phone = engine === webkit
    const page = await browser.newPage({
      viewport: phone ? { width: 390, height: 844 } : { width: 1366, height: 840 },
      hasTouch: phone,
      isMobile: phone,
      colorScheme: 'dark',
      serviceWorkers: 'block',
      reducedMotion: 'no-preference',
    })
    page.setDefaultTimeout(12500)
    const errors = []
    const requests = []
    let disconnected = false
    const button = (name) =>
      page
        .getByRole('button', { name, exact: typeof name === 'string' })
        .filter({ visible: true })
        .first()
    const click = async (target) => {
      const locator = typeof target === 'string' ? button(target) : target
      await locator.waitFor()
      if (phone) await locator.tap()
      else await locator.click()
    }
    const shot = async (label) => {
      if (process.env.MASCOT_REPORT_DIR)
        await page.screenshot({ path: resolve(process.env.MASCOT_REPORT_DIR, tag + '-' + label + '.png') })
    }
    const moving = async (pose, condition = 'mid') => {
      if (local) {
        await page.waitForFunction(
          ([selector, condition]) => {
            const el = document.querySelector(selector + ' canvas[data-frame]')
            if (!el) return false
            const n = Number(el.dataset.frame)
            return condition === 'mid' ? n > 1 && n < 18 : n === condition
          },
          [pose, condition],
        )
      } else {
        const image = page.locator(pose + ' .m227-camera').first()
        await image.waitFor()
        const animation = await image.evaluate((el) => getComputedStyle(el).animationName)
        assert.notEqual(animation, 'none', pose)
        if (typeof condition === 'number')
          await image.evaluate((el) =>
            Promise.all(
              el
                .getAnimations()
                .filter((a) => a.effect.getTiming().iterations === 1)
                .map((a) => a.finished),
            ),
          )
      }
    }
    const still = async (selector, index) => {
      await page.waitForFunction(
        ([selector, index, local]) => {
          const el = document.querySelector(selector)
          return (
            el &&
            !el.getAnimations({ subtree: true }).length &&
            (!local || el.querySelector('canvas')?.dataset.frame === String(index))
          )
        },
        [selector, index, local],
      )
    }
    page.on('pageerror', (e) => errors.push(e.message))
    await page.route('**/*', (route) => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.origin !== origin) {
        errors.push('external request')
        return route.abort()
      }
      requests.push(req.method() + ' ' + url.pathname)
      if (disconnected) return route.abort()
      return route.continue()
    })

    // Hold only the synthetic login. The focus sequence must finish once, not loop,
    // and no timeout may pretend the login completed.
    const gate = Promise.withResolvers()
    await page.route(
      origin + '/local/launch',
      async (r) => {
        await gate.promise
        await r.fallback()
      },
      { times: 1 },
    )
    await page.goto(origin + '/?as=anna', { waitUntil: 'domcontentloaded' })
    await moving('.m227-focus')
    await shot('focus')
    if (local) await moving('.m227-focus', 0)
    assert.equal(await page.locator('.m227-launch').getAttribute('data-ready'), 'false')
    assert.equal(
      await page.locator('.m227-launch').evaluate((el) => getComputedStyle(el).pointerEvents),
      'none',
    )
    gate.resolve()
    await page.locator('.m227-launch').waitFor({ state: 'detached' })
    await moving('.m227-hand')
    await shot('wave')
    if (local) {
      await page.waitForFunction(
        () => Number(document.querySelector('.m227-hand canvas').dataset.frame) >= 45,
      )
      await moving('.m227-hand', 0)
      await page.waitForTimeout(450)
      assert.equal(await page.locator('.m227-hand canvas').getAttribute('data-frame'), '0')
      await moving('.m227-hand')
      assert.deepEqual(
        requests.filter((path) => path.startsWith('GET /art/hand-')),
        ['GET /art/hand-00.webp', 'GET /art/hand-frames.json'],
      )
    }
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await still('.m227-hand', 6)
    await click('Начать регистрацию')
    await page.getByRole('heading', { name: 'Правила', exact: true }).waitFor()
    if (phone) assert.equal(await page.locator('.m227-still').isVisible(), false)
    else await still('.m227-still', 6)

    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await page.route(origin + '/local/launch', (r) => r.abort(), { times: 1 })
    await page.goto(origin + '/?as=member#home')
    await button('Попробовать снова').waitFor()
    await moving('.m227-down', 16)
    await shot('offline')
    // A window covered mid-fade can miss animationend. It must still release the old pose.
    await page.evaluate(() => {
      const skip = (event) => {
        if (!event.target.classList.contains('m227-in')) return
        event.stopImmediatePropagation()
        window.removeEventListener('animationend', skip, true)
      }
      window.addEventListener('animationend', skip, true)
    })
    await click('Попробовать снова')
    const tile = page.locator('.m227-tile')
    await page.locator('.m227-tile[data-pose=rest]').waitFor()
    const gear = page.locator('.launch-gear')
    const height = await gear.evaluate((el) => el.offsetHeight)
    const checkTileEdge = async () => {
      const edge = await gear.evaluate((el) => {
        const style = getComputedStyle(el)
        return [
          style.backgroundOrigin,
          style.backgroundRepeat,
          style.backgroundImage.startsWith('linear-gradient('),
        ]
      })
      assert.deepEqual(edge, ['border-box', 'no-repeat', true])
    }
    await moving('.m227-tile .m227-rest')
    await checkTileEdge()
    await page.locator('.m227-out').waitFor({ state: 'detached' })
    assert.equal(await tile.locator(':scope > span').count(), 1)
    await shot('home')
    assert.equal(await gear.evaluate((el) => el.offsetHeight), height)
    assert(
      await tile
        .locator('svg path')
        .evaluateAll((paths) => paths.length === 2 && paths.every((p) => p.getAnimations().length)),
    )
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' })
    await still('.m227-tile .m227-rest', 5)
    await checkTileEdge()
    assert.equal(await tile.getAttribute('data-pose'), 'rest')
    await click('Мои брони')
    await still('.bk-empty .m227-rest', 5)
    await shot('mine')
    await click('Главная')
    await still('.m227-tile .m227-rest', 5)
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await click(page.locator('.launch-626'))
    await click(page.locator('[data-day="2027-09-07"]'))
    await click(button(/Студия 626 · свободно 09:00/))
    await page.getByRole('button', { name: 'Далее', exact: true, disabled: false }).waitFor()
    await click('Далее')
    await page.locator('#field-title').fill('Съёмка в студии')
    await page.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await click('Отправить заявку')
    await page.locator('.m227-wake').waitFor()
    await page.getByRole('heading', { name: 'Студия 626 №1' }).waitFor()
    await moving('.m227-check', 18)
    await shot('sent')
    assert.equal(requests.filter((path) => path === 'POST /api/v3/rental/bookings').length, 1)
    await click('Главная')
    await page.locator('.bk-entry').waitFor()
    assert.equal(await tile.getAttribute('data-pose'), 'rest')
    await page.reload()
    await page.locator('.m227-tile[data-pose="4"]').waitFor()
    await page
      .locator('.m227-tile img:visible')
      .first()
      .evaluate((img) => img.decode())
    await page.reload()
    await page.locator('.m227-tile[data-pose="5"]').waitFor()
    await page.locator('.m227-out').waitFor({ state: 'detached' })
    await page
      .locator('.m227-tile img:visible')
      .first()
      .evaluate((img) => img.decode())
    await shot('pose')
    await page.emulateMedia({ colorScheme: 'dark' })
    assert.equal(await tile.getAttribute('data-pose'), '5')
    await click('Мои брони')
    await page.locator('.bk-entry').waitFor()
    await click('Главная')
    await page.locator('.m227-tile[data-pose="5"]').waitFor()
    assert.equal(await page.locator('.m227-out').count(), 0)
    assert.equal(await page.locator('.m227-tile .m227-rest').count(), 0)
    disconnected = true
    await page.context().setOffline(true)
    await page.locator('.offline .m227-inline').waitFor()
    await shot('disconnected')
    assert(await button('Обновить').isEnabled())
    disconnected = false
    await page.context().setOffline(false)
    await page.locator('.offline').waitFor({ state: 'detached' })
    assert.equal(await page.locator('.bk-entry').count(), 1)
    if (!local) assert(!requests.some((r) => /\.webp$|mascot-.*\.png$|-frames\.json$/.test(r)))
    assert.deepEqual(errors, [])
    console.log(
      tag,
      '✓ загрузка, приветствие, правила, повтор входа, сон, отправка, смена сеанса и темы, уменьшение движения',
    )
  } finally {
    await browser?.close()
    if (child.exitCode === null) child.kill('SIGTERM')
    await closed
  }
}
for (const engine of [chromium, webkit]) await test(engine)
