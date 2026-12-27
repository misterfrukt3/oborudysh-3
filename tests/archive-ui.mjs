/** Rebuild the client in memory. All API traffic goes to a disposable demo on loopback. */
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { build } from 'esbuild'
import { chromium, webkit } from 'playwright'

const memory = await build({
  entryPoints: ['web/main.tsx'],
  bundle: true,
  format: 'esm',
  target: 'es2022',
  jsx: 'automatic',
  outfile: 'tmp/archive-client.js',
  write: false,
  external: ['/art/*'],
  define: { __LOCAL_ART__: 'false', 'process.env.NODE_ENV': '"production"' },
})
const assets = new Map(memory.outputFiles.map((f) => ['/' + basename(f.path), Buffer.from(f.contents)]))
assets.set(
  '/',
  readFileSync('web/index.html', 'utf8')
    .replace('/main.tsx', '/archive-client.js')
    .replace('</head>', '<link rel="stylesheet" href="/archive-client.css"></head>'),
)

const source = `import asyncio, signal, tempfile
from pathlib import Path
from aiohttp import web
from app import http
from app.common import ROOT
from tools.benchmark_pilot import seed, NOW

async def run():
    with tempfile.TemporaryDirectory(dir=ROOT/"tmp",prefix="archive-ui-") as directory:
        app = http.create_app(Path(directory)/"demo.db",demo=True,clock=lambda:NOW,background=False)
        await app[http.STORE].call(seed,67,False)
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
    const errors = [],
      queries = []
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
      if (path === '/api/v3/planning' && req.postDataJSON()?.view === 'mine')
        queries.push(req.postDataJSON())
      return route.continue()
    })
    const button = (name) =>
      page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
    const hit = async (target) => {
      const element = typeof target === 'string' ? button(target) : target
      await element.scrollIntoViewIfNeeded()
      await page.waitForTimeout(475)
      if (width < 600) await element.tap()
      else await element.click()
    }
    const cards = page.locator('.my-grid .summary-card')
    const expectCount = async (count) => {
      await page.waitForFunction(
        (n) => document.querySelectorAll('.my-grid .summary-card').length === n,
        count,
      )
      assert.equal(new Set(await cards.locator('small:first-child').allTextContents()).size, count)
    }
    await page.goto(origin + '/?as=member#archive')
    await expectCount(20)
    await hit('Фильтры')
    const state = page.locator('.rent-filter select').nth(1)
    await state.selectOption('closed')
    const input = page.getByPlaceholder('Номер, оборудование или мероприятие')
    await input.fill('Архив')
    await expectCount(20)
    for (const n of [40, 60]) {
      await hit('Показать ещё')
      await expectCount(n)
    }
    const original = await cards.locator('b').allTextContents()
    const selected = cards.nth(54)
    await selected.evaluate((e) => e.scrollIntoView({ block: 'center' }))
    const offset = await page.locator('.work').evaluate((e) => e.scrollTop)
    await hit(selected)
    await page.getByRole('heading', { name: original[54], exact: true }).waitFor()
    queries.length = 0
    await hit('Назад')
    await expectCount(60)
    assert.deepEqual(await cards.locator('b').allTextContents(), original)
    assert.equal(await state.inputValue(), 'closed')
    assert.equal(await input.inputValue(), 'Архив')
    assert.deepEqual(
      queries.map((q) => q.cursor),
      [undefined, 142, 82],
    )
    assert(queries.every((q) => q.q === 'Архив' && q.state === 'closed' && q.history))
    await button('Показать ещё').waitFor()
    assert(offset > 1000)
    await page.waitForFunction((y) => Math.abs(document.querySelector('.work').scrollTop - y) < 2, offset)
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    )
    const after = await page.locator('.work').evaluate((e) => e.scrollTop)
    assert(Math.abs(after - offset) < 2)
    await hit('Показать ещё')
    await expectCount(67)
    assert.equal(await button('Показать ещё').count(), 0)
    await input.fill('ПОЛЮС')
    await expectCount(1)
    assert.match(await cards.first().innerText(), /Архив Полюс 0/)
    await input.fill('Архив')
    await expectCount(20)
    await button('Показать ещё').waitFor()
    assert.equal(await cards.count(), 20)
    assert.deepEqual(errors, [])
    console.log(engine.name(), width, '20 → 40 → 60 → карточка → 60 → 67 → 1 → 20', { offset, after })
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
  await check(origin, chromium, 390, 'light')
  await check(origin, webkit, 320, 'dark')
  await check(origin, chromium, 1280, 'dark')
} finally {
  lines.close()
  if (child.exitCode === null) {
    child.kill('SIGTERM')
    await once(child, 'exit')
  }
}
