/** A delayed reply and a reset between two real HTTPS sessions on loopback. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import {
  origin,
  engine,
  phone,
  title,
  screen,
  tap,
  choose,
  openPicker,
  noStaffTools,
  startRegistration,
} from './phone-bridge.mjs'

const browser = await { chromium, webkit }[engine].launch()
const draft = origin + '/api/v3/rental/draft'
async function jump(p, route) {
  await p.evaluate((r) => {
    location.hash = r
  }, route)
  await screen(p, route)
}
async function lateReply(tab) {
  const { p } = tab
  const projected = p.waitForResponse((r) => r.url() === origin + '/api/v3/test-roles' && r.ok())
  await choose(tab, 'second', 'admin')
  const role = await (await projected).json()
  assert.equal(role.boot.me.id, tab.uid, 'Нужны одинаковые числовые ID в двух разных базах')
  await jump(p, 'model/1')
  let release
  const gate = new Promise((resolve) => {
    release = resolve
  })
  let saved
  const stored = new Promise((resolve) => {
    saved = resolve
  })
  const save = (r) => r.url() === draft && r.method() === 'PUT'
  await p.route(draft, async (route) => {
    if (!save(route.request())) return route.fallback()
    const reply = await route.fetch({ maxRedirects: 0 })
    saved(reply.status())
    await gate
    return route.fulfill({ response: reply })
  })
  const late = p.waitForResponse((r) => save(r.request()))
  try {
    await Promise.all([p.waitForRequest((r) => save(r)), tap(p, 'Добавить в корзину · Sony α7 IV')])
    assert.equal(await stored, 200)
    await tap(p, 'Главная')
    await screen(p, 'home')
    await choose(tab, 'self', 'home')
  } finally {
    release()
  }
  await (await late).finished()
  await p.unroute(draft)
  await jump(p, 'gear-cart')
  await p.getByText('В корзине пока пусто. Выбери технику или начни с набора.', { exact: true }).waitFor()
  const key = 'gear-draft-' + tab.uid
  assert.equal(
    await p.evaluate((k) => sessionStorage.getItem(k), key),
    null,
    'Личная корзина получила учебную копию',
  )
  await choose(tab, 'second', 'admin')
  await jump(p, 'gear-cart')
  await p.getByText('1 поз. · 1 шт.', { exact: true }).waitFor()
  await tab.check()
  console.log(engine, '· ответ на сохранение после смены роли, восстановление корзины и одинаковые ID · OK')
}

async function resetInAnotherTab(tab) {
  const { p } = tab
  await jump(p, 'admin')
  const other = await phone(browser, 'owner', 390, 'dark', true)
  const q = other.p
  await screen(q, 'home')
  await openPicker(q)
  const changed = q.waitForResponse((r) => r.url() === origin + '/api/v3/test-roles')
  await tap(q, 'Учебные часы и сброс')
  assert((await changed).request().headers()['authorization']?.startsWith('Bearer '))
  await screen(q, 'training')
  await tap(q, 'Восстановить исходные данные')
  await tap(q, 'Начать новый сценарий')
  await q.locator('dialog').waitFor({ state: 'hidden' })
  await screen(q, 'training')
  await other.check()
  await p.bringToFront()
  await p.evaluate(() => window.dispatchEvent(new Event('focus')))
  await p.getByRole('dialog', { name: 'Сеанс истёк' }).waitFor()
  assert.equal(await p.locator('[data-phone-role],[data-screen]').count(), 0)
  await tap(p, 'Мой профиль')
  await screen(p, 'home')
  await p.locator('[data-phone-role="self"]').waitFor()
  await noStaffTools(p)
  await tab.check()
  console.log(engine, '· сброс из другого окна, сеанс в памяти и закрытие служебного экрана · OK')
}

try {
  const owner = await phone(browser, 'owner', 320, 'light')
  const { p } = owner
  await startRegistration(p, 'match')
  await tap(p, 'Подтвердить и войти')
  await screen(p, 'home')
  await lateReply(owner)
  await resetInAnotherTab(owner)
  await p.setViewportSize({ width: 844, height: 390 })
  await choose(owner, 'head', 'home')
  await p.setViewportSize({ width: 320, height: 342 })
  await choose(owner, 'self', 'home')
  console.log(engine, '· выбор ролей в горизонтальном и коротком окне · OK')
} finally {
  await browser.close()
}
