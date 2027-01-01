/** A fresh local demo on Monday, 18 January 2027 at 09:00 MSK. No bookings are submitted. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const mobile = engine === 'webkit'
const p = await browser.newPage({
  viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
  timezoneId: 'Europe/Moscow',
  isMobile: mobile,
  hasTouch: mobile,
  colorScheme: mobile ? 'dark' : 'light',
  reducedMotion: 'no-preference',
  serviceWorkers: 'block',
})
const issues = []
p.setDefaultTimeout(7500)
p.on('pageerror', (e) => issues.push(e.message))
await p.route('**/*', (route) => {
  const request = route.request()
  const url = new URL(request.url())
  if (
    url.origin !== site.origin ||
    (url.pathname === '/api/v3/rental/bookings' && request.method() !== 'GET')
  ) {
    issues.push('Unexpected request')
    return route.abort()
  }
  return route.continue()
})
await p.addInitScript(() => {
  window.effects = []
  const seen = new WeakSet()
  function record() {
    for (const effect of document.getAnimations()) {
      if (seen.has(effect)) continue
      seen.add(effect)
      const id = effect.id || effect.animationName || effect.transitionProperty
      if (!id) continue
      const { duration } = effect.effect.getTiming()
      const start = effect.effect.getKeyframes()[0]
      window.effects.push({ id, duration, from: start?.transform })
    }
    requestAnimationFrame(record)
  }
  requestAnimationFrame(record)
})
const open = (path) => p.goto(site.origin + '/?as=member#' + path)
const button = (name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const press = (name) => button(name).press('Enter')
const event = async (id, duration) => {
  await p.waitForFunction(
    ([name, ms]) => window.effects.some((x) => x.id === name && x.duration === ms),
    [id, duration],
  )
}
const reset = () =>
  p.evaluate(() => {
    window.effects = []
  })
const size = async () =>
  assert.deepEqual(
    await p.evaluate(() =>
      [
        ...document.querySelectorAll(
          'body,.work,.rent-page,.rent-counter,.model-grid,.gear-line,.calendar-grid,.studio-day,.studio-week',
        ),
      ]
        .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 2)
        .map((e) => e.className),
    ),
    [],
  )
