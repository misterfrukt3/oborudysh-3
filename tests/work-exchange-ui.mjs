/** Explicit cancellation resets the checklist. Exchange drafts stay with the original unit. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const [member, admin] = await Promise.all(['member', 'admin'].map(actor))
const order = await member('rental/bookings', {
  kind: 'equipment',
  title: 'Проверка обмена',
  org: 'Media BMSTU',
  start: '2027-01-18T09:30:00+03:00',
  end: '2027-01-18T15:00:00+03:00',
  items: { 3: 2 },
})
await admin('rental/booking/' + order.number, { action: 'approve_take', version: order.version })
const work = 'work/' + order.number
const browser = await { chromium, webkit }[engine].launch()
try {
  const phone = engine === 'webkit'
  const page = await browser.newPage({
    viewport: phone ? { width: 390, height: 760 } : { width: 1366, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const errors = []
  let interrupt = false
  page.setDefaultTimeout(12000)
  page.on('pageerror', (error) => errors.push(error.message))
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== site) {
      errors.push('Внешний запрос')
      return route.abort()
    }
    if (interrupt && url.pathname === '/api/v3/' + work + '/photos') return route.abort()
    return route.continue()
  })
  const button = (name, root = page) => root.getByRole('button', { name, exact: true })
  const hit = async (target) => {
    const el = typeof target === 'string' ? button(target) : target
    await el.waitFor()
    await page.waitForTimeout(460) // защита от дубля в той же точке
    if (phone) await el.tap()
    else await el.click()
  }
  const rows = page.locator('.wk-pieces .wk-line')
  const picture = page.locator('.wk-frame img')
  const note = page.getByLabel('Заметка о выдаче')
  const upload = async () => {
    const png = await page.evaluate(() => {
      const canvas = document.createElement('canvas')
      canvas.getContext('2d').fillRect(0, 0, 60, 60)
      return canvas.toDataURL('image/png').split(',')[1]
    })
    await page.locator('.wk-photos input[multiple]').setInputFiles({
      name: 'test.png',
      mimeType: 'image/png',
      buffer: Buffer.from(png, 'base64'),
    })
  }
  await page.goto(site + '/?as=admin#' + work)
  await hit('Сверить и выдать')
  await hit(button('№1', rows.first()))
  await hit('Изменить')
  await hit(rows.last().getByRole('button', { name: /^Убрать / }))
  await note.fill('Отменяемая заметка')
  await hit(page.getByText('Комплектность и состояние', { exact: true }))
  await page.getByLabel('Новое замечание о состоянии').fill('Отменяемое замечание')
  await upload()
  await picture.waitFor()
  await page.reload()
  await hit('Сверить и выдать')
  await picture.waitFor()
  assert.equal(await rows.count(), 1)
  assert.equal(await note.inputValue(), 'Отменяемая заметка')
  assert.equal(await button('№1', rows.first()).getAttribute('aria-pressed'), 'true')
  await hit('Отмена')
  await hit('Сверить и выдать')
  await button('Выдать').waitFor()
  assert.equal(await rows.count(), 2)
  assert.equal(await note.inputValue(), '')
  assert.equal(await page.locator('.wk-numbers [aria-pressed=true]').count(), 0)
  assert(await button('Выдать').isDisabled())
  assert.deepEqual((await admin(work)).staged.issue, [])
  await hit(button('№1', rows.first()))
  await hit(button('№2', rows.last()))
  await hit('Выдать')

  const exchange = button('Заменить')
  const retry = button('Продолжить отправку')
  await hit(exchange.first())
  interrupt = true
  await upload()
  await retry.waitFor()
  interrupt = false
  await hit('Отмена')
  await hit(exchange.last())
  await hit('№3')
  assert.equal(await retry.count(), 0)
  assert(await button('Подтвердить обмен').isDisabled())
  await hit('Отмена')
  await hit(exchange.first())
  await hit(retry)
  await picture.waitFor()
  await hit('Отмена')
  await exchange.first().waitFor()
  await page.reload()
  await hit(exchange.last())
  await button('Подтвердить обмен').waitFor()
  assert.equal(await picture.count(), 0)
  assert(await button('Подтвердить обмен').isDisabled())
  await hit('Отмена')
  await hit(exchange.first())
  await picture.waitFor()
  await hit('№3')
  await hit('Подтвердить обмен')
  await page.getByText('Обмен записан', { exact: true }).waitFor()
  const after = await admin(work)
  assert.deepEqual(
    after.held.map((x) => x.number),
    [2, 3],
  )
  assert.equal(after.log[0].photos.length, 1)
  assert.deepEqual(errors, [])
  console.log(engine, '· отмена сверки, обмен, разрыв связи и восстановление снимка прошли')
} finally {
  await browser.close()
}
