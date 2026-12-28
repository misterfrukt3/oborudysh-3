// Read-only local guide and landing. Never use a real Telegram origin.
import { chromium, webkit } from 'playwright'
import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const base = new URL(process.env.BASE_URL || 'http://127.0.0.1:8845/')
assert(base.protocol === 'http:' && base.hostname === '127.0.0.1')
for (const [engine, browserType, width, scheme] of [
  ['chromium', chromium, 1366, 'light'],
  ['webkit', webkit, 320, 'dark'],
]) {
  const browser = await browserType.launch()
  const p = await browser.newPage({
    viewport: { width, height: width > 600 ? 850 : 635 },
    isMobile: width < 600,
    hasTouch: width < 600,
    colorScheme: scheme,
  })
  const errors = []
  p.on('pageerror', (e) => errors.push(e.message))
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === base.origin || r.request().url().startsWith('file:')
      ? r.continue()
      : r.abort(),
  )
  p.setDefaultTimeout(18000)
  try {
    await p.goto(base.href)
    await p.getByRole('heading', { name: 'Тестовые аккаунты' }).waitFor()
    assert.equal(await p.locator('.role-list .tile').count(), 14)
    await p.screenshot({ path: 'tmp/landing-' + engine + '.png' })
    for (const [tour, count] of [
      ['guide', 12],
      ['pilot', 14],
    ]) {
      await p.goto(new URL('/' + tour + '/', base).href)
      assert.equal(await p.locator('nav>button').count(), count)
      for (const device of ['phone', 'desktop']) {
        await p.locator('#' + device).click()
        for (let i = 1; i <= count; i++) {
          await p.waitForFunction(
            () =>
              document.querySelector('#image')?.complete &&
              document.querySelector('#image').naturalWidth > 0,
          )
          const metrics = await p.evaluate(() => ({
            width: document.querySelector('#image').naturalWidth,
            overflow: document.documentElement.scrollWidth - innerWidth,
            active: document.querySelector('button[aria-current="step"]')?.textContent?.slice(0, 2),
            header: document.querySelector('#heading').textContent?.length,
          }))
          assert.equal(metrics.overflow, 0, 'guide horizontal scroll')
          assert.equal(metrics.width, device === 'phone' ? 390 : 1366)
          assert.equal(Number(metrics.active), i)
          assert(metrics.header > 0)
          if (i === 3)
            await p.screenshot({
              path: 'tmp/' + tour + '-' + engine + '-' + device + '.png',
              fullPage: true,
            })
          await p.locator('#next').click()
        }
      }
    }
    await p.goto(pathToFileURL(resolve('docs/guide/index.html')).href + '?tour=pilot#phone-11')
    await p.getByRole('heading', { name: 'Назначить съёмку' }).waitFor()
    await p.waitForFunction(() => document.querySelector('#image').naturalWidth === 390)
    await p.goto(pathToFileURL(resolve('docs/guide/index.html')).href + '#desktop-10')
    await p.getByRole('heading', { name: 'Подтвердить профиль' }).waitFor()
    await p.waitForFunction(() => document.querySelector('#image').naturalWidth === 1366)
    assert.deepEqual(errors, [])
    console.log('✓', engine, '· 14 тестовых аккаунтов, 52 снимка и оба локальных маршрута')
  } finally {
    await browser.close()
  }
}
