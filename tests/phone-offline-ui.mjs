/** A suspended WebView may lose connection while the applicant is still editing. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { engine, phone, tap, screen, origin } from './phone-bridge.mjs'

const browser = await { chromium, webkit }[engine].launch()
let checks = 0

async function disconnect(p, owner) {
  const alert = p.locator('.offline')
  await p.context().setOffline(true)
  await p.evaluate(() => window.dispatchEvent(new Event('offline')))
  await alert.filter({ hasText: 'в чате бота' }).waitFor()
  await p.evaluate(() => document.fonts.ready.then(() => true))
  assert.equal(await p.getByText('Связь восстановлена. Данные обновлены.').count(), 0)
  const { top, hidden, wrapped, wide } = await alert.evaluate((panel) => {
    const hidden = [],
      wrapped = []
    for (const el of document.querySelectorAll(
      '.role-bar, .stepbar button, .scene-bar button, .offline button',
    )) {
      const r = el.getBoundingClientRect()
      if (!r.width || !r.height) continue
      const name = el.getAttribute('aria-label') || el.innerText
      if (!el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))) hidden.push(name)
      if (el.matches('.stepbar .simple')) {
        const range = document.createRange()
        range.selectNodeContents(el.lastChild)
        if (range.getClientRects().length > 1 || el.scrollWidth > el.clientWidth + 1) wrapped.push(name)
      }
    }
    const wide = [...document.querySelectorAll('.offline, .stepbar, .sheet-scroll, .role-bar')].some(
      (el) => el.scrollWidth > el.clientWidth + 1,
    )
    return { top: panel.getBoundingClientRect().top, hidden, wrapped, wide }
  })
  assert(top >= 28 + (owner ? 44 : 0), 'Не учтены отступы Telegram или высота смены роли')
  assert.deepEqual(hidden, [])
  assert.deepEqual(wrapped, [])
  assert(!wide)
  const refreshed = p.waitForResponse((r) => r.url() === origin + '/api/v3/bootstrap' && r.ok())
  await p.context().setOffline(false)
  await p.evaluate(() => window.dispatchEvent(new Event('online')))
  await refreshed
  await alert.waitFor({ state: 'hidden' })
  checks++
}

try {
  for (const owner of [false, true]) {
    const tab = await phone(browser, owner ? 'owner' : 'guest', 320, owner ? 'light' : 'dark')
    const { p } = tab
    await screen(p, 'intro')
    await disconnect(p, owner)
    await tap(p, 'Начать регистрацию')
    await screen(p, 'rules')
    for (const width of [390, 1280, 320]) {
      await p.setViewportSize({ width, height: width === 320 ? 640 : 844 })
      await disconnect(p, owner)
    }
    await tap(p, 'Принимаю правила')
    await screen(p, owner ? 'match' : 'manual')
    if (!owner) {
      await p.locator('#field-last').fill('Соколова')
      await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
    }
    await disconnect(p, owner)
    if (!owner) assert.equal(await p.locator('#field-last').inputValue(), 'Соколова')
    await tab.check()
    await p.context().close()
  }
  assert.equal(checks, 10)
  console.log(engine, '· 10 обрывов, кнопки доступны, данные анкеты сохранены · OK')
} finally {
  await browser.close()
}
