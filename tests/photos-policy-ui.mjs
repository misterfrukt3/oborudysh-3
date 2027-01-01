/** Лимит 1. Выдача, обмен и два приёма одной брони. Только временный сервер из tools.browser_suite. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL).origin
const [member, admin, senior] = await Promise.all(['member', 'admin', 'senior'].map(actor))
const settings = await senior('work/settings')
await senior('work/settings', { ...settings, maximum: 1 }, 'PUT')
const order = await member('rental/bookings', {
  kind: 'equipment',
  title: 'Проверка обязательных снимков',
  org: 'Media BMSTU',
  start: '2027-01-18T09:30:00+03:00',
  end: '2027-01-18T15:00:00+03:00',
  items: { 3: 4 },
})
await admin('rental/booking/' + order.number, { action: 'approve_take', version: order.version })
const work = 'work/' + order.number
const browser = await { chromium, webkit }[engine].launch()
try {
  const phone = engine === 'webkit'
  const page = await browser.newPage({
    viewport: phone ? { width: 360, height: 760 } : { width: 1366, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const errors = []
  page.setDefaultTimeout(15000)
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push([r.status(), new URL(r.url()).pathname])
  })
  await page.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === site) return route.continue()
    errors.push('Внешний запрос')
    return route.abort()
  })
  const button = (name, root = page) => root.getByRole('button', { name, exact: true })
  const hit = async (target) => {
    const el = typeof target === 'string' ? button(target) : target
    await el.waitFor()
    await el.scrollIntoViewIfNeeded()
    await page.waitForTimeout(460) // защита от дубля
    if (phone) await el.tap()
    else await el.click()
  }
  const open = (alias) => page.goto(site + '/?as=' + alias + '#' + work)
  const text = (value) => page.getByText(value, { exact: true })
  const lines = page.locator('.wk-pieces .wk-line')
  const gallery = page.locator('.wk-photos input[multiple]')
  const frames = page.locator('.wk-frame img')
  const counter = (n, limit) => text('Загружено ' + n + ' из ' + limit).waitFor()
  const upload = async (count, first) => {
    const images = await page.evaluate(
      ({ count, first }) => {
        const canvas = document.createElement('canvas')
        const ctx = canvas.getContext('2d')
        return Array.from({ length: count }, (_, i) => {
          ctx.fillStyle = 'rgb(' + (first + i) + ',66,111)'
          ctx.fillRect(0, 0, canvas.width, canvas.height)
          return canvas.toDataURL('image/png').split(',')[1]
        })
      },
      { count, first },
    )
    await gallery.setInputFiles(
      images.map((png, i) => ({
        name: 'sample-' + i + '.png',
        mimeType: 'image/png',
        buffer: Buffer.from(png, 'base64'),
      })),
    )
  }
  const required = async (count, first) => {
    await counter(0, count)
    if (count > 1) await page.getByText('Обычный лимит — 1. Сейчас нужно ' + count + ' фото').waitFor()
    await upload(count, first)
    await counter(count, count)
    await frames.nth(count - 1).waitFor()
    assert.equal(await gallery.count(), 0)
    assert(await page.locator('.wk').evaluate((x) => x.scrollWidth <= x.clientWidth + 2))
  }
  const assignPair = async (label, start, action) => {
    const select = page.getByLabel(label)
    await select.first().selectOption({ index: start })
    assert(await select.last().locator('option').nth(start).isDisabled())
    assert(await button(action).isDisabled())
    await select.last().selectOption({ index: start + 1 })
    assert(await button(action).isEnabled())
  }
  const inspect = async (self) => {
    if (!self) {
      const cables = lines.filter({ hasText: 'Кабель HDMI' })
      assert.equal(await cables.count(), 2)
      for (let i = 0; i < 2; i++) await hit(cables.nth(i).locator('.wk-check'))
    }
    for (let i = 0; i < 2; i++) {
      const row = lines.nth(i)
      await hit(row.locator('.wk-inspect'))
      await row.getByLabel('Есть расхождение').selectOption('damage')
      await row.getByLabel('Что случилось').fill('Сломан разъём')
      await row.getByLabel('Где оставили вещь').fill('На полке')
    }
    if (self) await page.getByText('Общий снимок уже прислал автор.').waitFor()
    await required(self ? 2 : 3, self ? 60 : 40)
    await assignPair('Крупный план повреждения', self ? 1 : 2, 'Зафиксировать результат')
    await hit('Зафиксировать результат')
    await text('Результат сверки записан').waitFor()
    const card = await admin(work)
    assert.equal(card.log[0].photos.length, self ? 2 : 3)
    assert.equal(card.held.length, self ? 0 : 2)
    return card
  }

  await open('admin')
  await hit('Сверить и выдать')
  for (let i = 0; i < 4; i++) {
    const row = lines.nth(i)
    await hit(button('№' + (i + 1), row))
    if (i < 2) {
      await hit(row.getByText('Комплектность и состояние'))
      await row.getByLabel('Новое замечание о состоянии').fill('Потёртость на корпусе')
    }
  }
  await required(2, 10)
  await assignPair('Снимок этой вещи', 1, 'Выдать')
  // После удаления первый кадр не должен молча указывать на второй снимок.
  await hit('Убрать снимок 1')
  await counter(1, 2)
  assert(await button('Выдать').isDisabled())
  await upload(1, 11)
  await text('Этот снимок уже загружен. Выбери другой кадр.').waitFor()
  await counter(1, 2)
  await upload(1, 12)
  await counter(2, 2)
  const replacement = page.getByLabel('Снимок этой вещи').first()
  assert.equal(await replacement.inputValue(), '')
  assert(await replacement.locator('option').nth(1).isDisabled())
  await replacement.selectOption({ index: 2 })
  await hit('Выдать')
  await text('Сейчас на руках').waitFor()
  const issued = (await admin(work)).held
  assert.equal(issued.length, 4)
  assert.notEqual(issued[0].photos[0], issued[1].photos[0])

  await hit(button('Заменить').first())
  await hit('Повреждена')
  await page.getByLabel('Что повреждено').fill('Трещина корпуса')
  await page.getByLabel('Где оставили вещь').fill('В рубке')
  await hit('№5')
  await hit(text('Комплектность и состояние'))
  await page.getByLabel('Новое замечание о состоянии').fill('Царапина на корпусе')
  await required(3, 20)
  assert(await button('Подтвердить обмен').isDisabled())
  await page.getByLabel('Снимок этой вещи').selectOption({ index: 3 })
  await hit('Исправна')
  await page.getByText('Сейчас можно оставить до 2 фото.').waitFor()
  assert(await button('Подтвердить обмен').isDisabled())
  await hit('Повреждена')
  await page.reload()
  await hit(button('Заменить').first())
  await counter(3, 3)
  await hit('Подтвердить обмен')
  await text('Обмен записан').waitFor()
  assert.equal((await admin(work)).log[0].photos.length, 3)

  // Сверка количества остаётся общей. Замечание и фото относятся к конкретному кабелю.
  await hit('Выдать ещё')
  await hit(page.locator('.wk-picker button').filter({ hasText: 'Кабель HDMI' }))
  await hit(button('+', page.locator('.wk-line')))
  await hit('Сверить количество')
  await hit(text('Комплектность и состояние'))
  const remarks = page.getByLabel('Новое замечание о состоянии')
  await remarks.first().fill('Потёртость на штекере')
  await remarks.last().fill('След на оплётке')
  await required(2, 30)
  await assignPair('Снимок этой вещи', 1, 'Выдать ещё')
  await hit('Выдать ещё')
  await text('Довыдача записана. Нужно согласование').waitFor()
  const cables = (await admin(work)).held.filter((u) => u.model === 19)
  assert.deepEqual(
    cables.map((u) => u.number),
    [null, null],
  )
  assert.equal(new Set(cables.flatMap((u) => u.photos)).size, 2)

  const partial = await inspect(false)
  await admin(work, {
    action: 'permit',
    version: partial.version,
    place: 'Рубка',
    until: '2027-01-18T14:00:00+03:00',
  })
  await open('member')
  await upload(2, 50)
  await page.getByText('Можно добавить ещё 1 фото.').waitFor()
  await required(1, 50)
  await hit('Отправить на проверку')
  await text('Фото от автора').waitFor()
  await open('admin')
  const final = await inspect(true)
  assert.equal(final.issues.length, 5)
  assert.deepEqual(errors, [])
  console.log(engine, '· лимит 1, замена фото, выдача, обмен, довыдача, частичный приём и фото автора · OK')
} finally {
  await browser.close()
}
