/** После сборки запускается из «Основа». Только тестовый HTTP loopback и временная БД. */
import { chromium, webkit } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const root = resolve('tmp/work-sim-screens')
mkdirSync(root, { recursive: true })
assert(existsSync(resolve('dist-pilot/index.html')), 'Сначала выполни npm run build.')
const start = async () => {
  const p = spawn(resolve('.venv/bin/python'), ['-B', '-m', 'tools.test_server'], {
    env: { ...process.env, TEST_BACKUPS: '1', TEST_PILOT_CLOCK: 'fixed' },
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
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push([r.status(), new URL(r.url()).pathname])
  })
  await page.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === server.url) return r.continue()
    errors.push('Внешняя сеть')
    return r.abort()
  })
  const open = async (actor, route) => {
    await page.goto(server.url + '/?as=' + actor + '#' + route)
    await page.getByRole('heading', { name: 'Команды бота' }).waitFor()
    await page.locator('.rp select').first().waitFor()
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
      .locator(
        '.rp,.rp .panel,.rp .stack,.rp .subcard,.rp .button,.rp .field,.rp select,.rp .row,.rp .notice',
      )
      .evaluateAll((nodes) =>
        nodes
          .filter((n) => n.clientWidth > 0 && n.scrollWidth > n.clientWidth + 2)
          .map((n) => n.className + ' ' + n.scrollWidth + '/' + n.clientWidth),
      )
    assert.deepEqual(bad, [], label)
    assert.deepEqual(errors, [])
    await page.screenshot({ path: resolve(root, prefix + '-' + label + '.png') })
  }

  const select = async (v, index = 0) => {
    await page.waitForTimeout(90)
    await page.locator('.rp select').nth(index).selectOption(v)
  }
  const visible = (t) => page.getByText(t, { exact: true }).first().waitFor()
  try {
    await open('new', 'sim')
    await visible('Открыть Оборудыш')
    await check('new')
    assert.equal(await page.locator('.rp select').first().locator('option').count(), 3)
    await select('chatid')
    await select('group', 1)
    await visible('-80101')
    await select('forward')
    await visible('-80102')
    await select('hidden', 1)
    await page.getByText(/В пересылке нет сведений/).waitFor()
    await check('forward')
    await open('member', 'sim')
    await select('booking', 1)
    await page.getByLabel('Число из ссылки', { exact: true }).waitFor()
    await select('model', 1)
    await page.getByLabel('Номер', { exact: true }).fill('1')
    await click('Проверить ссылку')
    await click('Открыть Оборудыш')
    await page.waitForURL(/#model\/1$/)
    await page.getByText('Sony α7 IV', { exact: true }).first().waitFor()
    await open('admin', 'sim')
    assert.equal(await page.locator('.rp select').first().locator('option').count(), 5)
    await select('test')
    await select('personal', 1)
    await click('Отправить себе пример')
    await btn('Открыть уведомления').waitFor()
    await check('sample')
    await select('digest')
    await select('tomorrow', 1)
    await visible('План на завтра')
    assert.equal(await btn('Опубликовать в канал').count(), 0)
    await click('Отправить себе')
    await btn('Открыть уведомления').waitFor()
    await open('senior', 'sim')
    await select('digest')
    await click('Опубликовать в канал')
    await check('preview')
    await click('Отмена')
    await click('Опубликовать в канал')
    await click('Подтвердить публикацию')
    await page.getByText(/Опубликовано в учебном канале/).waitFor()
    await select('checks')
    await visible('Таблица организаций')
    await check('checks')
    await select('scorestatus')
    await visible('Итоги заявок')
    assert.equal(await btn('Повторить обмен').count(), 0)
    await click('Обновить')
    await check('scorestatus')
    await select('scoresync')
    await click('Повторить обмен')
    await page.getByText(/Задание №/).waitFor()
    await check('scoresync')
    await select('membersync')
    await click('Запустить сверку')
    await page.getByText(/Задание №/).waitFor()
    await check('membersync')
    await select('backup')
    await click('Создать копию')
    await visible('Копия сохранена и проверена.')
    await check('backup')
    console.log(
      prefix,
      'OK · начальный вход, источник, ссылка, пример, сводка, диагностика, обмен, сверка, проверенная копия',
    )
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
  if (process.env.TEST_ENGINE && process.env.TEST_ENGINE !== name) continue
  const browser = await engine.launch({ headless: true })
  try {
    for (const [width, theme] of [
      [320, 'dark'],
      [1366, 'light'],
    ]) {
      if (!process.env.TEST_WIDTH || String(width) === process.env.TEST_WIDTH)
        await run(name, browser, width, theme)
    }
  } finally {
    await browser.close()
  }
}
