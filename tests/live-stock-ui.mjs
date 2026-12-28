/** Current count vs. undated quantity vs. whole-period availability. Synthetic fixtures, loopback only. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const base = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
const mobile = engine === 'webkit'
const senior = await actor('senior')
const author = await actor('member')
const camera = 'Sony α7 IV'
const earlier = await senior('rental/bookings', {
  kind: 'equipment',
  org: 'Media BMSTU',
  title: 'Утренняя проверка',
  start: '2027-01-18T09:00:00+03:00',
  end: '2027-01-18T11:00:00+03:00',
  items: { 1: 1 },
})
assert(earlier.number)
const browser = await (mobile ? webkit : chromium).launch()
const errors = []
const page = await browser.newPage({
  viewport: mobile ? { width: 320, height: 680 } : { width: 1366, height: 840 },
  hasTouch: mobile,
  isMobile: mobile,
  colorScheme: mobile ? 'light' : 'dark',
  timezoneId: 'America/New_York',
  serviceWorkers: 'block',
  reducedMotion: 'reduce',
})
page.setDefaultTimeout(15000)
page.on('pageerror', (e) => errors.push(e.message))
page.on('response', (r) => {
  if (r.status() >= 400) errors.push(r.status())
})
await page.route('**/*', (r) => {
  const url = new URL(r.request().url())
  if (url.origin !== base.origin || url.pathname === '/api/v3/rental/bookings') {
    errors.push('Неожиданный запрос')
    return r.abort()
  }
  return r.continue()
})
const button = (name) => page.getByRole('button', { name, exact: true }).first()
const press = (name) => button(name).press('Enter')
const qty = page.getByLabel('Количество · ' + camera, { exact: true }).first()
const text = (name) => page.getByText(name, { exact: true }).first().waitFor()
const pick = (day) => page.locator('[data-day="2027-01-' + day + '"]').press('Enter')
const fit = async () => {
  const wide = await page
    .locator('.rent-month,.calendar-grid,.gear-line,.rent-counter,.work')
    .evaluateAll((nodes) => nodes.filter((n) => n.scrollWidth > n.clientWidth + 2).map((n) => n.className))
  assert.deepEqual(wide, [])
}
try {
  await page.goto(base.origin + '/?as=member#model/1')
  await text('Сейчас свободно 1 из 2')
  await press('Добавить в корзину · ' + camera)
  await press('Увеличить · ' + camera)
  assert.equal(await qty.inputValue(), '2')
  await press('Корзина · 2')
  await text('Сейчас свободно 1 из 2')
  await press('Показать неделю')
  await pick('18')
  await pick('18')
  await text('Свободно 1 из 2')
  await text('Нужно 2 · доступно 1')
  await fit()
  const proceed = button('Перейти к оформлению')
  assert(await proceed.isDisabled())
  await press('Уменьшить · ' + camera)
  await text('На этот срок всё доступно')
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/reports/demand')),
    press('Увеличить · ' + camera),
  ])
  assert.equal(response.status(), 200)
  assert.equal(response.request().postDataJSON().quantity, 2)
  assert.equal(await qty.inputValue(), '1')
  await pick('19')
  await pick('19')
  await text('Свободно 2 из 2')
  await press('Увеличить · ' + camera)
  assert.equal(await qty.inputValue(), '2')
  await text('На этот срок всё доступно')
  await fit()
  assert(await proceed.isEnabled())
  assert.equal((await author('rental')).total, 0)
  assert.deepEqual(errors, [])
  console.log(engine, '· одновременный остаток, количество без дат и проверка на весь срок · OK')
} finally {
  await browser.close()
}
