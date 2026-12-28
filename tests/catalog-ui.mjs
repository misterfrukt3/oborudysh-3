/** Rebuild the client in memory. All API traffic goes to a disposable demo on loopback. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { build } from 'esbuild'
import { chromium, webkit } from 'playwright'

const memory = await build({
  entryPoints: ['web/main.tsx'],
  bundle: true,
  format: 'esm',
  target: 'es2022',
  jsx: 'automatic',
  outfile: 'tmp/catalog-client.js',
  write: false,
  external: ['/art/*'],
  define: { __LOCAL_ART__: 'false', 'process.env.NODE_ENV': '"production"' },
})
const assets = new Map(memory.outputFiles.map((f) => ['/' + basename(f.path), Buffer.from(f.contents)]))
assets.set(
  '/',
  readFileSync('web/index.html', 'utf8')
    .replace('/main.tsx', '/catalog-client.js')
    .replace('</head>', '<link rel="stylesheet" href="/catalog-client.css"></head>'),
)

async function check(origin, engine, width, theme) {
  const browser = await engine.launch()
  try {
    const page = await browser.newPage({
      viewport: { width, height: 760 },
      colorScheme: theme,
      hasTouch: width < 600,
      isMobile: width < 600,
      reducedMotion: 'reduce',
    })
    page.setDefaultTimeout(25000)
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('response', (r) => {
      if (r.status() >= 500) errors.push(r.status())
    })
    await page.route('**/*', (route) => {
      const req = route.request()
      const url = new URL(req.url()),
        path = url.pathname
      if (url.origin !== origin) {
        errors.push('Внешний запрос')
        return route.abort()
      }
      if (assets.has(path))
        return route.fulfill({
          body: assets.get(path),
          contentType: path.endsWith('css')
            ? 'text/css'
            : path.endsWith('.js')
              ? 'application/javascript'
              : 'text/html;charset=utf-8',
        })
      if (/^\/art\/[a-zA-Z0-9._-]+$/.test(path))
        return route.fulfill({ path: resolve('web/public' + path) })
      return route.continue()
    })
    const button = (name) =>
      page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
    const hit = async (target) => {
      const element = typeof target === 'string' ? button(target) : target
      await element.evaluate((e) => e.scrollIntoView({ block: 'nearest', behavior: 'instant' }))
      await page.waitForTimeout(475)
      if (width < 600) await element.tap()
      else await element.click()
    }
    const tile = page.locator('.model-tile')
    const rail = page.locator('.category-rail')
    const q = page.getByRole('searchbox').first()
    const expectCount = async (n) => {
      await page.waitForFunction((count) => document.querySelectorAll('.model-tile').length === count, n)
      assert.equal(new Set(await tile.locator('b').allTextContents()).size, n)
    }
    const fit = async () => {
      await page.evaluate(() => document.fonts.ready)
      assert.deepEqual(
        await page.evaluate(() =>
          Array.from(
            document.querySelectorAll(
              'body,.work,.model-grid,.model-tile,.rent-counter,.gear-line,.kit-card,dialog[open]',
            ),
          )
            .filter((e) => e.scrollWidth > e.clientWidth + 2)
            .map((e) => e.className),
        ),
        [],
      )
    }
    const waitPlan = (pred) =>
      page
        .waitForResponse((r) => r.url().endsWith('/api/v3/planning') && pred(r.request().postDataJSON()))
        .then((r) => r.json())
    const first = waitPlan((b) => b.view === 'catalog' && !b.page)
    await page.goto(origin + '/?as=member#catalog')
    const response = await first
    assert.equal(response.catalog.total, 20)
    assert.equal(response.models.length, 12)
    assert.equal(response.models.find((m) => m.id === 1).availableNow, 2)
    assert(response.models.filter((m) => !m.allowed).every((m) => !('availableNow' in m)))
    await tile
      .filter({ hasText: 'Sony α7 IV' })
      .getByText('Сейчас свободно 2 из 2', { exact: true })
      .waitFor()
    assert(
      response.models.every(
        (m) => !('search' in m || 'description' in m || 'specs' in m || 'available' in m),
      ),
    )
    await expectCount(12)
    assert.equal(await rail.getByRole('button').count(), 8)
    await fit()
    await hit('Память и кабели')
    await expectCount(4)
    await q.pressSequentially('USB C', { delay: 100 })
    await expectCount(2)
    assert.equal(await q.inputValue(), 'USB C')
    const left = await rail.evaluate((e) => e.scrollLeft)
    if (width < 600) assert(left > 0)
    await hit('Открыть · Картридер')
    await page.getByRole('heading', { name: 'Картридер', exact: true }).waitFor()
    await page.getByText('Разъём', { exact: true }).waitFor()
    await hit('Назад')
    await expectCount(2)
    assert.equal(await q.inputValue(), 'USB C')
    assert.equal(await button('Память и кабели').getAttribute('aria-pressed'), 'true')
    assert(Math.abs((await rail.evaluate((e) => e.scrollLeft)) - left) < 2)
    await q.fill('Сони')
    await page.getByText('В этой категории ничего не нашлось.', { exact: true }).waitFor()
    await hit('Искать во всех категориях')
    await expectCount(5)
    await q.fill('Несуществующая техника')
    await page.getByText('По запросу ничего не нашлось.', { exact: true }).waitFor()
    await hit('Сбросить')
    await expectCount(12)
    const second = waitPlan((b) => b.page === 1)
    await hit('Показать ещё')
    assert.equal((await second).models.length, 8)
    await expectCount(20)
    const cable = button('Открыть · Кабель HDMI')
    await cable.evaluate((e) => e.scrollIntoView({ block: 'center' }))
    const offset = await page.locator('.work').evaluate((e) => e.scrollTop)
    assert(offset > 100)
    await hit(cable)
    await page.getByRole('heading', { name: 'Кабель HDMI', exact: true }).waitFor()
    await hit('Назад')
    await expectCount(20)
    await page.waitForFunction((y) => Math.abs(document.querySelector('.work').scrollTop - y) < 2, offset)
    await hit('Добавить · Кабель HDMI')
    await button('Корзина · 1').waitFor()
    const filtered = waitPlan((b) => b.q === 'A7M4')
    await q.fill('A7M4')
    assert.deepEqual(
      (await filtered).models.map((m) => m.id).sort((a, b) => a - b),
      [1, 19],
    )
    await expectCount(1)
    await hit('Добавить · Sony α7 IV')
    await hit('Корзина · 2')
    await page.getByText('2 поз. · 2 шт.', { exact: true }).waitFor()
    await page.getByLabel('Количество · Кабель HDMI').waitFor()
    await page.getByLabel('Количество · Sony α7 IV').waitFor()
    await page.getByRole('heading', { name: 'Совместимость' }).waitFor()
    await fit()
    await hit('Сохранить как набор')
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название набора').fill('Съёмка в мастерской')
    await dialog.getByLabel('Добавить модель').selectOption('8')
    await dialog.getByLabel('Количество · amaran PT4c').waitFor()
    await hit(dialog.getByRole('button', { name: 'Сохранить', exact: true }))
    await dialog.waitFor({ state: 'hidden' })
    await page.getByRole('heading', { name: 'Срок выдачи', exact: true }).waitFor()
    assert(await button('Перейти к оформлению').isDisabled())
    await hit('Показать неделю')
    assert.equal(await page.locator('.calendar-grid button[data-day]').count(), 7)
    await fit()
    await hit(page.locator('[data-day="2027-01-19"]'))
    await hit(page.locator('[data-day="2027-01-20"]'))
    await page.getByText('На этот срок всё доступно', { exact: true }).waitFor()
    assert.equal(await button('Применить срок').count(), 0)
    await hit('Подобрать технику')
    await expectCount(1)
    await tile
      .first()
      .getByText(/Свободно 2 из 2/)
      .waitFor()
    await q.clear()
    await expectCount(12)
    await hit('Показать ещё')
    await expectCount(20)
    await tile.filter({ hasText: 'Кабель HDMI' }).getByText('Свободно 6 из 6', { exact: true }).waitFor()
    await fit()
    await hit('Готовые наборы')
    await hit('Мои наборы')
    await page.locator('.kit-card').filter({ hasText: 'Съёмка в мастерской' }).waitFor()
    assert.deepEqual(errors, [])
    console.log(
      engine.name(),
      width,
      '✓ 12 + 8, фильтры, возврат к позиции, корзина, совместимость, набор и срок',
    )
  } finally {
    await browser.close()
  }
}
const base = new URL(process.env.BASE_URL)
assert.equal(base.protocol, 'http:')
assert.equal(base.hostname, '127.0.0.1')
assert(['chromium', 'webkit'].includes(process.env.TEST_ENGINE))
if (process.env.TEST_ENGINE === 'webkit') await check(base.origin, webkit, 320, 'dark')
else await check(base.origin, chromium, 1366, 'light')
