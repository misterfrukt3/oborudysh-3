/** Settings live in a disposable, loopback-only process. No Telegram or external table. */
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const origin = new URL(process.env.BASE_URL).origin
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const captures = 'docs/результаты/настройки'
mkdirSync(captures, { recursive: true })
const button = (p, name) => p.getByRole('button', { name, exact: typeof name === 'string' })
const heading = (p, name) => p.getByRole('heading', { name, exact: true }).first().waitFor()
const show = (p, route) => p.locator('[data-screen="' + route + '"]').waitFor()
const press = (p, name) => button(p, name).press('Enter')
async function page(width, colorScheme, profile, route) {
  const mobile = width < 831
  const p = await browser.newPage({
    viewport: { width, height: width === 320 ? 640 : mobile ? 786 : 820 },
    isMobile: mobile,
    hasTouch: mobile,
    colorScheme,
    reducedMotion: 'reduce',
    timezoneId: 'Europe/Moscow',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(7500)
  p.on('pageerror', (err) => errors.push(err.message))
  p.on('response', (resp) => {
    if (resp.status() >= 400) errors.push(resp.status() + ' ' + new URL(resp.url()).pathname)
  })
  await p.route('**/*', (r) => (new URL(r.request().url()).origin === origin ? r.continue() : r.abort()))
  await p.goto(origin + '/?as=' + profile + '#' + route)
  return p
}

async function menu(p, rules = false) {
  await show(p, rules ? 'settings/rules' : 'settings')
  const tabs = p.locator('.settings-switch')
  await tabs.waitFor()
  assert.equal(await button(tabs, rules ? 'Правила' : 'Доступ').getAttribute('aria-pressed'), 'true')
  const rows = p.locator('.settings-primary .settings-list button')
  assert.equal(await rows.count(), rules ? 3 : 5)
  const overflow = await p.evaluate(() =>
    Array.from(
      document.querySelectorAll(
        'body,.work,.settings-grid,.settings-list,.settings-switch,.settings-list button',
      ),
    )
      .filter((x) => x.scrollWidth > x.clientWidth + 1)
      .map((x) => x.className),
  )
  assert.deepEqual(overflow, [])
  assert.equal(
    await p
      .locator('.settings-grid button')
      .evaluateAll((all) => all.every((x) => x.getBoundingClientRect().height >= 44)),
    true,
  )
}

async function run(width, theme) {
  const p = await page(width, theme, 'senior', 'settings')
  const save = async (name) =>
    p.screenshot({ path: captures + '/' + engine + '-' + name + '-' + width + '-' + theme + '.png' })
  const hit = async (name) => (width < 831 ? button(p, name).tap() : button(p, name).click())
  try {
    await menu(p)
    await p.evaluate(() => document.fonts.ready.then(() => true))
    await save('access')
    await hit('Студия 628')
    await show(p, 'schedule/628')
    await heading(p, 'Условия · Студия 628')
    assert.equal(await button(p, 'Студия 628').getAttribute('aria-pressed'), 'true')
    await press(p, 'Назад')
    await menu(p)
    await hit('Правила')
    await menu(p, true)
    await save('rules')
    await hit(/^Студия 626 Версия /)
    await show(p, 'settings/rules/626')
    await p.getByRole('heading', { name: /Студия 626 · редакция/ }).waitFor()
    await press(p, 'Назад')
    await menu(p, true)
    await press(p, 'Доступ')
    await menu(p)
    if (width === 320 && theme === 'dark') {
      await press(p, 'Всё приложение')
      await heading(p, 'Всё приложение')
      assert.equal(await p.getByLabel('Режим работы').inputValue(), 'open')
      assert.doesNotMatch(await p.locator('.work').innerText(), /Бронирование на этом стенде закрыто/)
      await press(p, 'Назад')
      await menu(p)
      for (const [name, title] of [
        ['Редактор помощи', 'Редактор помощи'],
        ['Время сводок', 'Сводки рабочего канала'],
        ['Баллы за работу', 'Журнал начислений'],
        ['История изменений', 'История изменений'],
        ['Контакты', 'Контакты'],
        ['Проверка анкет', 'Проверка анкет'],
        ['Ограничения', 'Ограничения'],
      ]) {
        await press(p, name)
        await heading(p, title)
        await press(p, 'Назад')
        await menu(p)
      }
      // The fallback parent of this link is the separate sync page. A cancelled
      // discard prompt must not consume the actual parent in the navigation stack.
      await press(p, 'Сверка с таблицей')
      await heading(p, 'Сверка с таблицей')
      const interval = p.getByLabel('Интервал проверок, минут')
      const old = await interval.inputValue()
      const fresh = String(Number(old) + 1)
      await interval.fill(fresh)
      await press(p, 'Назад')
      await press(p, 'Остаться')
      assert.equal(await interval.inputValue(), fresh)
      await press(p, 'Назад')
      await press(p, 'Выйти без сохранения')
      await menu(p)
      await press(p, 'Сверка с таблицей')
      assert.equal(await interval.inputValue(), old)
      await press(p, 'Назад')
      await menu(p)
    }
    console.log(engine, width, theme, '· доступ, правила, график 628 и возврат · OK')
  } finally {
    await p.close()
  }
}
try {
  for (const width of [320, 390, 1280]) for (const theme of ['dark', 'light']) await run(width, theme)
  for (const [who, path] of [
    ['admin', 'schedule/628'],
    ['member', 'settings/rules/equipment'],
    ['admin', 'settings/service'],
  ]) {
    const p = await page(390, 'light', who, path)
    try {
      await heading(p, 'Главная')
      assert.equal(await p.locator('.settings-grid,.settings-edit').count(), 0)
      assert.equal(
        await p.evaluate(() =>
          performance
            .getEntriesByType('resource')
            .some((r) => /\/api\/v3\/(settings|rental\/config)$/.test(r.name)),
        ),
        false,
      )
    } finally {
      await p.close()
    }
  }
  const second = await actor('second')
  const cfg = await second('settings')
  const p = await page(390, 'dark', 'senior', 'settings')
  try {
    await menu(p)
    const modes = {
      ...cfg.data.modes,
      registration: { mode: 'pause', reason: 'Уточняем состав', from: null, until: null },
    }
    await second('settings', { version: cfg.version, data: { modes } }, 'PUT')
    await button(p, /^Регистрация Пауза/).waitFor()
    await press(p, /^Регистрация Пауза/)
    await heading(p, 'Регистрация')
    assert.equal(await p.getByLabel('Приём анкет').inputValue(), 'pause')
    assert.equal(
      await p.getByLabel('Причина и сообщение участникам').inputValue(),
      modes.registration.reason,
    )
  } finally {
    await p.close()
  }
  assert.deepEqual(errors, [])
  console.log(
    engine,
    '· сохранили черновик при отмене выхода, перешли из меню в сверку, проверили доступ и паузу регистрации · OK',
  )
} finally {
  await browser.close()
}
