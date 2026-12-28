/** No deep links, seeded bookings or backdoor clocks. Every action is in a single WebView. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import {
  engine,
  phone,
  title,
  screen,
  seen,
  tap,
  choose,
  openPicker,
  noStaffTools,
  button,
} from './phone-bridge.mjs'

const browser = await { chromium, webkit }[engine].launch()
async function visit(p, kind) {
  await openPicker(p)
  await tap(p, 'Учебные часы и сброс')
  await screen(p, 'training')
  await tap(p, p.getByRole('button', { name: new RegExp('Техника №1 · ' + kind) }))
  await tap(p, 'Перевести часы')
  await tap(p, 'Открыть бронь по этому визиту')
  await title(p, 'Техника №1')
}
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
    await choose(owner, 'member', 'home')
    await tap(p, p.locator('.launch-gear'))
    await title(p, 'Техника')
    await p.getByRole('searchbox').first().fill('A7M4')
    await tap(p, 'Открыть · Sony α7 IV')
    await title(p, 'Карточка модели')
    await tap(p, 'Добавить в корзину · Sony α7 IV')
    await tap(p, 'Корзина · 1')
    await title(p, 'Корзина')
    await tap(p, p.locator('[data-day="2027-01-19"]'))
    await tap(p, p.locator('[data-day="2027-01-20"]'))
    await seen(p, 'На этот срок всё доступно')
    await tap(p, 'Перейти к оформлению')
    await title(p, 'Детали и отправка')
    await p.locator('#field-title').fill('Учебный репортаж')
    await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
    await tap(p, 'Трансляция')
    await tap(p, 'Отправить заявку')
    await title(p, 'Техника №1')
    await noStaffTools(p)
    assert.equal(owner.writes(), 1)
    await openPicker(p)
    await tap(p, 'Открыть бронь у старшего')
    await title(p, 'Техника №1')
    await tap(p, 'Согласовать и взять')
    await tap(p, p.locator('dialog[open] .primary'))
    await seen(p, 'Согласована')
    console.log(engine, '· корзина → заявка → согласование старшим · OK')
    await visit(p, 'Выдача')
    await tap(p, 'Собрать комплект и выдать')
    await tap(p, 'Сверить и выдать')
    const line = p.locator('.wk-line').first()
    await tap(p, line.getByRole('button', { name: '№1', exact: true }))
    await tap(p, 'Выдать')
    await title(p, 'Сейчас на руках')
    await openPicker(p)
    await tap(p, 'Вернуться · София')
    await p.locator('[data-phone-role="member"]').waitFor()
    await title(p, 'Техника №1')
    await noStaffTools(p)
    await seen(p, 'На руках')
    console.log(engine, '· учебные часы → выдача №1 → карточка автора · OK')
    await visit(p, 'Возврат')
    await tap(p, 'Выдача и приём')
    await title(p, 'Проверка возврата')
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
    await openPicker(p)
    await tap(p, 'Вернуться · София')
    await p.locator('[data-phone-role="member"]').waitFor()
    await title(p, 'Техника №1')
    await noStaffTools(p)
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