const waitStill = () => p.waitForFunction(() => !document.querySelector('[data-outgoing],.rent-day-marker'))
const capture = async (name) => {
  if (process.env.MOTION_SHOTS) {
    if (name.startsWith('week-')) await p.waitForTimeout(145)
    await p.screenshot({ path: process.env.MOTION_SHOTS + '/' + engine + '-' + name + '.png' })
  }
}
async function turn(selector, ms) {
  await reset()
  const grid = p.locator(selector).first()
  const height = (await grid.boundingBox()).height
  await press('Следующая неделя')
  await event('ob-rent-week-in', ms)
  await event('ob-rent-week-out', ms)
  await p.locator('[data-outgoing][inert][aria-hidden=true]').first().waitFor()
  assert.equal(await p.locator('[data-outgoing] [data-day], [data-outgoing] [data-studio-day]').count(), 0)
  assert.equal((await grid.boundingBox()).height, height)
  await capture('week-' + ms)
  await press('Предыдущая неделя')
  await waitStill()
  assert.equal(await p.locator(selector).count(), 1)
  await size()
}
try {
  // Browsing another day and highlighting stock must never save a new cart or date.
  const draftWrites = []
  const track = (request) => {
    if (new URL(request.url()).pathname === '/api/v3/rental/draft' && request.method() !== 'GET')
      draftWrites.push(request.method())
  }
  p.on('request', track)
  const lensPlan = p.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v3/planning') && response.request().postDataJSON().model === 2,
  )
  await open('model/2')
  const stock = await (await lensPlan).json()
  await p.locator('.gear-when summary').press('Enter')
  const hours = p.locator('.gear-hours')
  await hours.getByText('Выдача · 18 января').waitFor()
  await reset()
  await p.locator('[data-day="2027-01-19"]').press('Enter')
  await hours.getByText('Выдача · 19 января').waitFor()
  await event('rent-reveal', 220)
  const slot = hours.locator('.gear-window').first()
  assert.equal(stock.timeline.length, 1)
  assert((await slot.innerText()).includes('Свободно ' + stock.timeline[0].available + ' из '))
  assert((await slot.innerText()).includes('09:00–21:30'))
  await slot.press('Enter')
  await event('rent-check', 188)
  await press('Указать срок')
  await p.locator('[data-range-editor]').waitFor()
  assert.equal(new URL(p.url()).hash, '#gear-time')
  assert.deepEqual(draftWrites, [])
  p.off('request', track)
  await open('catalog')
  await p.locator('.model-tile').first().waitFor()
  const rail = p.locator('.category-rail')
  const first = rail.locator('button').first()
  const next = rail.locator('button').nth(1)
  await next.waitFor()
  const label = await next.innerText()
  await reset()
  await next.press('Enter')
  await event('ob-choice', 420)
  assert.equal(await next.innerText(), label)
  await first.press('Enter')
  await rail.locator('.ob-fill').first().waitFor({ state: 'detached' })
  assert.equal(await first.getAttribute('aria-pressed'), 'true')
  assert.equal(await rail.locator('[aria-pressed="true"]').count(), 1)
  await p.locator('.model-tile').first().waitFor()
  if (!mobile) await press('Фильтры и порядок подбора')
  await button('Сначала техника').press('ArrowLeft')
  await p.locator('[data-scale=week]').waitFor()
  await event('transform', 420)
  await capture('time')
  await turn('.calendar-grid', 480)
  await p.locator('[data-day="2027-01-19"]').press('Enter')
  await event('ob-rent-day', 160)
  await button('Сначала время').press('ArrowRight')
  await p.locator('.model-tile').first().waitFor()
  assert.equal(new URL(p.url()).hash, '#catalog')
  assert.equal(await button('Сначала техника').getAttribute('aria-pressed'), 'true')
  if (mobile) await press('Фильтры и порядок подбора')
  const toggle = p.locator('.gear-tools .gear-switch input').first()
  await toggle.press('Space')
  await event('background-color', 230)
  await p.locator('.model-tile').first().waitFor()
  await toggle.press('Space')
  await p.locator('.model-tile').first().waitFor()
  await press('Фильтры и порядок подбора')
  await press('Добавить · Sony α7 IV')
  await event('ob-rent-step', 175)
  await event('ob-rent-sign', 220)
  await event('ob-rent-bag', 235)
  await event('ob-rent-total', 230)
  if (mobile) await event('ob-rent-dock', 185)
  await capture('shop')
  for (const [name, dir] of [
    ['Увеличить', 1],
    ['Уменьшить', -1],
  ]) {
    await reset()
    await press(name + ' · Sony α7 IV')
    await event('ob-rent-number', 185)
    const frames = await p.evaluate(() => window.effects.filter((x) => x.id === 'ob-rent-number'))
    assert(
      frames.some((x) => x.from.includes(dir * 6 + 'px')),
      JSON.stringify(frames),
    )
  }
  await press('Уменьшить · Sony α7 IV')
  await event('ob-rent-restore', 185)
  await button('Добавить · Sony α7 IV').waitFor()
  await size()
  await press('Добавить · Sony α7 IV')
  await press('Корзина · 1')
  await p.locator('.gear-basket-time').waitFor()
  const dateY = () =>
    p
      .locator('.gear-basket-time')
      .evaluate((e) => e.getBoundingClientRect().top + document.querySelector('.work').scrollTop)
  await p.evaluate(() => document.fonts.ready)
  const beforeCount = await dateY()
  const plus = button('Увеличить · Sony α7 IV')
  const beforePlus = (await plus.boundingBox()).x
  await reset()
  await press('Увеличить · Sony α7 IV')
  await event('ob-rent-total', 230)
  await p.getByText('1 поз. · 2 шт.', { exact: true }).waitFor()
  await capture('basket')
  const afterCount = await dateY()
  assert(Math.abs(beforeCount - afterCount) < 2, 'Срок сдвинулся с ' + beforeCount + ' до ' + afterCount)
  assert(Math.abs(beforePlus - (await plus.boundingBox()).x) < 2, 'Кнопка «+» сместилась')
  await size()
  await open('kits')
  await p.locator('.kit-card').first().waitFor()
  await press('Мои наборы')
  await event('ob-glide', 420)
  await press('Media BMSTU')
  await p.locator('.kit-card').first().press('Enter')
  await p.getByRole('dialog').waitFor()
  await event('ob-popup', 200)
  await press('Отмена')
  await open('studio/626')
  const day = p.locator('[data-studio-day="2027-01-19"]')
  await day.press('Enter')
  await event('ob-rent-day-marker', 420)
  await button('5 часов').press('Enter')
  await event('rent-duration', 210)
  const before = await p.getByLabel('Время · Конец').inputValue()
  await turn('.studio-week', 520)
  assert.equal(await day.getAttribute('aria-pressed'), 'true')
  assert.equal(await p.getByLabel('Время · Конец').inputValue(), before)
  const info = p.locator('.studio-info details summary').first()
  await info.press('Enter')
  await event('rent-reveal', 220)
  await info.press('Enter')
  await button('Далее').click()
  await press('Белый фон')
  await event('rent-check', 188)
  await press('Белый фон')
  assert.equal(await button('Белый фон').getAttribute('aria-pressed'), 'false')
  await open('studio/628')
  const wednesday = p.locator('[data-studio-day="2027-01-20"]')
  await wednesday.press('Enter')
  await event('ob-rent-day-marker', 420)
  await turn('.studio-week', 520)
  assert.equal(await wednesday.getAttribute('aria-pressed'), 'true')
  await press('Следующая неделя')
  await p.locator('[data-outgoing]').waitFor()
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await waitStill()
  await reset()
  await press('Предыдущая неделя')
  await day.press('Enter')
  await p.waitForTimeout(540)
  assert.deepEqual(await p.evaluate(() => window.effects.filter((x) => x.id.includes('rent-'))), [])
  assert.equal(await p.locator('[data-outgoing],.rent-day-marker').count(), 0)
  await size()
  assert.deepEqual(issues, [])
  console.log(engine, '· вкладки, календарь, счётчик, корзина, студия и уменьшенное движение — OK')
} catch (error) {
  console.error(engine, new URL(p.url()).hash, issues, await p.evaluate(() => window.effects?.slice(-15)))
  await capture('error')
  throw error
} finally {
  await browser.close()
}
