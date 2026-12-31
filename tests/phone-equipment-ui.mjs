/** No deep links, seeded bookings or backdoor clocks. Every action is in a single WebView. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { engine, phone, seen, tap, choose, button } from './phone-bridge.mjs'
import { issue, showHolder, checkReturn } from './phone-equipment-flow.mjs'

const browser = await { chromium, webkit }[engine].launch()
async function shot(p) {
  const picture = await p.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 140
    canvas.height = 115
    const context = canvas.getContext('2d')
    context.fillStyle = '#efe8ff'
    context.fillRect(0, 0, 140, 115)
    context.fillStyle = '#552687'
    context.fillRect(18, 30, 104, 68)
    context.fillStyle = 'white'
    context.fillRect(60, 47, 43, 35)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  await p
    .locator('.wk-photos input[type=file][multiple]')
    .first()
    .setInputFiles({
      name: 'practice.png',
      mimeType: 'image/png',
      buffer: Buffer.from(picture, 'base64'),
    })
  await p.locator('.wk-frame img').first().waitFor()
}
try {
  const owner = await phone(browser, 'owner', 390, 'dark')
  const { p } = owner
  p.setDefaultTimeout(12000)
  try {
    await issue(owner)
    await showHolder(p)
    await seen(p, 'На руках')
    console.log(engine, '· учебные часы → выдача №1 → карточка автора · OK')
    await checkReturn(p)
    await tap(p, p.locator('.wk-check').first())
    assert(await button(p, 'Принять комплект').isDisabled())
    await shot(p)
    await tap(p, 'Убрать снимок 1')
    await p.locator('.wk-frame').waitFor({ state: 'detached' })
    assert(await button(p, 'Принять комплект').isDisabled())
    await tap(p, 'Добавить учебный снимок')
    const sample = p.locator('.wk-frame img')
    await sample.waitFor()
    assert.equal(
      await sample.evaluate(async (img) => {
        await img.decode()
        return img.naturalWidth
      }),
      560,
    )
    await tap(p, 'Принять комплект')
    await seen(p, 'Проверка завершена. Бронь закрыта.')
    await showHolder(p)
    await seen(p, 'Завершена')
    await choose(owner, 'self', 'intro')
    await owner.check()
    assert.equal(owner.writes(), 1)
    console.log(engine, '· возврат с образцом фото → закрытие → автор → личный профиль · OK')
  } catch (error) {
    // Only the synthetic, offline page is available in this test.
    await p
      .screenshot({ path: 'tmp/phone-equipment-' + engine + '.png', animations: 'disabled' })
      .catch(() => {})
    console.log(
      'Последний экран',
      await p
        .locator('[data-screen]')
        .first()
        .getAttribute('data-screen', { timeout: 1000 })
        .catch(() => '-'),
    )
    throw error
  }
} finally {
  await browser.close()
}
