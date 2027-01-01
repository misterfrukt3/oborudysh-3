/** Local motion of the real checklist, attachments, task filters and subscriptions.
 * Run with node tests/work-motion-ui.mjs after building an isolated test copy. */
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { resolve } from 'node:path'
import { mkdirSync } from 'node:fs'
import { chromium, webkit } from 'playwright'

const fixture = `
import asyncio,signal,tempfile
from pathlib import Path
from aiohttp import web
from app import http
from app.common import ROOT,fixture,packed,timestamp

now=timestamp("2027-01-21T14:00:00+03:00")
def seed(c):
    def who(role):
        return c.one("SELECT id FROM users WHERE telegram_id=?",fixture("actors")[role]["id"])[0]
    for i,kind in enumerate(("equipment","626","628"),1):
        c.sql("""INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,
            title,org,curator,opener,receiver,approved_by,approved_at)
            VALUES(?,?,?,?,?,?,'approved',?,?,'Репортаж','СО',?,?,?,?,?)""",
            i,who("member"),kind,now-300,now+7200,packed({"3":2} if i==1 else {}),
            now-600,now-600,who("admin"),who("admin"),who("admin"),who("senior"),now-500)
async def run():
    with tempfile.TemporaryDirectory(dir=ROOT/'tmp',prefix='work-motion-') as tmp:
        app=http.create_app(Path(tmp)/'demo.db',demo=True,clock=lambda:now,background=False)
        await app[http.STORE].call(seed)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        site=web.TCPSite(runner,"127.0.0.1",0)
        await site.start()
        stop=asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)
        print(f"http://127.0.0.1:{runner.addresses[0][1]}", flush=True)
        try:
            await stop.wait()
        finally:
            await runner.cleanup()
asyncio.run(run())
`

