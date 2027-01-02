/** Isolated browser checks. Real room photos and role changes, synthetic Telegram portrait bytes. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const browser = await { chromium, webkit }[engine].launch()
const phone = engine === 'webkit'
const scheme = process.env.TEST_SCHEME || (phone ? 'dark' : 'light')
const errors = []
const api = '/api/v3/'
const [senior, second, member] = await Promise.all(['senior', 'second', 'member'].map(actor))
const person = 'people/' + (await member('bootstrap')).me.id
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
async function hit(parent, name) {
  const b = button(parent, name)
  await b.waitFor()
  await b.scrollIntoViewIfNeeded()
  if (phone) {
    await b.page().waitForTimeout(460)
    await b.tap()
  } else await b.press('Enter')
}
async function open(role, path) {
  const page = await browser.newPage({
    viewport: phone ? { width: 360, height: 780 } : { width: 1366, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: scheme,
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(15000)
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push([r.status(), new URL(r.url()).pathname])
  })
  await page.route('**/*', (r) => {
    const url = new URL(r.request().url())
    if (url.origin === site.origin) return r.continue()
    errors.push('Внешний запрос')
    return r.abort()
  })
  if (path) await go(page, role, path)
  return page
}
const go = (page, role, path) => page.goto(site.origin + '/?as=' + role + '#' + path)
const refresh = (page) => page.evaluate(() => window.dispatchEvent(new Event('online')))
async function frame(page, name, target) {
  await target.scrollIntoViewIfNeeded()
  assert(await target.evaluate((el) => el.scrollWidth <= el.clientWidth + 2))
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2))
  if (process.env.PILOT_PHOTO_SHOTS === '1')
    await page.screenshot({ path: 'tmp/pilot-photos-' + engine + '-' + scheme + '-' + name + '.png' })
}
async function image(page, color, room) {
  // Synthetic test cards are distinguishable in screenshots even without colour.
  return page.evaluate(
    ({ color, room }) => {
      const canvas = document.createElement('canvas')
      canvas.width = room ? 480 : 270
      canvas.height = 270
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = color
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.fillStyle = 'white'
      ctx.textAlign = 'center'
      if (room) {
        ctx.font = 'bold 84px sans-serif'
        ctx.fillText(room, 240, 145)
        ctx.font = '20px sans-serif'
        ctx.fillText('Учебный снимок', 240, 188)
      } else {
        for (const [y, radius] of [
          [92, 48],
          [260, 100],
        ]) {
          ctx.beginPath()
          ctx.arc(135, y, radius, 0, 2 * Math.PI)
          ctx.fill()
        }
      }
      return canvas.toDataURL(room ? 'image/png' : 'image/jpeg')
    },
    { color, room },
  )
}
const thumb = (page, room) => button(page, 'Открыть фото студии ' + room).locator('img')
async function pick(page, label, content) {
  const [dialog] = await Promise.all([page.waitForEvent('filechooser'), hit(page, label)])
  await dialog.setFiles({
    name: 'temporary-studio.png',
    mimeType: 'image/png',
    buffer: Buffer.from(content.split(',')[1], 'base64'),
  })
}
async function published(page, room, expected) {
  const img = thumb(page, room)
  await img.waitFor()
  await img.evaluate((el) => el.decode())
  assert.equal(await img.getAttribute('src'), expected)
  assert.equal(await page.locator('.studio-photo img').count(), 1)
  await frame(page, 'studio-' + room, img)
}
async function publish(page, room, src, replace = false) {
  const modal = page.getByRole('dialog')
  await pick(page, replace ? 'Заменить фото' : 'Добавить фото', src)
  await modal.getByAltText('Новое фото студии ' + room).waitFor()
  await frame(page, 'publish-' + room, modal)
  await hit(modal, 'Опубликовать фото')
  await modal.waitFor({ state: 'hidden' })
  const { photos } = await member('rental/policy')
  const saved = await member('rental/studios/' + room + '/photo/' + photos[room].version)
  await published(page, room, saved.image)
  return saved.image
}
async function rooms() {
  const page = await open('senior', 'schedule/626')
  const modal = page.getByRole('dialog')
  const red = await image(page, '#ad3e36', '626')
  const blue = await image(page, '#234690', '628')
  await button(page, 'Добавить фото').waitFor()
  await page.getByLabel('Как найти').fill('Новый маршрут 626')
  await pick(page, 'Добавить фото', 'data:image/png;base64,YnJva2Vu')
  await page.getByText(/Не удалось открыть фото/).waitFor()
  await pick(page, 'Добавить фото', red)
  await hit(modal, 'Отмена')
  assert.equal((await member('rental/policy')).photos['626'].available, false)
  const first = await publish(page, '626', red)
  assert.equal(await page.getByLabel('Как найти').inputValue(), 'Новый маршрут 626')
  assert.notEqual((await member('rental/policy')).data['626'].location, 'Новый маршрут 626')
  await hit(page, 'Студия 628')
  await thumb(page, '626').waitFor({ state: 'detached' })
  const other = await publish(page, '628', blue)
  assert.notEqual(first, other)
  await hit(page, 'Студия 626')
  await published(page, '626', first)
  const visitor = await open('member', 'studio/626')
  await published(visitor, '626', first)
  await hit(visitor, 'Открыть фото студии 626')
  const zoom = visitor.getByRole('dialog')
  assert.equal(await zoom.locator('img').getAttribute('src'), first)
  await frame(visitor, 'zoom', zoom)
  await hit(zoom, 'Закрыть')
  await hit(visitor, 'Студия 628')
  await published(visitor, '628', other)
  await button(visitor, 'Рассмотреть план студии').waitFor()
  assert.equal(await button(visitor, 'Заменить фото').count(), 0)
  // Hold a real response for 626 until the visitor has moved back to 628.
  const delayed = site.origin + api + 'rental/studios/626/photo/1'
  const release = Promise.withResolvers()
  await visitor.route(
    delayed,
    async (route) => {
      const response = await route.fetch()
      await release.promise
      await route.fulfill({ response })
    },
    { times: 1 },
  )
  await Promise.all([visitor.waitForRequest(delayed), hit(visitor, 'Студия 626')])
  await hit(visitor, 'Студия 628')
  await published(visitor, '628', other)
  const late = visitor.waitForResponse(delayed)
  release.resolve()
  await late
  await published(visitor, '628', other)
  // A failed optional photo stays local and offers an explicit retry.
  await visitor.route(delayed, (route) => route.abort(), { times: 1 })
  await hit(visitor, 'Студия 626')
  await hit(visitor, 'Загрузить фото студии ещё раз')
  await published(visitor, '626', first)
  const next = await publish(page, '626', await image(page, '#267442', '626 · 2'), true)
  assert.notEqual(next, first)
  await refresh(visitor)
  await visitor.waitForFunction((src) => document.querySelector('.studio-photo img')?.src === src, next)
  // A stale local selection may not silently overwrite another senior's photo.
  await pick(page, 'Заменить фото', blue)
  await button(modal, 'Опубликовать фото').waitFor()
  await second('rental/studios/626/photo', { version: 2, image: red }, 'PUT')
  await refresh(page)
  await modal.getByText(/Коллега уже изменил фото/).waitFor()
  assert(await button(modal, 'Опубликовать фото').isDisabled())
  await hit(modal, 'Отмена')
  await hit(page, 'Удалить фото')
  await hit(modal, 'Удалить фото')
  await button(page, 'Добавить фото').waitFor()
  await refresh(visitor)
  await visitor.locator('.studio-photo img').waitFor({ state: 'detached' })
  await button(visitor, 'Рассмотреть план студии').waitFor()
  await hit(visitor, 'Студия 628')
  await published(visitor, '628', other)
  assert.equal((await member('rental/policy')).photos['626'].available, false)
  await visitor.close()
  await page.close()
}
async function interruptedPortrait() {
  const page = await open()
  const subject = site.origin + api + person
  const gate = Promise.withResolvers()
  let requests = 0
  // Simulate an administrator with a pending handoff. No role change is submitted.
  await page.route(subject, async (route) => {
    const response = await route.fetch()
    const card = await response.json()
    card.hasTelegramPhoto = true
    card.staff = 'admin'
    card.impact.jobs = [
      { key: 'demo', title: 'Встреча', at: card.registeredAt, private: false, route: 'home', except: [] },
    ]
    await route.fulfill({ response, json: card })
  })
  await page.route(subject + '/photo/*', async (route) => {
    requests++
    await gate.promise
    await route.abort()
  })
  await go(page, 'senior', person)
  await hit(page, 'Изменить административные права')
  const modal = page.getByRole('dialog')
  const save = button(modal, 'Сохранить права')
  const role = modal.getByLabel('Полномочия')
  await role.selectOption('none')
  await modal.getByLabel('Срочно снять права и вернуть дела в очередь').check()
  assert(await save.isEnabled())
  await role.selectOption('senior')
  const pending = modal.getByText('Загружаем фото участника…')
  await pending.waitFor()
  assert(await save.isDisabled())
  await page.evaluate(() => {
    window.addEventListener('ob3-disconnected', () => (window.photoDisconnected = true))
  })
  gate.resolve()
  await pending.waitFor({ state: 'detached' })
  assert(await save.isEnabled())
  assert((await modal.locator('.avatar').innerText()).trim())
  assert.equal(await modal.locator('.avatar img').count(), 0)
  assert.equal(requests, 1)
  assert(!(await page.evaluate(() => window.photoDisconnected)))
  await page.close()
}
async function portraits() {
  // Only this fixture adapts the two portrait responses. Do not fetch any remote image.
  const page = await open()
  let photo
  let gate
  let requests = 0
  const subject = site.origin + api + person
  await page.route(subject, async (r) => {
    const response = await r.fetch()
    const card = await response.json()
    assert(!card.photo)
    await r.fulfill({ response, json: { ...card, hasTelegramPhoto: true } })
  })
  await page.route(subject + '/photo/*', async (r) => {
    requests++
    if (gate) await gate.promise
    await r.fulfill({ json: { image: photo || null } })
  })
  await go(page, 'admin', 'people')
  await page.locator('.list-item .avatar').first().waitFor()
  assert.equal(requests, 0)
  const face = page.locator('.detail > .facts .avatar')
  await Promise.all([page.waitForResponse(subject + '/photo/*'), go(page, 'admin', person)])
  await face.waitFor()
  assert((await face.innerText()).trim())
  assert.equal(await face.locator('img').count(), 0)
  photo = await image(page, '#734f8e')
  await page.reload()
  await face.locator('img').waitFor()
  assert.equal(await face.locator('img').getAttribute('src'), photo)
  assert.equal(await page.locator('.list-item .avatar img').count(), 0)
  assert.equal(await button(page, 'Изменить административные права').count(), 0)
  await frame(page, 'card', face)
  const previous = requests
  gate = Promise.withResolvers()
  await go(page, 'senior', person)
  await hit(page, 'Изменить административные права')
  const modal = page.getByRole('dialog')
  await modal.getByText('Загружаем фото участника…').waitFor()
  assert(await button(modal, 'Сохранить права').isDisabled())
  gate.resolve()
  const active = modal.locator('.avatar img')
  await active.waitFor()
  const total = requests
  assert(await button(modal, 'Сохранить права').isEnabled())
  assert.equal(await active.getAttribute('src'), photo)
  assert.equal(total, previous + 1)
  await frame(page, 'rights', modal)
  assert(
    await page.evaluate(
      () => !/data:image|userpic/.test(JSON.stringify([localStorage, sessionStorage, history.state])),
    ),
  )
  const staff = 'people/' + (await senior('bootstrap')).me.id
  const card = await second(staff)
  await second(staff + '/actions', {
    version: card.version,
    action: 'rights',
    staff: 'none',
    head: false,
    reason: 'Учебный отзыв прав',
  })
  await refresh(page)
  await page.waitForURL((url) => url.hash === '#home')
  await modal.waitFor({ state: 'detached' })
  assert.equal(await page.locator('.detail .avatar img').count(), 0)
  assert(!(await page.content()).includes(photo))
  assert.equal(requests, total)
  await page.close()
}
try {
  await rooms()
  await interruptedPortrait()
  await portraits()
  assert.deepEqual(errors, [])
  console.log(
    engine,
    scheme,
    phone ? 'телефон' : 'ПК',
    '· фото 626/628, независимая замена, отзыв прав и инициалы проверены',
  )
} finally {
  await browser.close()
}
