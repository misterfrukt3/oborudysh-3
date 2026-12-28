/** После сборки запускается из «Основа». Только тестовый HTTP loopback и временная БД. */
import { chromium, webkit } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'
import { repeatCommand } from './repeat-command.mjs'

const root = resolve('tmp/work-screens')
mkdirSync(root, { recursive: true })
assert(existsSync(resolve('dist-pilot/index.html')), 'Сначала выполни npm run build.')
const bootstrap = `
from app import http,auth
from app.common import ROOT,packed
from aiohttp import web
import tempfile,asyncio,signal
from pathlib import Path
from datetime import datetime,UTC

now=int(datetime(2027,1,5,11,tzinfo=UTC).timestamp())
async def main():
    with tempfile.TemporaryDirectory(dir=ROOT/'tmp',prefix='work-ui-') as folder:
        app=http.create_app(Path(folder)/'check.sqlite',demo=True,clock=lambda:now,background=False)
        def seed(c):
            def uid(key):
                return c.one("SELECT id FROM users WHERE telegram_id=?",auth.ACTORS[key]["id"])[0]
            c.sql("UPDATE models SET guide='Проверь уровень заряда' WHERE id=3")
            c.sql("UPDATE units SET place=CASE WHEN id=6 THEN 'Шкаф 5' ELSE 'Полка 2' END WHERE model_id=3")
            for i,kind in enumerate(('equipment','626','628'),1):
                c.sql("""INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,title,org,
                        curator,opener,receiver,approved_by,approved_at,data) VALUES(?,?,?,?,?,?,'approved',?,?,
                        'Репортаж в главном корпусе','СО',?,?,?,?,?,?)""",
                    i,uid('member'),kind,now-300,now+7200,packed({'3':2} if i==1 else {}),
                    now-600,now-600,uid('admin'),uid('admin'),uid('admin') if i==1 else uid('tech'),
                    uid('senior'),now-500,packed({'needs':['Белый фон']} if i!=1 else {}))
        await app[http.STORE].call(seed)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0)
        await site.start()
        stop=asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)
        print(f"http://127.0.0.1:{runner.addresses[0][1]}",flush=True)
        try:
            await stop.wait()
        finally:
            await runner.cleanup()
asyncio.run(main())
`
const start = async () => {
  const p = spawn(resolve('.venv/bin/python'), ['-B', '-c', bootstrap], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const rl = createInterface({ input: p.stdout })
  const url = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(p, 'exit').then(() => {
      throw Error('Стенд не запущен')
    }),
  ])
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
  return {
    url,
    stop: async () => {
      if (p.exitCode === null) {
        p.kill('SIGTERM')
        await once(p, 'exit')
      }
    },
  }
}
const run = async (engine, browser, width, theme) => {
  const server = await start()
  const errors = [],
    prefix = [engine, width, theme].join('-')
  const page = await browser.newPage({
    viewport: { width, height: width < 600 ? 760 : 850 },
    colorScheme: theme,
    isMobile: width < 600,
    hasTouch: width < 600,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(25000)
  page.on('pageerror', (e) => errors.push(e.message))
  let offline = false,
    failedUploads = 0,
    recoveredUploads = 0,
    uploadKey = '',
    missesAfterReload = 0
  page.on('response', (r) => {
    const path = new URL(r.url()).pathname
    // After losing an upload before commit a 404 for this precise receipt is expected,
    // both before reloading and when explicitly resuming the same photo.
    if (
      r.status() === 404 &&
      uploadKey &&
      !recoveredUploads &&
      path === '/api/v3/operations/' + uploadKey
    ) {
      if (!offline) missesAfterReload++
      return
    }
    if (r.status() >= 400) errors.push([r.status(), path.replace(/operations\/.+$/, 'operations')])
  })
  await page.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === server.url) return r.continue()
    errors.push('Внешняя сеть')
    return r.abort()
  })
  const open = async (actor, route) => {
    await page.goto(server.url + '/?as=' + actor + '#' + route)
    await page.locator('.wk').waitFor()
  }
  const btn = (name) => page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
  const click = async (name) => {
    const el = typeof name === 'string' ? btn(name) : name
    await el.waitFor()
    await el.scrollIntoViewIfNeeded()
    // В общей оболочке после навигации и соседних нажатий есть защита от дубля.
    await page.waitForTimeout(455)
    if (width < 600) await el.tap()
    else await el.click()
  }
  const check = async (label) => {
    await page.evaluate(() => document.fonts.ready)
    const bad = await page
      .locator('.wk,.wk-line,.wk .panel,.wk .stack,.wk .subcard,.wk-sticky,.wk-photos')
      .evaluateAll((nodes) =>
        nodes
          .filter((n) => n.clientWidth > 0 && n.scrollWidth > n.clientWidth + 2)
          .map((n) => n.className + ' ' + n.scrollWidth + '/' + n.clientWidth),
      )
    assert.deepEqual(bad, [], label)
    assert.deepEqual(errors, [])
    await page.screenshot({ path: resolve(root, prefix + '-' + label + '.png') })
  }
  const upload = async (interrupt = false) => {
    assert.equal(await page.getByText('Добавить учебный снимок', { exact: true }).count(), 0)
    const picture = await page.evaluate(() => {
      const c = document.createElement('canvas')
      c.width = 128
      c.height = 100
      const ctx = c.getContext('2d')
      ctx.fillStyle = '#5945ac'
      ctx.fillRect(0, 0, 128, 100)
      ctx.fillStyle = 'white'
      ctx.fillRect(28, 16, 42, 37)
      return c.toDataURL('image/png').split(',')[1]
    })
    await page
      .locator('.wk-photos input[type=file][multiple]')
      .first()
      .setInputFiles({ name: 'sample.png', mimeType: 'image/png', buffer: Buffer.from(picture, 'base64') })
    if (interrupt) {
      await btn('Продолжить отправку').waitFor()
      return
    }
    await page.locator('.wk-frame img').first().waitFor()
  }
  try {
    await page.goto(server.url + '/?as=admin#booking/1')
    await click('Собрать комплект и выдать')
    await page.locator('.wk').waitFor()
    await click(page.getByText('Собрать комплект', { exact: true }))
    await page.getByText('Шкаф 5', { exact: true }).waitFor()
    await page.getByText('Полка 2', { exact: true }).waitFor()
    await check('assembly')
    await click('Сверить и выдать')
    const rows = page.locator('.wk-line')
    assert(await btn('Выдать').isDisabled())
    await click(rows.nth(0).getByRole('button', { name: '№1', exact: true }))
    await click(rows.nth(1).getByRole('button', { name: '№2', exact: true }))
    await check('issue')
    const reloaded = Promise.withResolvers()
    const path = server.url + '/api/v3/work/1'
    const slowRead = async (r) => {
      if (r.request().method() === 'GET') await reloaded.promise
      await r.fallback()
    }
    await page.route(path, slowRead)
    await page.evaluate(() => {
      const observer = new MutationObserver(() => {
        if (document.querySelector('.wk-check')) {
          window.issuedAt = performance.now()
          observer.disconnect()
        }
      })
      observer.observe(document.body, { subtree: true, childList: true })
      window.addEventListener(
        'pointerdown',
        () => {
          window.pressedAt = performance.now()
        },
        true,
      )
    })
    const repeat = (caption, result) =>
      repeatCommand(
        page,
        btn(caption),
        'work/1',
        async () => {
          if (caption === 'Выдать') {
            // The write has succeeded. The old version must disappear while the card reloads.
            try {
              await page.getByText('Комплект выдан', { exact: true }).waitFor()
              await page.locator('.loading').waitFor()
              assert.equal(await btn('Сверить и выдать').count(), 0)
              assert.equal(await btn('Выдать').count(), 0)
            } finally {
              reloaded.resolve()
            }
            await page.waitForFunction(() => window.issuedAt > 0)
            assert.equal(await page.getByText(result, { exact: true }).count(), 1)
          } else {
            await page.getByText(result, { exact: true }).first().waitFor()
          }
        },
        { after: true, delay: 650, hold: caption === 'Выдать' && width >= 600 ? 500 : 0 },
      )
    try {
      await repeat('Выдать', 'Сейчас на руках')
    } finally {
      reloaded.resolve()
      await page.unroute(path, slowRead)
    }
    const elapsed = await page.evaluate(() => window.pressedAt - window.issuedAt)
    assert(elapsed >= 0 && elapsed < 420, 'Начало повтора через ' + Math.round(elapsed) + ' мс')
    assert.equal(
      await page.getByRole('heading', { name: 'Заменить вещь' }).count(),
      0,
      'Повтор после медленной выдачи не должен открыть обмен',
    )
    assert.equal(await page.getByRole('heading', { name: 'Сейчас на руках' }).count(), 1)
    assert.deepEqual(
      await page
        .locator('.wk-check')
        .evaluateAll((list) => list.map((x) => x.getAttribute('aria-pressed'))),
      ['false', 'false'],
    )
    await click(page.locator('.wk-check').first())
    assert(await btn('Принять часть').isDisabled())
    await upload()
    await check('partial')
    await repeat('Принять часть', '1 шт.')
    assert.deepEqual(
      await page
        .locator('.wk-check')
        .evaluateAll((list) => list.map((x) => x.getAttribute('aria-pressed'))),
      ['false'],
    )
    await click(page.getByText('Разрешить самостоятельную сдачу', { exact: true }))
    await click('Разрешить одну сдачу')
    await btn('Отозвать разрешение').waitFor()
    await open('member', 'work/1')
    await click(page.getByText('Как пользоваться', { exact: true }))
    await page.getByText('Проверь уровень заряда', { exact: true }).waitFor()
    assert.equal(await page.getByText('Шкаф 5', { exact: true }).count(), 0)
    const photoPath = server.url + '/api/v3/work/1/photos'
    await page.route(photoPath, (r) => {
      const current = r.request().headers()['idempotency-key']
      if (!uploadKey) uploadKey = current
      if (!current || current !== uploadKey) errors.push('Неверный ключ возобновления фото')
      if (offline) {
        failedUploads++
        return r.abort('failed')
      }
      recoveredUploads++
      return r.continue()
    })
    offline = true
    await upload(true)
    assert.ok(failedUploads > 0)
    await page.locator('.wk textarea').first().fill('Комплект на стойке')
    await page.reload()
    offline = false
    await btn('Продолжить отправку').waitFor()
    await btn('Продолжить отправку').scrollIntoViewIfNeeded()
    await check('resume')
    await click('Продолжить отправку')
    await page.locator('.wk-frame img').waitFor()
    await page.reload()
    await page.locator('.wk-frame img').waitFor()
    assert.equal(await page.locator('.wk textarea').first().inputValue(), 'Комплект на стойке')
    assert.equal(missesAfterReload, 1)
    assert.equal(recoveredUploads, 1)
    await click('Отправить на проверку')
    await page.getByText('Фото от автора', { exact: true }).waitFor()
    await open('admin', 'work/1')
    await click(page.locator('.wk-check').first())
    await repeat('Принять комплект', 'Проверка завершена. Бронь закрыта.')
    await check('closed')
    await click('К брони')
    await page.waitForURL(/#booking\/1$/)
    await page.locator('.wk').waitFor({ state: 'detached' })
    await open('tech', 'work/2')
    await page.getByRole('heading', { name: 'Студия 626 №1', exact: true }).waitFor()
    assert.equal(await btn('Подтвердить приём').count(), 0)
    await open('member', 'work/2')
    await upload()
    await click('Отправить на проверку')
    await page.getByText('Фото от автора', { exact: true }).waitFor()
    await open('tech', 'work/2')
    await click('Сообщить о проблеме')
    await page.getByLabel('Что будет доступно дальше').selectOption('feature')
    await page.getByLabel('Какая услуга недоступна').selectOption('Белый фон')
    await page.getByPlaceholder('Укажи детали').fill('Нужна проверка крепления')
    await check('studio')
    await click('Передать старшему')
    await btn('Случай №1').waitFor()
    await open('senior', 'problems')
    await click(page.locator('.wk-case').filter({ hasText: 'Студия 626 №1' }))
    await btn('Передача · Студия 626 №1').waitFor()
    await page.getByLabel('Результат', { exact: false }).selectOption('clear')
    await page.getByPlaceholder('Укажи основание').fill('Проверили вместе')
    await check('problem')
    await click('Записать решение')
    await btn('Открыть случай заново').waitFor()
    await click('Передача · Студия 626 №1')
    await page.waitForURL(/#work\/2$/)
    await open('member', 'work/3')
    await page.getByRole('heading', { name: 'Студия 628 №1', exact: true }).waitFor()
    await open('member', 'work/2')
    await check('room-closed')
    assert.equal(await page.locator('.wk-log').count(), 0)
    assert.deepEqual(errors, [])
    console.log(prefix, 'OK · выдача, часть, разрешение, восстановление, приём, студия и решение')
  } catch (e) {
    console.error(prefix, errors, (await page.locator('body').innerText()).slice(-800))
    await page.screenshot({ path: resolve(root, prefix + '-failed.png') })
    throw e
  } finally {
    await page.close()
    await server.stop()
  }
}
for (const [name, engine] of [
  ['chromium', chromium],
  ['webkit', webkit],
]) {
  if (process.env.WORK_ENGINE && process.env.WORK_ENGINE !== name) continue
  const browser = await engine.launch({ headless: true })
  try {
    for (const [width, theme] of [
      [320, 'light'],
      [1024, 'dark'],
    ]) {
      if (!process.env.WORK_WIDTH || String(width) === process.env.WORK_WIDTH)
        await run(name, browser, width, theme)
    }
  } finally {
    await browser.close()
  }
}