const out = resolve('tmp/work-motion')
mkdirSync(out, { recursive: true })
async function run(engine, name, width) {
  const child = spawn(resolve('.venv/bin/python'), ['-B', '-c', fixture], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  let browser
  try {
    const rl = createInterface({ input: child.stdout })
    const [url] = await Promise.race([once(rl, 'line'), once(child, 'exit')])
    assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
    browser = await engine.launch()
    const mobile = width < 600
    const page = await browser.newPage({
      viewport: { width, height: mobile ? 844 : 900 },
      isMobile: mobile,
      hasTouch: mobile,
      serviceWorkers: 'block',
      reducedMotion: 'no-preference',
      colorScheme: 'dark',
    })
    page.setDefaultTimeout(7500)
    const errors = []
    let issued = 0
    page.on('pageerror', (e) => errors.push(e.message))
    await page.route('**/*', (route) => {
      const req = route.request()
      if (new URL(req.url()).origin !== url) {
        errors.push('Внешний запрос')
        return route.abort()
      }
      if (
        req.method() === 'POST' &&
        req.url() === url + '/api/v3/work/1' &&
        req.postDataJSON().action === 'issue'
      )
        issued++
      return route.continue()
    })
    await page.addInitScript(() => {
      window.motion = []
      document.addEventListener(
        'animationstart',
        (e) => {
          if (/^(wk|task)-/.test(e.animationName))
            window.motion.push([
              e.animationName,
              e.target.getAttribute('class'),
              e.target.parentElement?.getAttribute('class'),
            ])
        },
        true,
      )
    })
    const go = (actor, route) => page.goto(url + '/?as=' + actor + '#' + route)
    const button = (label, scope = page) =>
      scope.getByRole('button', { name: label, exact: true }).filter({ visible: true }).first()
    const click = async (target) => {
      const item = typeof target === 'string' ? button(target) : target
      await item.waitFor()
      await item.scrollIntoViewIfNeeded()
      // The app intentionally ignores rapid repeated taps at the same location.
      await page.waitForTimeout(455)
      if (mobile) await item.tap()
      else await item.click()
    }
    const seen = (animation, at) =>
      page.waitForFunction(
        ([effect, token]) =>
          window.motion.some(([id, el, parent]) => id === effect && (el + ' ' + parent).includes(token)),
        [animation, at],
      )
    const glide = async (target, selector) => {
      await target.waitFor()
      const [observed] = await Promise.all([
        page.waitForFunction(
          (scope) => {
            const group = document.querySelector(scope)
            if (
              !group ||
              !document.getAnimations().some((a) => a.id === 'ob-glide' && group.contains(a.effect?.target))
            )
              return false
            if (scope === '.tp-quick') {
              return Array.from(group.querySelectorAll('.tp-value'), (el) => el.textContent)
            }
            if (scope !== '.tp-tabs') return true
            // The moving fill clips two stationary captions. Neither label may
            // shift or shrink when the narrower day tab becomes active.
            const labels = group.querySelectorAll('.ob-ink')
            return Array.from(group.querySelectorAll('button'), (button, i) => {
              const rect = button.getBoundingClientRect()
              const mask = labels[i]?.getBoundingClientRect()
              return !!mask && Math.abs(rect.left - mask.left) < 1 && Math.abs(rect.width - mask.width) < 1
            })
          },
          selector,
          { timeout: 3500 },
        ),
        click(target),
      ])
      if (selector === '.tp-tabs')
        assert.deepEqual(await observed.jsonValue(), [true, true], 'Подписи плана')
      if (selector === '.tp-quick')
        assert.deepEqual(await observed.jsonValue(), ['6', '6', '0'], 'Счётчики задач')
      await page.locator(selector + ' .ob-glider').waitFor({ state: 'detached' })
    }
    const shot = async (label) => {
      await page.evaluate(() => document.fonts.ready)
      const overflow = await page
        .locator('main,.wk,.wk-sheet,.wk-line,.wk-pack,.task-screen,.task-type')
        .evaluateAll((nodes) =>
          nodes.filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 3).map((n) => n.className),
        )
      assert.deepEqual(overflow, [], label)
      await page.screenshot({ path: resolve(out, name + '-' + label + '.png') })
    }
    await go('member', 'board')
    await click('Сообщить, когда кто-нибудь освободится')
    await seen('task-mark', 'task-confirmed')
    await click('Отменить')
    await button('Сообщить, когда кто-нибудь освободится').waitFor()
    await go('admin', 'orders')
    const types = page.locator('.task-type')
    for (const [label, total] of [
      ['Техника', 1],
      ['626', 1],
      ['628', 1],
      ['Все', 3],
    ]) {
      await glide(button(label, types), '.task-type')
      await page.getByText('Активные · ' + total, { exact: true }).waitFor()
      assert.equal(await types.locator('[aria-pressed=true]').innerText(), label)
    }
    await seen('task-list-in', mobile ? 'task-orders-mobile' : 'task-register')
    await shot('orders')
    await go('admin', 'day')
    await glide(button('Неделя'), '.tp-tabs')
    await page.locator(width < 1000 ? '.task-week-mobile' : '.task-week-grid').waitFor()
    await glide(button('День'), '.tp-tabs')
    await glide(page.locator('.tp-quick button').nth(1), '.tp-quick')
    await page.locator('.tp-quick button[aria-pressed=true]').filter({ hasText: 'Мои' }).waitFor()
    await page.locator('.tp-agenda').waitFor()
    await seen('task-list-in', 'tp-agenda')
    await click(page.locator('.tp-strip button').nth(4))
    await page.locator('.tp-agenda .task-empty').waitFor()
    await click('Сегодня')
    await page.locator('.tp-agenda .tp-visit').first().waitFor()
    await shot('plan')
    await go('admin', 'work/1')
    await click(page.locator('.wk-assembly summary'))
    const packs = page.locator('.wk-pack')
    await click(packs.first())
    await click(packs.last())
    await click(packs.first())
    await seen('wk-in', 'wk-box')
    assert.equal(await page.locator('.wk-tally').innerText(), 'Собрано 1 из 2')
    await shot('collect')
    await page.reload()
    await click(page.locator('.wk-assembly summary'))
    assert.equal(await packs.last().getAttribute('aria-pressed'), 'true')
    await click('Сверить и выдать')
    const rows = page.locator('.wk-issue .wk-line')
    assert.equal(await rows.locator('[aria-pressed=true]').count(), 0)
    const first = rows.first()
    await click(button('Все номера', first))
    await seen('wk-in', 'wk-revealed')
    assert((await button('№4', first).boundingBox()).y > (await button('№1', first).boundingBox()).y)
    await click(button('№4', first))
    await click(button('Свернуть номера', first))
    assert.equal(await button('№4', first).getAttribute('aria-pressed'), 'true')
    await click(button('№4', first))
    const numberWidth = () => button('№1', first).evaluate((el) => el.offsetWidth)
    const unselected = await numberWidth()
    await click(button('№1', first))
    await seen('wk-in', 'wk-choice-mark')
    assert.equal(await numberWidth(), unselected, 'Отметка не двигает соседний номер')
    await click(button('№2', first))
    assert.equal(await first.locator('.wk-numbers [aria-pressed=true]').count(), 1)
    await click(button('№2', first))
    assert.equal(await first.locator('.wk-numbers [aria-pressed=true]').count(), 0)
    await click(button('№1', first))
    await click(button('№2', rows.last()))
    await click(page.locator('.wk-note summary'))
    await seen('wk-in', 'wk-note')
    const note = page.getByLabel('Заметка о выдаче')
    await note.fill('Проверено')
    await click(page.locator('.wk-note summary'))
    await click(page.locator('.wk-add summary'))
    await seen('wk-in', 'wk-picker')
    await click(page.locator('.wk-add summary'))
    assert.equal(await note.inputValue(), 'Проверено')
    assert.equal(await rows.locator('[aria-pressed=true]').count(), 2)
    await shot('issue')
    await click('Выдать')
    await page.locator('.wk-check').first().waitFor()
    await seen('wk-in', 'wk-confirm')
    assert.equal(issued, 1)
    assert.equal(
      await page.evaluate(
        () => window.motion.filter(([id, el]) => id === 'wk-in' && el === 'wk-confirm').length,
      ),
      1,
    )
    await click(page.locator('.wk-check').first())
    assert.equal(await page.locator('.wk-total').innerText(), 'К приёму 1 из 2')
    await click(page.locator('.wk-inspect').last())
    await seen('wk-in', 'wk-inspection')
    await click(page.locator('.wk-inspect').last())
    const upload = async () => {
      const img = await page.evaluate(() => {
        const canvas = document.createElement('canvas')
        canvas.getContext('2d').fillRect(5, 10, 50, 80)
        return canvas.toDataURL('image/png').split(',')[1]
      })
      await page
        .locator('.wk-photos input[multiple]')
        .first()
        .setInputFiles({ name: 'check.png', mimeType: 'image/png', buffer: Buffer.from(img, 'base64') })
      await seen('wk-photo-in', 'wk-frame')
      await click(page.locator('.wk-frame .wk-thumb').first())
      await page.locator('.wk-viewer[open]').waitFor()
      await click('Закрыть')
      await click('Убрать снимок 1')
      await page.locator('.wk-frame').waitFor({ state: 'hidden' })
    }
    await upload()
    assert.equal(await page.locator('.wk-total').innerText(), 'К приёму 1 из 2')
    await shot('receive')
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.evaluate(() => {
      window.motion = []
    })
    await click(page.locator('.wk-check').last())
    await click(page.locator('.wk-inspect').last())
    await page.waitForTimeout(320)
    assert.equal(await page.locator('.wk-total').innerText(), 'К приёму 2 из 2')
    assert.deepEqual(await page.evaluate(() => window.motion), [])
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await go('member', 'work/2')
    await upload()
    assert.deepEqual(errors, [])
    console.log(
      name,
      width,
      '· уведомление, фильтры, план, сборка, номера, выдача, приём, фото техники и студии, reduced motion · OK',
    )
  } finally {
    await browser?.close()
    if (child.exitCode === null) {
      child.kill('SIGTERM')
      await once(child, 'exit')
    }
  }
}
for (const [engine, name, width] of [
  [chromium, 'chromium', 1360],
  [webkit, 'webkit', 390],
])
  await run(engine, name, width)
