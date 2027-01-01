/** Disposable DEMO on IPv4 loopback. TASKS_IN_MEMORY=1 transpiles from sources without touching the common build. */
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { once } from 'node:events'
import { resolve, join } from 'node:path'
import { readFileSync, mkdirSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'
import { build } from 'esbuild'

const output = resolve('tmp/tasks-screens', process.env.TASKS_IN_MEMORY === '1' ? 'sources' : 'bundle')
mkdirSync(output, { recursive: true })
const isolated = process.env.TASKS_IN_MEMORY === '1'
const local = new Map()
if (isolated) {
  const memory = await build({
    entryPoints: ['web/main.tsx'],
    bundle: true,
    format: 'esm',
    target: 'es2022',
    jsx: 'automatic',
    outfile: 'tmp/tasks-client.js',
    write: false,
    external: ['/art/*'],
    define: { __LOCAL_ART__: 'false', 'process.env.NODE_ENV': '"production"' },
  })
  for (const file of memory.outputFiles) local.set('/' + file.path.split('/').at(-1), file.contents)
  local.set(
    '/',
    readFileSync('web/index.html', 'utf8')
      .replace('/main.tsx', '/tasks-client.js')
      .replace('</head>', '<link rel="stylesheet" href="/tasks-client.css"></head>'),
  )
}
async function start() {
  const child = spawn(
    resolve('.venv/bin/python'),
    [
      '-B',
      '-c',
      `import asyncio, json, signal, tempfile
from pathlib import Path
from aiohttp import web
from app import http
from app.common import ROOT,fixture,packed,timestamp

now=timestamp("2027-01-21T14:00:00+03:00")
def seed(c):
    def who(alias):
        return c.one("SELECT id FROM users WHERE telegram_id=?",fixture("actors")[alias]["id"])[0]
    for i,(kind,at,end,staff,status) in enumerate((
        ("equipment",30,240,"tech","approved"),("628",30,150,"admin","approved"),
        ("626",95,190,None,"approved"),("equipment",-90,-5,"tech","issued"),
        ("equipment",60,210,None,"pending"),
    ),1):
        person=who(staff) if staff else None
        c.sql('''INSERT INTO bookings(id,user_id,kind,starts,ends,items,status,created,updated,title,org,
                 opener,receiver,approved_by,approved_at,issue_at)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',i,who("member"),kind,now+at*60,now+end*60,
                 packed({"1":1} if kind=="equipment" else {}),status,now-7200,now-7200,"Репетиция "+str(i),"СО",
                 person,person if kind!="628" else None,who("senior"),now-7000,now-5400 if i==4 else None)
    c.sql("INSERT INTO holdings(booking_id,unit_id,issuer,issued) VALUES(4,1,?,?)",who("tech"),now-5400)
async def server():
    with tempfile.TemporaryDirectory(dir=ROOT/"tmp",prefix="tasks-browser-") as tmp:
        app=http.create_app(Path(tmp)/"case.db",demo=True,clock=lambda:now,background=False)
        await app[http.STORE].call(seed)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        site=web.TCPSite(runner,"127.0.0.1",0)
        await site.start()
        stop=asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)
        print(f"http://127.0.0.1:{runner.addresses[0][1]}",flush=True)
        try:
            await stop.wait()
        finally:
            await runner.cleanup()
asyncio.run(server())
`,
    ],
    {
      stdio: ['ignore', 'pipe', 'inherit'],
    },
  )
  const rl = createInterface({ input: child.stdout })
  const url = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(child, 'exit').then(() => {
      throw Error('Стенд не запустился')
    }),
  ])
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
  return {
    url,
    stop: async () => {
      if (child.exitCode === null) {
        child.kill('SIGTERM')
        await once(child, 'exit')
      }
    },
  }
}
async function auth(base, actor) {
  const post = async (path, data, session) => {
    const response = await fetch(base + path, {
      method: 'POST',
      body: JSON.stringify(data),
      headers: {
        Origin: base,
        'Content-Type': 'application/json',
        ...(session
          ? {
              'Idempotency-Key': randomUUID(),
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
            }
          : {}),
      },
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  const { initData } = await post('/local/launch', { actor })
  const key = await post('/api/v3/session', { transport: 'memory', initData })
  const get = async (path) => {
    const response = await fetch(base + '/api/v3/' + path, {
      headers: { Authorization: 'Bearer ' + key.token },
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  return { get, cmd: (path, body) => post('/api/v3/' + path, body, key) }
}
async function run(browser, engine, width, theme) {
  const server = await start()
  const context = await browser.newContext({
    viewport: { width, height: width < 600 ? 750 : 900 },
    colorScheme: theme,
    isMobile: width < 600,
    hasTouch: width < 600,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const page = await context.newPage()
  const tag = engine + '-' + width + '-' + theme
  const errors = []
  page.setDefaultTimeout(25000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 500) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await context.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== server.url) {
      errors.push('Внешний запрос')
      return route.abort()
    }
    const path = url.pathname
    if (isolated && local.has(path))
      return route.fulfill({
        body: Buffer.from(local.get(path)),
        contentType: path.endsWith('css')
          ? 'text/css'
          : path.endsWith('.js')
            ? 'application/javascript'
            : 'text/html;charset=utf-8',
      })
    if (isolated && /^\/art\/[a-zA-Z0-9._-]+$/.test(path))
      return route.fulfill({ path: resolve('web/public' + path) })
    return route.continue()
  })
  const btn = (name, parent = page) =>
    parent
      .getByRole('button', { name, exact: typeof name === 'string' })
      .filter({ visible: true })
      .first()
  const show = async (actor, route = 'day') => {
    await page.goto(server.url + '/?as=' + actor + '#' + route)
    await page.locator('.task-screen').waitFor()
  }
  const click = async (target) => {
    const el = typeof target === 'string' ? btn(target) : target
    await el.waitFor()
    await el.scrollIntoViewIfNeeded()
    await page.waitForTimeout(485)
    if (width < 600) await el.tap()
    else await el.click()
  }
  const modal = page.getByRole('dialog')
  const done = async () => modal.waitFor({ state: 'hidden' })
  const save = async (label) => {
    await click(btn(label, modal))
    await done()
  }
  const check = async (label) => {
    await page.evaluate(() => document.fonts.ready)
    const problems = await page
      .locator(
        'body,main,.task-screen,.task-card,.task-desk,.task-stock,.task-week-grid,.task-register,.modal-body,dialog[open],.task-day,.task-pair,.task-controls,.task-plan-head,.task-person,.task-visit-text',
      )
      .evaluateAll((nodes) =>
        nodes
          .filter(
            (n) =>
              n.clientWidth > 0 &&
              (n.scrollWidth > n.clientWidth + 3 || n.getBoundingClientRect().right > innerWidth + 3),
          )
          .map((n) => n.className + ' ' + n.scrollWidth + '/' + n.clientWidth),
      )
    assert.deepEqual(problems, [], label + ' ' + JSON.stringify(problems))
    assert.deepEqual(errors, [])
    await page.screenshot({ path: join(output, tag + '-' + label + '.png') })
  }
  try {
    const member = await auth(server.url, 'member')
    const staff = await auth(server.url, 'admin')
    const second = await auth(server.url, 'second')
    const self = await staff.get('bootstrap')
    await show('member', 'board')
    await page.getByText('Пока никто не отметил, что свободен').waitFor()
    await click('Сообщить, когда кто-нибудь освободится')
    await page.getByText('Уведомление включено').waitFor()
    await check('watch')
    await show('admin')
    await page.getByText('План на день · 9').waitFor()
    await check('day')
    if (width < 760) await click(btn(/Фильтры · Все задачи/))
    await click(btn(/Без ответственного 5/))
    await page.getByText('План на день · 5').waitFor()
    await click(btn(/Все задачи 9/))
    await page.getByText('План на день · 9').waitFor()
    await click('Неделя')
    const calendar = page.locator(width >= 1000 ? '.task-week-grid' : '.task-week-mobile')
    await calendar.waitFor()
    await check('week')
    await click('Следующая неделя')
    await page
      .getByText(/1 февр|28 янв|25 янв/)
      .first()
      .waitFor()
    await click('Текущая неделя')
    await click('Я в рубке')
    const time = page.getByLabel('До какого времени · мск', { exact: true })
    await time.pressSequentially('17')
    assert.equal(await time.inputValue(), '17:')
    await time.pressSequentially('00')
    assert.equal(await time.inputValue(), '17:00')
    await page.getByText('Визиты до 17:00 · 2', { exact: true }).waitFor()
    assert.equal((await member.get('tasks/board')).count, 0)
    await click('Отметиться в рубке')
    await page.getByText('Ты в рубке до 17:00').waitFor()
    assert.equal((await member.get('tasks/board')).people.length, 0)
    await check('presence')
    await click('Взять все · 1')
    await modal.getByText('В то же время').waitFor()
    await check('clash')
    await save('Взять всё равно · 1')
    await page.getByText('Остались за тобой · 1').waitFor()
    assert.deepEqual((await staff.cmd('tasks/query', { view: 'tasks' })).rows.map((x) => x.key).sort(), [
      '1:issue',
      '2:open',
    ])
    await click('Изменить время и видимость')
    const consent = page.getByRole('checkbox', {
      name: 'Показывать меня всем зарегистрированным участникам',
    })
    assert.equal(await consent.isChecked(), false)
    await consent.check()
    await click('Занят')
    await click('Сохранить изменения')
    await page.getByText('Ты в рубке до 17:00').waitFor()
    assert.equal((await member.get('tasks/board')).people.length, 1)
    assert.equal((await member.get('tasks/board')).count, 0)
    await click('Свободен')
    await page.getByText('Свободен', { exact: true }).last().waitFor()
    await page.waitForFunction(
      () => document.querySelector('.task-person .tag')?.textContent === 'Свободен',
    )
    assert.equal((await member.get('tasks/board')).count, 1)
    assert.equal((await member.get('tasks/board')).watching, false)
    const notices = (await member.get('bootstrap')).inbox.filter((x) => x.route === 'board')
    assert.equal(notices.length, 1)
    await show('member', 'board')
    await page.getByText('Свободны · 1').waitFor()
    await check('public')
    await show('manual', 'board')
    await page.getByText('Свободны · 1').waitFor()
    assert.equal(await page.locator('.task-person').count(), 1)
    assert.equal(await page.locator('.task-person b').innerText(), 'Ольга')
    assert.equal(await page.getByText('Я в рубке', { exact: true }).count(), 0)
    if (engine === 'chromium' && width === 390) {
      await page.context().setOffline(true)
      await page.getByText(/Данные устарели/).waitFor()
      await check('offline')
      await page.context().setOffline(false)
      await page.getByText(/Данные устарели/).waitFor({ state: 'hidden' })
    }
    await staff.cmd('tasks/desk', {
      action: 'presence',
      version: 3,
      visible: true,
      audience: 'members',
      free: false,
      until: '17:00',
    })
    await page.getByText('Сейчас все заняты').waitFor({ timeout: 18000 })
    await click('Сообщить, когда кто-нибудь освободится')
    await click('Отменить')
    await page.getByText('Уведомление включено').waitFor({ state: 'hidden' })
    await show('admin', 'tasks/2027-01-21')
    await page.getByText('Рабочие задачи · 2').waitFor()
    await check('personal')
    await click('Все заявки')
    await page.getByText('Активные · 5').waitFor()
    // A word and a number may match independently across the event and resource columns.
    // The equipment booking and both studios have the visible number 1.
    await page.getByRole('searchbox').fill('Репетиция 1')
    await page.getByText('Активные · 3').waitFor()
    await page.getByRole('searchbox').fill('Техника №1')
    await page.getByText('Активные · 1').waitFor()
    await click('Сохранить фильтры')
    await modal.getByRole('textbox').fill('Проба')
    await save('Сохранить')
    await page.getByText('Проба', { exact: true }).waitFor()
    await check('register')
    if (width >= 860) await click('Открыть заявку')
    else await click(btn(/Техника · №1/))
    await page.waitForURL(/#booking\/1$/)
    await page.getByRole('button', { name: 'Назад', exact: true }).first().click()
    await page.getByText('Активные · 1').waitFor()
    assert.equal(await page.getByRole('searchbox').inputValue(), 'Техника №1')
    await click('Общий поиск')
    await page.getByRole('searchbox').fill('№1')
    await click('Найти')
    await page.getByText('Заявки на технику · 1', { exact: true }).waitFor()
    await btn(/Техника( ·)? №1/).waitFor()
    await click(btn(/Студии 2/))
    await page.getByText('Студии · 2', { exact: true }).waitFor()
    await btn(/Студия 628( ·)? №1/).waitFor()
    // Complete the card request between pressing Back and releasing the pointer.
    // Replacing the button during that interval silently cancels the click.
    const details = server.url + '/api/v3/rental/booking/3'
    const gate = Promise.withResolvers()
    const holdCard = async (route) => {
      await gate.promise
      await route.fallback()
    }
    await page.route(details, holdCard)
    try {
      await click(btn(/Студия 626( ·)? №1/))
      if (width >= 860) await click('Открыть заявку')
      await page.waitForURL(/#booking\/3$/)
      await page.getByRole('heading', { name: 'Заявка', exact: true }).waitFor()
      assert.equal(await btn('Скопировать ссылку').count(), 0)
      const box = await btn('Назад').boundingBox()
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
      await page.mouse.down()
      try {
        gate.resolve()
        await page.getByRole('heading', { name: 'Студия 626 №1', exact: true }).waitFor()
      } finally {
        await page.mouse.up()
      }
    } finally {
      gate.resolve()
      await page.unroute(details, holdCard)
    }
    await page.getByText('Студии · 2', { exact: true }).waitFor()
    assert.equal(await page.getByRole('searchbox').inputValue(), '№1')
    await page.getByRole('searchbox').fill('demo_sonya')
    await click('Найти')
    await page.locator('.task-person').waitFor()
    await check('search')
    await click(page.locator('.task-person').first())
    await page.getByText('Остаток по всем заявкам').waitFor()
    await page.getByText('Просрочено · 1').waitFor()
    await check('holder')
    await show('admin', 'state')
    await page.getByRole('searchbox').fill('УЧ-01-01')
    await page.locator('.task-numbers button').first().waitFor()
    await click(page.locator('.task-numbers button').first())
    await modal.getByText(/Просрочка/).waitFor()
    await page.waitForFunction(() => document.querySelector('dialog .task-media img')?.naturalWidth > 0)
    await check('unit')
    await click('Паспорт, история и неисправности')
    await page.getByText('Паспорт экземпляра').waitFor()
    await show('admin', 'desk')
    if (width < 760) {
      // The first tab must never apply a previously opened confirmation to a
      // new shift, even if polling skips the intermediate inactive state.
      await click('Ушёл из рубки')
      await modal.waitFor()
      const other = await context.newPage()
      other.setDefaultTimeout(25000)
      other.on('pageerror', (e) => errors.push(e.message))
      try {
        await other.goto(server.url + '/?as=admin#desk')
        await btn('Ушёл из рубки', other).press('Enter')
        await btn('Подтвердить уход', other.getByRole('dialog')).press('Enter')
        await other.getByText('До какого времени ты на месте?').waitFor()
        const freshConsent = other.getByRole('checkbox', {
          name: 'Показывать меня всем зарегистрированным участникам',
        })
        assert.equal(await freshConsent.isChecked(), false)
        await other.getByLabel('До какого времени · мск', { exact: true }).fill('17:20')
        await freshConsent.check()
        await btn('Свободен', other).press('Enter')
        await btn('Отметиться в рубке', other).press('Enter')
        await other.getByText('Ты в рубке до 17:20').waitFor()
        await page.bringToFront()
        await page.getByText('Ты в рубке до 17:20').waitFor()
        assert.equal(await modal.count(), 0)
        assert.equal((await staff.get('tasks/desk')).active, true)

        // Hiding in the other tab invalidates the consent in the open form.
        // Keeping an unsaved departure time must not republish the old status.
        await click('Изменить время и видимость')
        await time.fill('17:40')
        assert.equal(await consent.isChecked(), true)
        await other.bringToFront()
        await btn('Скрыть с доски', other).press('Enter')
        await other.getByText('Отметку видят только администраторы.').waitFor()
        await page.bringToFront()
        await page.getByText('Отметка изменилась', { exact: true }).waitFor()
        await page.getByText('В черновике до 17:40 мск').waitFor()
        assert.equal(await btn('Сохранить изменения').count(), 0)
        await click('Оставить моё время')
        assert.equal(await time.inputValue(), '17:40')
        assert.equal(await consent.isChecked(), false)
        assert.equal((await member.get('tasks/board')).people.length, 0)
        await consent.check()
        assert(await btn('Сохранить изменения').isDisabled())
        await click('Свободен')
        await click('Сохранить изменения')
        await page.getByText('Ты в рубке до 17:40').waitFor()
        assert.equal((await member.get('tasks/board')).count, 1)
      } finally {
        await other.close()
      }
    }
    await click('Скрыть с доски')
    await page.getByText('Отметку видят только администраторы.').waitFor()
    assert.equal((await member.get('tasks/board')).people.length, 0)
    assert.equal((await staff.get('tasks/desk')).active, true)
    await click('Ушёл из рубки')
    await save('Подтвердить уход')
    await page.getByText('До какого времени ты на месте?').waitFor()
    assert.equal((await member.get('tasks/board')).people.length, 0)
    assert.equal((await staff.get('tasks/desk')).remaining.length, 1)
    await show('admin', 'orders')
    await page.getByText('Проба', { exact: true }).waitFor()
    const old = await second.get('people/' + self.me.id)
    const asAdmin = await second.get('tasks/meta')
    assert.equal(asAdmin.presets.length, 0)
    assert.equal(old.id, self.me.id)
    await check('orders')

    const created = await member.cmd('rental/bookings', {
      kind: 'equipment',
      items: { 3: 1 },
      title: 'Совпадение визитов',
      org: 'СО',
      start: '2027-01-21T14:30:00+03:00',
      end: '2027-01-21T16:30:00+03:00',
    })
    const id = created.number
    const card = async (actor) => {
      await page.goto(server.url + '/?as=' + actor + '#booking/' + id)
      await page.getByText('Работа команды', { exact: true }).waitFor()
    }
    await card('admin')
    await click('Согласовать и взять')
    await modal.getByText(/У тебя есть пересечение/).waitFor()
    assert.equal(await btn('Взять всё равно', modal).count(), 1)
    await check('booking-clash')
    await save('Назад')
    assert.equal((await member.get('rental/booking/' + id)).status, 'pending')
    await card('second')
    await click('Согласовать и взять')
    await save('Согласовать и взять')
    await click('Передать коллеге')
    await modal.locator('select').selectOption(String(self.me.id))
    await modal.getByText(/У коллеги есть пересечение/).waitFor()
    await check('booking-transfer')
    await save('Передать коллеге')
    assert.notEqual((await staff.get('rental/booking/' + id)).staff.curator, self.me.id)
    await card('admin')
    await click('Принять')
    await modal.getByText(/У тебя есть пересечение/).waitFor()
    await save('Взять всё равно')
    assert.equal((await staff.get('rental/booking/' + id)).staff.curator, self.me.id)
    const publicView = await member.get('rental/booking/' + id)
    assert.equal(publicView.staff, undefined)
    assert(!JSON.stringify(publicView).includes('clash'))
    console.log(
      tag +
        ' — план, доска, уведомление, фильтры, поиск, паспорт, пересечение при подтверждении и передаче прошли.',
    )
  } catch (err) {
    const details = await page
      .locator('body')
      .innerText({ timeout: 3000 })
      .catch(() => '')
    console.log(tag, errors, details.slice(-950))
    await page.screenshot({ path: join(output, tag + '-error.png'), timeout: 6000 }).catch(() => {})
    throw err
  } finally {
    await context.close()
    await server.stop()
  }
}
for (const [name, engine, width, theme] of [
  ['chromium', chromium, 390, 'light'],
  ['webkit', webkit, 320, 'dark'],
  ['chromium', chromium, 1366, 'dark'],
]) {
  if (process.env.TASKS_WIDTH && Number(process.env.TASKS_WIDTH) !== width) continue
  const browser = await engine.launch({ headless: true })
  try {
    await run(browser, name, width, theme)
  } finally {
    await browser.close()
  }
}
