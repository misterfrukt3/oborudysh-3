/** Two cameras of different models on a disposable, local booking server. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const origin = new URL(process.env.BASE_URL).origin
const phone = process.env.TEST_ENGINE === 'webkit'
const member = await actor('member')
const browser = await (phone ? webkit : chromium).launch()
const errors = []
try {
  const page = await browser.newPage({
    viewport: phone ? { width: 360, height: 720 } : { width: 1280, height: 860 },
    isMobile: phone,
    hasTouch: phone,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(18000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (r) => (new URL(r.request().url()).origin === origin ? r.continue() : r.abort()))
  const button = (name) => page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
  const mark = (model) => 'Есть своё · ' + model + ' · Объектив'
  const first = mark('Sony α7 IV')
  const second = mark('Sony α7S III')
  const hit = async (name) => {
    const target = button(name)
    await target.waitFor()
    await target.scrollIntoViewIfNeeded()
    await page.waitForTimeout(460) // taps can share a point after the layout changes
    if (phone) await target.tap()
    else await target.click()
  }
  const save = async (name, expected) => {
    const [response] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith('/rental/draft') && r.request().method() === 'PUT'),
      hit(name),
    ])
    assert.equal(response.status(), 200)
    assert.deepEqual((await member('rental/draft')).data.own, expected)
  }
  const legacy = await member('rental/draft')
  assert.deepEqual(legacy.ownReview, ['lens'])
  assert.deepEqual(legacy.data.own, [])
  await page.goto(origin + '/?as=member#gear-cart')
  const review = page.getByText(/для какой модели есть свой объектив/)
  await review.waitFor()
  assert.equal(await button(first).getAttribute('aria-pressed'), 'false')
  assert.equal(await button(second).getAttribute('aria-pressed'), 'false')
  await save(first, ['lens:1'])
  await review.waitFor({ state: 'hidden' })
  assert.equal((await member('rental/draft')).ownReview, undefined)
  assert.equal(await button(second).getAttribute('aria-pressed'), 'false')
  assert.equal(await page.locator('.gear-fit .gear-match').count(), 0)
  await page.reload()
  assert.equal(await button(first).getAttribute('aria-pressed'), 'true')
  assert.equal(await button(second).getAttribute('aria-pressed'), 'false')
  await save('Уменьшить · Sony α7 IV', [])
  await save('Вернуть', [])
  assert.equal(await button(first).getAttribute('aria-pressed'), 'false')
  await save(second, ['lens:4'])
  await hit('Перейти к оформлению')
  const [submitted] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/rental/bookings') && r.request().method() === 'POST'),
    hit('Отправить заявку'),
  ])
  assert.equal(submitted.status(), 200)
  const path = 'rental/booking/' + (await submitted.json()).number
  const booking = await member(path)
  assert.deepEqual(booking.own, ['lens:4'])
  await hit('Изменить заявку')
  assert.equal(await button(second).getAttribute('aria-pressed'), 'true')
  await hit(first)
  await page.locator('.gear-fit .gear-match').waitFor()
  await member(path, { action: 'edit', version: booking.version, note: 'Другая вкладка' })
  await hit('Сравнить изменения')
  const dialog = page.getByRole('dialog')
  await dialog
    .getByText(/Свой объектив для Sony α7 IV/)
    .first()
    .waitFor()
  const comparison = await dialog.innerText()
  assert(comparison.includes('Свой объектив для Sony α7S III'))
  assert.doesNotMatch(comparison, /lens:|battery:/)
  assert.deepEqual(errors, [])
  console.log(process.env.TEST_ENGINE, '✓ Две камеры, удаление, повторное открытие и сравнение версий')
} finally {
  await browser.close()
}
