/** После сборки запускается из «Основа». Только тестовый HTTP loopback и временная БД. */
import { chromium, webkit } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const root = resolve('tmp/work-handoff-screens')
mkdirSync(root, { recursive: true })
assert(existsSync(resolve('dist-pilot/index.html')), 'Сначала выполни npm run build.')
const bootstrap = `
from app import http,auth,work
from app.common import ROOT,packed,iso
from aiohttp import web
import tempfile,asyncio,signal,json
from pathlib import Path
from datetime import datetime,UTC

now=int(datetime(2027,1,5,11,tzinfo=UTC).timestamp())
async def main():
    with tempfile.TemporaryDirectory(dir=ROOT/'tmp',prefix='work-handoff-') as folder:
        app=http.create_app(Path(folder)/'check.sqlite',demo=True,clock=lambda:now,background=False)
        def seed(c):
            def uid(key):
                return c.one("SELECT id FROM users WHERE telegram_id=?",auth.ACTORS[key]["id"])[0]
            c.sql("UPDATE models SET guide='Проверь уровень заряда' WHERE id=3")
            c.sql("UPDATE units SET place=CASE WHEN id=6 THEN 'Шкаф 5' ELSE 'Полка 2' END WHERE model_id=3")
            for i,(kind,offset) in enumerate((('equipment',0),('626',0),('628',86400),('628',172800)),1):
                c.sql("""INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,title,org,
                        curator,opener,receiver,approved_by,approved_at,data) VALUES(?,?,?,?,?,?,'approved',?,?,
                        ?,'СО',?,?,?,?,?,?)""",
                    i,uid('member'),kind,now+offset-300,now+offset+7200,packed({'3':1} if i==1 else {}),
                    now-600,now-600,'Учебный репортаж '+str(i),uid('admin'),uid('admin'),uid('admin'),
                    uid('senior'),now-500,packed({'needs':['Белый фон']} if i!=1 else {}))
            c.signed_in(uid('admin'))
            work.command(c,'POST',['1'],{'action':'issue','version':1,'units':[{'id':6,'model':3,'number':1}]})
            work.command(c,'POST',['1'],{'action':'permit','version':2,'place':'Стойка','until':iso(now+3600)})
            return {k:uid(k) for k in ('member','admin','tech')}
        actors=await app[http.STORE].call(seed)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0)
        await site.start()
        stop=asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)
        print(json.dumps({"url":f"http://127.0.0.1:{runner.addresses[0][1]}","actors":actors}),flush=True)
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
  const startup = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(p, 'exit').then(() => {
      throw Error('Стенд не запущен')
    }),
  ])
  const { url, actors } = JSON.parse(startup)
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
  return {
    url,
    actors,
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
  const pages = []
  const create = async () => {
    const p = await browser.newPage({
      viewport: { width, height: width < 600 ? 740 : 890 },
      isMobile: width < 600,
      hasTouch: width < 600,
      colorScheme: theme,
      serviceWorkers: 'block',
      reducedMotion: 'reduce',
    })
    pages.push(p)
    p.setDefaultTimeout(25000)
    p.on('pageerror', (e) => errors.push(e.message))
    await p.route('**/*', (r) => {
      if (new URL(r.request().url()).origin === server.url) return r.continue()
      errors.push('Внешняя сеть')
      return r.abort()
    })
    p.on('response', (r) => {
      const path = new URL(r.url()).pathname
      if (r.status() >= 400 && !(p === former && r.status() === 404 && path.endsWith('/work/1')))
        errors.push([r.status(), path])
    })
    return p
  }
  let former
  const page = await create()
  const open = (actor, route, p = page) => p.goto(server.url + '/?as=' + actor + '#' + route)
  const button = (name, ctx = page) =>
    ctx
      .getByRole('button', { name, exact: typeof name === 'string' })
      .filter({ visible: true })
      .first()
  const dialog = page.getByRole('dialog')
  const click = async (target) => {
    const el = typeof target === 'string' ? button(target) : target
    await el.waitFor()
    await el.scrollIntoViewIfNeeded()
    await page.waitForTimeout(455)
    if (width < 600) await el.tap()
    else await el.click()
  }
  const check = async (name) => {
    await page.evaluate(() => document.fonts.ready)
    assert.deepEqual(errors, [])
    const bad = await page
      .locator('dialog, dialog form, .subcard, .panel, .detail, .field, .dialog-actions, button')
      .evaluateAll((nodes) =>
        nodes
          .filter((n) => n.clientWidth > 0 && n.scrollWidth > n.clientWidth + 3)
          .map(
            (n) =>
              n.className + ' ' + n.scrollWidth + '/' + n.clientWidth + ' ' + n.textContent.slice(0, 40),
          ),
      )
    assert.deepEqual(bad, [], name)
    await page.screenshot({ path: resolve(root, prefix + '-' + name + '.png') })
  }
  const save = async (name) => {
    const response = page.waitForResponse(
      (r) => r.request().method() === 'POST' && /\/people\/\d+\/actions$/.test(r.url()),
    )
    await click(button(name, dialog))
    assert.equal((await response).status(), 200)
    await dialog.waitFor({ state: 'hidden' })
  }
  const changeRights = async (user, urgent = false) => {
    await open('senior', 'people/' + server.actors[user])
    await click('Изменить административные права')
    await dialog.getByLabel('Полномочия').selectOption('none')
    if (urgent) {
      await click(dialog.getByText('Срочно снять права и вернуть дела в очередь', { exact: true }))
      assert.ok(await dialog.getByRole('checkbox', { name: /Срочно снять права/ }).isChecked())
      assert.equal(await dialog.getByLabel('Передать все задачи').count(), 0)
    } else {
      await dialog.getByLabel('Передать все задачи').selectOption(String(server.actors.tech))
      const choices = await dialog
        .locator('select[aria-label^="Передать ·"]')
        .evaluateAll((nodes) => nodes.map((el) => el.value))
      assert.ok(choices.length > 2 && choices.every((v) => Number(v) === server.actors.tech))
    }
    await dialog.getByText('Передача задач', { exact: true }).scrollIntoViewIfNeeded()
    await check(urgent ? 'urgent' : 'transfer')
    await dialog.locator('textarea').fill('Учебная передача смены')
    await save('Сохранить права')
    await button('Отметить проверку').waitFor()
    await check(urgent ? 'urgent-check' : 'channel-check')
    await click('Отметить проверку')
    await button('Отметить проверку').waitFor({ state: 'hidden' })
  }
  const upload = async () => {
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
    await page.locator('.wk-frame img').first().waitFor()
    await click('Отправить на проверку')
    await page.getByText('Фото от автора', { exact: true }).waitFor()
  }
  try {
    former = await create()
    await open('admin', 'work/1', former)
    await button('Отозвать разрешение', former).waitFor()
    await changeRights('admin')
    await former.bringToFront()
    await button('Отозвать разрешение', former).waitFor({ state: 'hidden' })
    assert.equal(await former.locator('.wk-check').count(), 0)
    await open('tech', 'work/1')
    await button('Отозвать разрешение').waitFor()
    await button('Выдать ещё').waitFor()
    await check('new-receiver')
    await open('senior', 'people/' + server.actors.member)
    await click('Ограничить доступ')
    await click(button('Аккаунт', dialog))
    await dialog.locator('#field-until').selectOption('none')
    await dialog.getByText(/На руках · .*№1/).waitFor()
    assert.equal(await dialog.getByRole('checkbox', { name: /Отменить · Студия 628 №/ }).count(), 2)
    assert.equal(await dialog.getByRole('checkbox', { checked: true }).count(), 0)
    await click(dialog.getByText('Отменить · Студия 628 №2', { exact: true }))
    const selected = await dialog.getByRole('checkbox', { name: 'Отменить · Студия 628 №2' }).isChecked()
    assert.ok(selected, 'Подпись флажка должна включать отмену второй брони 628')
    assert.equal(
      await dialog.getByRole('checkbox', { name: 'Отменить · Студия 628 №1' }).isChecked(),
      false,
    )
    await dialog
      .getByText('После сохранения отменятся выбранные брони. Студия 628 №2.', { exact: true })
      .waitFor()
    await check('selective-cancel')
    await dialog.locator('textarea').fill('Учебная проверка блокировки')
    await save('Ограничить доступ')
    await open('member', 'home')
    await page.getByRole('heading', { name: 'Доступ ограничен', exact: true }).waitFor()
    await button(/Сдать · Студия 626 №1/).waitFor()
    assert.equal(await page.getByRole('button', { name: /Сдать · / }).count(), 2)
    await check('locked')
    await click(button(/Сдать · Техника №1/))
    await page.waitForURL(/#work\/1$/)
    await page.getByText('Самостоятельная сдача', { exact: true }).waitFor()
    await upload()
    await open('member', 'home')
    await click(button(/Сдать · Студия 626 №1/))
    await page.waitForURL(/#work\/2$/)
    await page.getByText('Завершить съёмку', { exact: true }).waitFor()
    await upload()
    await check('locked-studio')
    for (const [id, status] of [
      [3, 'approved'],
      [4, 'cancelled'],
    ]) {
      const loaded = page.waitForResponse((r) => r.url().endsWith('/api/v3/rental/booking/' + id))
      await open('senior', 'booking/' + id)
      const current = await (await loaded).json()
      assert.equal(current.status, status)
    }
    await changeRights('tech', true)
    assert.deepEqual(errors, [])
    console.log(
      prefix,
      'OK · передача, отзыв на открытом экране, каналы, выборочная отмена и сдачи при блокировке',
    )
  } catch (e) {
    console.error(prefix, errors, (await page.locator('body').innerText()).slice(-800))
    await page.screenshot({ path: resolve(root, prefix + '-failed.png') })
    throw e
  } finally {
    await Promise.all(pages.map((p) => p.close()))
    await server.stop()
  }
}
for (const [name, engine] of [
  ['chromium', chromium],
  ['webkit', webkit],
]) {
  if (process.env.HANDOFF_ENGINE && process.env.HANDOFF_ENGINE !== name) continue
  const browser = await engine.launch({ headless: true })
  try {
    for (const [width, theme] of [
      [320, 'dark'],
      [1366, 'light'],
    ]) {
      if (!process.env.HANDOFF_WIDTH || String(width) === process.env.HANDOFF_WIDTH)
        await run(name, browser, width, theme)
    }
  } finally {
    await browser.close()
  }
}
