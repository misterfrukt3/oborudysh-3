/** 15.10. Navigate the production client against a disposable staff archive on loopback. */
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { chromium, webkit } from 'playwright'

const source = `import asyncio, signal, tempfile
from pathlib import Path
from aiohttp import web
from app import http
from app.common import ROOT
from tools.benchmark_pilot import seed, NOW

async def run():
    with tempfile.TemporaryDirectory(dir=ROOT/"tmp",prefix="staff-archive-ui-") as directory:
        app = http.create_app(Path(directory)/"demo.db",demo=True,clock=lambda:NOW,background=False)
        await app[http.STORE].call(seed,28,False)
        runner = web.AppRunner(app,access_log=None)
        await runner.setup()
        site = web.TCPSite(runner,"127.0.0.1",0)
        await site.start()
        stopped = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stopped.set)
        print(f"http://127.0.0.1:{runner.addresses[0][1]}",flush=True)
        try:
            await stopped.wait()
        finally:
            await runner.cleanup()
asyncio.run(run())`

async function check(origin, engine, width, role, theme, view) {
  const tag = [engine.name(), width, role, theme, view].join('-')
  const browser = await engine.launch()
  const touch = width < 600
  const p = await browser.newPage({
    viewport: { width, height: 760 },
    colorScheme: theme,
    hasTouch: touch,
    isMobile: touch,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  const errors = []
  p.setDefaultTimeout(11000)
  try {
    p.on('pageerror', (e) => errors.push(e.message))
    p.on('response', (r) => {
      if (r.status() >= 500) errors.push(r.status())
    })
    const asks = []
    await p.route('**/*', (route) => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.origin !== origin) {
        errors.push('external')
        return route.abort()
      }
      if (url.pathname === '/api/v3/tasks/query') asks.push(req.postDataJSON())
      return route.continue()
    })
    const button = (name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
    const hit = async (control) => {
      const el = typeof control === 'string' ? button(control) : control
      await el.scrollIntoViewIfNeeded()
      await p.waitForTimeout(425)
      if (touch) await el.tap()
      else await el.click()
    }
    await p.goto(origin + '/?as=' + role + '#' + view)
    const field = p.getByRole('searchbox')
    await field.fill('Кадр')
    if (view === 'search') {
      await hit('Найти')
      await hit('Показать архив · 75')
    } else if (touch) {
      await p.getByLabel('Раздел заявок', { exact: true }).filter({ visible: true }).selectOption('archive')
    } else {
      await hit('Архив')
    }
    const label = (n) => p.getByText('Страница ' + n, { exact: true })
    const selector = touch ? '.task-orders-mobile .summary-card' : '.task-register tbody tr button'
    const cards = p.locator(selector)
    const expectPage = async (n, size) => {
      await label(n).waitFor()
      await p.getByText('Архив · 75', { exact: true }).first().waitFor()
      await p.waitForFunction(
        ([selector, size]) => document.querySelectorAll(selector).length === size,
        [selector, size],
      )
      const texts = await cards.allInnerTexts()
      assert.equal(new Set(texts).size, size)
      assert(texts.every((t) => t.includes('Архив Кадр')))
      return texts
    }
    const all = []
    for (let page = 1; page <= 4; page++) {
      if (page > 1) await hit('Дальше')
      all.push(...(await expectPage(page, page === 4 ? 15 : 20)))
    }
    assert.equal(new Set(all).size, 75)
    assert(await button('Дальше').isDisabled())
    assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
    const target = cards.nth(11)
    await target.evaluate((el) => el.scrollIntoView({ block: 'center' }))
    const offset = () => p.locator('main.work').evaluate((e) => e.scrollTop)
    let selected = target
    if (!touch) {
      await hit(target)
      assert.equal(await target.getAttribute('aria-pressed'), 'true')
      selected = button('Открыть заявку')
      await selected.scrollIntoViewIfNeeded()
    }
    const before = await offset()
    assert(before > 100, tag + ' · недостаточная прокрутка ' + before)
    await hit(selected)
    await p.waitForURL(/#booking\/\d+$/)
    const card = p.url()
    await p
      .getByRole('heading', { name: /Архив Кадр/ })
      .first()
      .waitFor()
    const nextTheme = theme === 'light' ? 'dark' : 'light'
    // Compact headers below 381 px follow the system setting when the profile uses automatic theme.
    if (width <= 380) await p.emulateMedia({ colorScheme: nextTheme })
    else await hit('Сменить тему')
    await p.waitForFunction((t) => document.documentElement.dataset.theme === t, nextTheme)
    asks.length = 0
    await hit('Назад')
    await p.waitForURL(new RegExp('#' + view + '$'))
    assert.deepEqual(await expectPage(4, 15), all.slice(60))
    assert.equal(await field.inputValue(), 'Кадр')
    assert(
      asks.length > 0 &&
        asks.every(
          (q) => q.view === view && q.group === 'archive' && q.page === 3 && q.filters.query === 'Кадр',
        ),
    )
    if (!touch) assert.equal(await target.getAttribute('aria-pressed'), 'true')
    await p.waitForFunction(
      (top) => Math.abs(document.querySelector('main.work').scrollTop - top) < 2,
      before,
    )
    await p.waitForTimeout(325)
    const after = await offset()
    assert(Math.abs(before - after) < 2)
    await hit(selected)
    await p.waitForURL(card)
    await p
      .getByRole('heading', { name: /Архив Кадр/ })
      .first()
      .waitFor()
    await hit('Назад')
    await expectPage(4, 15)
    await field.fill('Полюс')
    if (view === 'search') {
      await hit('Найти')
      await hit('Показать архив · 1')
    }
    await p.getByText('Архив · 1', { exact: true }).first().waitFor()
    await p.waitForFunction((s) => document.querySelectorAll(s).length === 1, selector)
    assert.equal(await label(4).count(), 0)
    assert.match(await cards.first().innerText(), /Архив Полюс 0/)
    assert.deepEqual(errors, [])
    console.log(tag, '· 20 + 20 + 20 + 15 · тема, возврат, фильтр и позиция', before, after)
  } catch (e) {
    console.error(tag, p.url(), (await p.locator('main.work').innerText()).slice(0, 320), errors)
    throw e
  } finally {
    await browser.close()
  }
}
const child = spawn(resolve('.venv/bin/python'), ['-B', '-c', source], {
  stdio: ['ignore', 'pipe', 'inherit'],
})
const lines = createInterface({ input: child.stdout })
try {
  const origin = await Promise.race([
    once(lines, 'line').then((v) => v[0]),
    once(child, 'exit').then(() => {
      throw Error('Стенд не запустился')
    }),
  ])
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  for (const [engine, width, role, theme, view] of [
    [chromium, 1366, 'admin', 'dark', 'orders'],
    [webkit, 320, 'senior', 'light', 'orders'],
    [chromium, 390, 'admin', 'light', 'search'],
    [webkit, 1366, 'senior', 'dark', 'search'],
  ])
    await check(origin, engine, width, role, theme, view)
} finally {
  lines.close()
  if (child.exitCode === null) {
    child.kill('SIGTERM')
    await once(child, 'exit')
  }
}
