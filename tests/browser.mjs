import { chromium, webkit } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const root = resolve('tmp/browser')
mkdirSync(root, { recursive: true })
const reports = []
const file = 'tmp/browser/results' + (process.env.SUITE || '') + '.json'
const text = (page, str) => page.getByText(str, { exact: true }).filter({ visible: true }).first()
const btn = (page, s) =>
  page.getByRole('button', { name: s, exact: true }).filter({ visible: true }).first()
const h1 = (page, str) => page.getByRole('heading', { name: str, exact: true }).first().waitFor()
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const actTimes = new WeakMap()
async function act(p, s) {
  const target = typeof s === 'string' ? btn(p, s) : s
  await target.waitFor()
  await target.scrollIntoViewIfNeeded()
  const box = await target.boundingBox()
  const last = actTimes.get(p)
  if (last && box && Math.hypot(last.x - box.x - box.width / 2, last.y - box.y - box.height / 2) < 34)
    await sleep(470)
  if (p.viewportSize().width <= 430) await target.tap()
  else await target.click()
  if (box) actTimes.set(p, { x: box.x + box.width / 2, y: box.y + box.height / 2, at: Date.now() })
}
async function stand() {
  const p = spawn(resolve('.venv/bin/python'), ['-m', 'tools.test_server'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const rl = createInterface({ input: p.stdout })
  const url = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(p, 'exit').then(() => {
      throw Error('test server stopped')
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
async function scenario(browser, engine, width, theme, kind) {
  const server = await stand()
  const tag = [kind, engine, width, theme].join('-')
  const phone = width < 600,
    height = width === 320 ? 616 : phone ? 844 : 800
  const errors = [],
    pages = []
  const rec = { tag, engine, width, theme, kind, checks: [], status: 'running' }
  reports.push(rec)
  const page = async (actor) => {
    const p = await browser.newPage({
      viewport: { width, height },
      isMobile: phone,
      hasTouch: phone,
      colorScheme: theme,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    })
    p.setDefaultTimeout(20000)
    await p.route('**/*', (route) => {
      const url = route.request().url()
      if (new URL(url).origin === server.url) return route.continue()
      errors.push('Внешний запрос')
      return route.abort()
    })
    p.on('pageerror', (e) => errors.push(e.message))
    p.on('response', (r) => {
      if (r.status() >= 500) errors.push('HTTP ' + r.status() + ' ' + new URL(r.url()).pathname)
    })
    pages.push(p)
    await p.goto(server.url + '/?as=' + actor)
    if (actor === 'expired') await h1(p, 'Вход не выполнен')
    else await p.locator('[data-screen]').waitFor()
    assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
    return p
  }
  const check = async (p, label, screen = false) => {
    await p.evaluate(() => document.fonts.ready)
    const result = await p.evaluate(() => {
      const failures = []
      for (const el of document.querySelectorAll(
        'body,main,.sheet-scroll,.work,.book,.panel,.stack,.modal-body,dialog[open],.footnav,header,fieldset',
      )) {
        const box = el.getBoundingClientRect()
        if (!box.width || !box.height) continue
        if (el.scrollWidth > el.clientWidth + 3)
          failures.push([el.tagName, el.className, el.scrollWidth, el.clientWidth])
        if (box.left < -2 || box.right > innerWidth + 2)
          failures.push([el.className, 'offscreen', box.left, box.right])
      }
      return failures
    })
    assert.deepEqual(result, [], label + ' · проверка ширины ' + JSON.stringify(result))
    rec.checks.push(label)
    if (
      screen &&
      (process.env.SHOTS === 'all' ||
        (engine === 'chromium' && width === 390 && theme === 'light') ||
        (engine === 'webkit' && width === 1366 && theme === 'dark'))
    ) {
      // Record the stable result. A previous action's temporary confirmation
      // must not obscure the new state on the same screen in the walk-through.
      if (label === '04-оспаривание') await text(p, 'Черновик сохранён').waitFor()
      await p.locator('.toast').waitFor({ state: 'hidden', timeout: 8500 })
      await p.screenshot({ path: root + '/' + tag + '-' + label + '.png' })
    }
  }
  try {
    if (kind === 'application') {
      const author = await page('anna')
      await check(author, '01-вход', true)
      await act(author, 'Начать регистрацию')
      await h1(author, 'Правила')
      await act(author, author.locator('.docs summary').first())
      await check(author, '02-правила', true)
      await act(author, 'Принимаю правила')
      await h1(author, 'Проверь свой профиль')
      await check(author, '03-профиль', true)
      await act(author, 'В данных есть ошибка')
      await author.locator('#field-last').waitFor()
      await act(author, 'Видео')
      await act(author, 'Фото')
      await author.locator('#field-note').fill('Посмотрите, пожалуйста, в каком я отделе.')
      await check(author, '04-оспаривание', true)
      await act(author, 'Отправить на проверку')
      await h1(author, 'Анкета отправлена')
      const num = await author.locator('.number').textContent()
      assert.equal(num, '№34')
      await check(author, '05-ожидание', true)
      await author.goto(server.url + '/?as=anna#match')
      await author.reload()
      await h1(author, 'Анкета отправлена')
      assert.equal(await btn(author, 'Подтвердить и войти').count(), 0)
      const staff = await page('senior#queue')
      await act(staff, staff.locator('.list-item').first())
      await btn(staff, 'Вернуть на исправление').waitFor()
      await check(staff, '06-старший', true)
      await act(staff, 'Вернуть на исправление')
      await act(staff, 'Отделы Media BMSTU')
      await staff.locator('#field-reason').fill('Проверь, пожалуйста, отдел.')
      await check(staff, '07-замечание', true)
      await act(staff, 'Отправить замечание')
      await staff.locator('dialog').waitFor({ state: 'hidden' })
      await h1(author, 'На исправлении')
      await act(author, 'Исправить анкету')
      await author.locator('#field-unit').waitFor()
      await author.waitForFunction(() => document.activeElement?.closest('#field-unit'))
      await act(author, 'Отправить повторно')
      await author.locator('#err-unit').waitFor()
      await check(author, '08-защита', true)
      await act(author, 'Видео')
      await act(author, 'Отправить повторно')
      await h1(author, 'Снова на проверке')
      await h1(staff, 'Что изменилось в анкете')
      await staff.getByRole('heading', { name: 'Что изменилось в анкете' }).scrollIntoViewIfNeeded()
      await check(staff, '08а-сравнение', true)
      assert.equal(
        await staff.locator('.detail .subcard .diff').first().getByText('Отделы Media BMSTU').count(),
        1,
      )
      await act(staff, 'Подтвердить профиль')
      await act(staff, 'Подтвердить уровень')
      await staff.locator('#err-level').waitFor()
      await staff.locator('#err-reason').waitFor()
      await staff.waitForFunction(() => document.activeElement?.closest('#field-level'))
      await act(staff, staff.getByRole('radio', { name: 'Активист', exact: true }))
      await staff.waitForFunction(() => document.querySelector('input[value="Активист"]')?.checked)
      await staff.locator('#field-reason').fill('Подтверждено по тестовому списку.')
      await check(staff, '09-решение', true)
      await act(staff, 'Подтвердить уровень')
      await h1(author, 'Главная')
      await check(author, '10-результат', true)
      await act(author, 'Мой профиль')
      await text(author, 'Активист').waitFor()
      await text(author, 'Доступ закрыт').waitFor()
      await check(author, '11-изменения', true)
      const missing = await page('member#review/34')
      await h1(missing, 'Главная')
      assert(!(await missing.locator('body').innerText()).includes('Смирнова'))
      await check(missing, '12-чужая-ссылка')
    } else if (kind === 'access') {
      const s = await page('senior#people')
      const reviewer = await page('second#settings')
      await h1(reviewer, 'Настройки')
      await act(reviewer, 'Контакты')
      await text(reviewer, 'Добавить ответственного').waitFor()
      await check(reviewer, '01-настройки', true)
      await act(s, 'Фильтры')
      const dateFilter = s.getByLabel('Регистрация с', { exact: true })
      await dateFilter.fill('2099-12-31')
      await text(s, 'Никого не нашли').waitFor()
      await check(s, '01а-даты')
      await act(s, 'Сбросить')
      await act(s, s.locator('button.list-item').filter({ hasText: 'Яров Максим' }))
      await check(s, '02-список', true)
      await act(s, 'Изменить административные права')
      await s.locator('dialog select').selectOption('none')
      await s.locator('dialog textarea').fill('Проверка отзыва прав')
      await check(s, '03-права', true)
      await act(s, 'Сохранить права')
      await h1(reviewer, 'Главная')
      assert.equal(await btn(reviewer, 'Админка').count(), 0)
      await check(reviewer, '04-отзыв', true)
      await reviewer.close()
      const member = await page('member#profile')
      await text(member, 'Доступ закрыт').waitFor()
      await act(s, 'Назад')
      await h1(s, 'Участники')
      await act(s, s.locator('button.list-item').filter({ hasText: 'Ясная София' }))
      await act(s, 'Изменить административные права')
      await s.getByRole('checkbox', { name: 'Глава' }).check()
      await s.locator('dialog textarea').fill('Тест отдельной роли главы')
      await act(s, 'Сохранить права')
      await text(member, 'Доступ открыт').waitFor()
      assert(!(await member.locator('body').innerText()).includes('Активист'))
      await check(member, '05-глава', true)
      await act(s, 'Ограничить доступ')
      await act(s, 'Техника')
      await s.locator('#field-until').selectOption('24')
      await s.locator('#field-reason').fill('На 24 часа')
      await check(s, '06-ограничение', true)
      await act(s, s.locator('dialog button[type=submit]'))
      await text(member, 'Доступ закрыт').waitFor()
      await act(s, 'Снять')
      await s.locator('#field-reason').fill('Снято досрочно')
      await act(s, 'Снять ограничение')
      await text(member, 'Доступ открыт').waitFor()
      await check(member, '07-снятие')
      await s.close()
      const sync = await page('senior#sync')
      await act(sync, 'Имитация таблицы')
      await sync.locator('dialog select').first().selectOption('offline')
      await act(sync, 'Сохранить условия')
      await sync.locator('dialog').waitFor({ state: 'hidden' })
      await act(sync, 'Перепроверить пользователей')
      await text(sync, 'Таблица недоступна. Действующие профили сохранены.').waitFor()
      await check(sync, '08-сбой-таблицы', true)
      await act(sync, 'Настройки сверки')
      await h1(sync, 'Настройки')
      await sync.getByRole('heading', { name: 'Сверка с таблицей', exact: true }).waitFor()
      await check(sync, '08а-настройки-сверки')
      await sync.close()
      await text(member, 'Доступ открыт').waitFor()
      const fresh = await page('auto')
      await act(fresh, 'Начать регистрацию')
      await act(fresh, 'Принимаю правила')
      await h1(fresh, 'Твоя анкета')
      assert.equal(await fresh.locator('#field-last').inputValue(), '')
      await check(fresh, '09-резервная-анкета')
      await fresh.close()
      await member.close()
      const expired = await page('expired')
      assert((await expired.locator('body').innerText()).includes('EXPIRED_INIT'))
      await check(expired, '10-просроченный-вход', true)
      await act(expired, 'Попробовать снова')
      await h1(expired, 'Привет, Анна!')
      await expired.close()
      for (const [role, grant, label] of [
        ['manual', false, '11-допуск-ссф'],
        ['admin', true, '11-администратор'],
        ['senior', true, '11-старший'],
        ['tech', true, '12-медиа-тех'],
        ['head', true, '13-глава'],
      ]) {
        const p = await page(role + '#profile')
        await text(p, grant ? 'Доступ открыт' : 'Доступ закрыт').waitFor()
        if (role === 'head') {
          assert.equal(await btn(p, 'Админка').count(), 0)
          assert(!(await p.locator('body').innerText()).includes('Стажёр'))
        }
        await check(p, label, role === 'tech')
        await p.close()
      }
    }
    assert.deepEqual(errors, [])
    rec.status = 'passed'
    console.log('✓', tag, rec.checks.length)
  } catch (e) {
    rec.status = 'failed'
    rec.error = String(e.stack).slice(0, 1250)
    rec.browserErrors = errors
    console.error('✗', tag, rec.checks.at(-1), rec.error.slice(0, 420))
    for (let i = 0; i < pages.length; i++)
      await pages[i]
        .screenshot({ path: root + '/' + tag + '-error' + i + '.png', timeout: 1500 })
        .catch(() => {})
  } finally {
    await Promise.all(pages.map((p) => p.close().catch(() => {})))
    await server.stop()
    writeFileSync(
      file,
      JSON.stringify(
        {
          build: readFileSync('dist-pilot/index.html', 'utf-8').match(/assets\/index-[^"]+\.js/)?.[0],
          cases: reports,
        },
        null,
        2,
      ),
    )
  }
}
for (const [engine, client] of Object.entries({ chromium, webkit })) {
  if (process.env.ENGINE && process.env.ENGINE !== engine) continue
  const browser = await client.launch()
  try {
    for (const width of process.env.WIDTH ? [Number(process.env.WIDTH)] : [320, 390, 1366]) {
      for (const theme of process.env.THEME ? [process.env.THEME] : ['light', 'dark']) {
        for (const kind of process.env.SUITE ? [process.env.SUITE] : ['application', 'access'])
          await scenario(browser, engine, width, theme, kind)
      }
    }
  } finally {
    await browser.close()
  }
}
console.log('Итог', reports.filter((r) => r.status === 'passed').length, '/', reports.length)
if (!reports.length || reports.some((r) => r.status !== 'passed')) process.exitCode = 1
