/** 01.09, 02.03. Isolated editor, onboarding and member pages. No remote content. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const origin = new URL(process.env.BASE_URL).origin
const engine = process.env.TEST_ENGINE
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: typeof name === 'string' })
const press = (p, name) => button(p, name).press('Enter')
const answer = 'Ориентируйся по фото.\nПодробности в видео.'
const question = 'Где вход в студию?'
const title = 'Табличка у входа'
const link = 'https://пример.рф/plan?floor=6#626'
const video = 'https://video.example.org/watch/626'
const saveName = 'Сохранить настройки'
async function open(who, route, width, colorScheme) {
  const page = await browser.newPage({
    viewport: { width, height: width < 400 ? 650 : 850 },
    isMobile: width < 400,
    hasTouch: width < 400,
    colorScheme,
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(9000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.context().route('**/*', (r) => {
    if (new URL(r.request().url()).origin === origin) return r.continue()
    errors.push('Внешняя загрузка ' + r.request().url())
    return r.abort()
  })
  await page.goto(origin + '/?as=' + who + '#' + route)
  return page
}
async function fit(p) {
  const overflow = await p.evaluate(() =>
    Array.from(
      document.querySelectorAll(
        'body,.work,.settings-edit,.help-editor,.help-edit-card,.help-edit-item,.help-edit-summary,dialog,.modal-body,.help-question,.help-materials,.help-external,.help-photo,.help-add-material,.sticky-action,button',
      ),
    )
      .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 2)
      .map((e) => [e.className, e.scrollWidth, e.clientWidth]),
  )
  assert.deepEqual(overflow, [])
}
async function save(p) {
  assert(await button(p, saveName).isEnabled(), await p.locator('.sticky-action').innerText())
  const response = p.waitForResponse(
    (r) => r.request().method() === 'PUT' && r.url().endsWith('/api/v3/settings'),
  )
  await press(p, saveName)
  const result = await (await response).json()
  assert(result.ok)
  await p.locator('.settings-edit:not([data-unsaved])').waitFor()
  return result
}
async function selectedStage(p, hint) {
  const stage = p.getByRole('combobox', { name: 'Этап брони', exact: true })
  const label = p.locator('.help-stage-current')
  const mark = p.locator('.help-stage-edited')
  const title = 'Студия закрыта · время начала прошло'
  await stage.selectOption('studioStarted')
  assert.equal(await mark.count(), 0)
  await hint.fill('Уточни у администратора, когда студия снова откроется.')
  assert.equal(await stage.locator('option:checked').innerText(), title + ' · изменено')
  if (p.viewportSize().width === 320) {
    await label.scrollIntoViewIfNeeded()
    assert.equal(await label.innerText(), title)
    assert.equal(await mark.innerText(), 'изменено')
    assert(await mark.isVisible())
    // Both lines must fit and route a tap to the native picker.
    assert(
      await stage.evaluate((select) => {
        const current = select.nextElementSibling
        const range = document.createRange()
        range.selectNodeContents(current.firstChild)
        const lines = [...range.getClientRects()]
        return (
          lines.length > 1 &&
          current.scrollWidth <= current.clientWidth + 1 &&
          lines.every((r) => document.elementFromPoint(r.left + 5, r.top + r.height / 2) === select)
        )
      }),
    )
  } else {
    assert(!(await label.isVisible()) && !(await mark.isVisible()))
    assert.equal(await stage.evaluate((el) => getComputedStyle(el).opacity), '1')
  }
  await press(p, 'Вернуть стандартный текст')
  assert.equal(await mark.count(), 0)
  await stage.selectOption('pending')
}
// A sample door sign, also available in a clean checkout without local branding.
async function doorSign(p, room) {
  const image = await p.evaluate((number) => {
    const canvas = document.createElement('canvas')
    canvas.width = 640
    canvas.height = 360
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#e2ddd6'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.fillStyle = number === 626 ? '#452185' : '#145646'
    ctx.fillRect(110, 67, 420, 226)
    ctx.fillStyle = '#fff'
    ctx.textAlign = 'center'
    ctx.font = 'bold 34px sans-serif'
    ctx.fillText('СТУДИЯ', 320, 132)
    ctx.font = 'bold 104px sans-serif'
    ctx.fillText(String(number), 320, 248)
    return canvas.toDataURL('image/png').split(',')[1]
  }, room)
  return { name: 'studio-' + room + '.png', mimeType: 'image/png', buffer: Buffer.from(image, 'base64') }
}
async function picture(p, file, replace = false) {
  const before = await p.locator('.help-photo img').count()
  const pending = p.waitForEvent('filechooser')
  await press(p, replace ? 'Заменить фото' : 'Добавить фото')
  await (await pending).setFiles(file)
  if (replace) await p.locator('.help-photo img').first().waitFor()
  else await p.locator('.help-photo img').nth(before).waitFor()
  await p.locator('.settings-edit:not([data-pending])').waitFor()
}
async function sizeLimit(p) {
  // A local, deterministic noise sample exercises the real canvas and exact encoded body limit.
  const source = await p.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 1110
    const ctx = canvas.getContext('2d')
    const pixels = ctx.createImageData(canvas.width, canvas.height)
    let seed = 41
    for (let i = 0; i < pixels.data.length; i += 4) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
      pixels.data[i] = seed >>> 24
      pixels.data[i + 1] = (seed >>> 16) & 255
      pixels.data[i + 2] = (seed >>> 8) & 255
      pixels.data[i + 3] = 255
    }
    ctx.putImageData(pixels, 0, 0)
    return canvas.toDataURL('image/jpeg', 0.95).split(',')[1]
  })
  const file = { name: 'sample.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(source, 'base64') }
  for (let i = 0; i < 4; i++) await picture(p, file)
  await p.getByText(/Больше 4 МиБ/).waitFor()
  assert(await button(p, saveName).isDisabled())
  await fit(p)
  for (let i = 5; i >= 2; i--) await press(p, 'Убрать материал ' + i)
  assert(await button(p, saveName).isEnabled())
  assert.equal(await p.getByLabel('Подпись к фото').inputValue(), title)
}

async function longFields(p) {
  const full = 'Я'.repeat(1500)
  await press(p, 'Добавить вопрос')
  for (const label of ['Категория', 'Вопрос', 'Ответ']) {
    await p.getByLabel(label, { exact: true }).fill(full)
  }
  await press(p, 'Добавить ссылку')
  await p.getByLabel('Адрес страницы').fill(link)
  await p.getByLabel('Текст ссылки').fill('Л'.repeat(120))
  await fit(p)
  await save(p)
  const viewer = await open('new', '', 320, 'light')
  await press(viewer, 'Помощь')
  const dialog = viewer.getByRole('dialog', { name: 'Помощь' })
  await dialog.getByRole('searchbox').fill('Я'.repeat(100))
  await dialog.locator('.help-question summary').press('Enter')
  await dialog.getByRole('link', { name: /Открыть ссылку/ }).waitFor()
  await fit(viewer)
  assert.equal(await dialog.locator('.help-question p').textContent(), full)
  await viewer.close()
}

async function inspect(width, theme) {
  const p = await open('new', '', width, theme)
  let fetched = 0
  p.on('request', (r) => {
    if (r.url().includes('/help/photos/')) fetched++
  })
  await press(p, 'Помощь')
  const dialog = p.getByRole('dialog', { name: 'Помощь' })
  await press(dialog, 'Студия 626')
  await dialog.getByRole('searchbox').fill('ТАБЛИЧКА')
  assert.equal(await dialog.locator('.help-question').count(), 1)
  assert.equal(fetched, 0)
  await dialog.getByText(question, { exact: true }).click()
  const img = dialog.getByRole('img', { name: title })
  await img.waitFor()
  assert.equal(fetched, 1)
  assert(
    await img.evaluate(async (el) => {
      await el.decode()
      return el.naturalWidth > 0 && el.src.startsWith('data:image/jpeg;base64,')
    }),
  )
  assert.equal(await dialog.locator('.help-question p').textContent(), answer)
  assert.equal(await dialog.locator('iframe,video,embed,object').count(), 0)
  for (const [name, url] of [
    [/Смотреть видео/, video],
    [/Открыть ссылку/, link],
  ]) {
    const a = dialog.getByRole('link', { name })
    assert.equal(await a.getAttribute('href'), new URL(url).href)
    assert.equal(await a.getAttribute('target'), '_blank')
    assert.equal(await a.getAttribute('rel'), 'noopener noreferrer')
    assert.equal(await a.getAttribute('referrerpolicy'), 'no-referrer')
    assert((await a.innerText()).includes(new URL(url).hostname))
  }
  await fit(p)
  await dialog.getByRole('link', { name: /Открыть ссылку/ }).scrollIntoViewIfNeeded()
  await p.screenshot({ path: 'tmp/help-read-' + engine + '-' + width + '.png' })
  await p.close()
}
try {
  const p = await open('senior', 'settings/help', engine === 'webkit' ? 320 : 1280, 'dark')
  await press(p, 'Добавить вопрос')
  await p.getByLabel('Категория', { exact: true }).fill('Студия 626')
  await p.getByLabel('Вопрос', { exact: true }).fill(question)
  await p.getByLabel('Ответ', { exact: true }).fill(answer)
  await picture(p, await doorSign(p, 626))
  await p.getByLabel('Подпись к фото').fill(title)
  await sizeLimit(p)
  await press(p, 'Добавить видео')
  await p.getByLabel('Название видео').fill('Экскурсия по залу')
  await p.getByLabel('Ссылка на видео').fill('http://127.0.0.1')
  assert(await button(p, saveName).isDisabled())
  await p.getByLabel('Ссылка на видео').fill(video)
  await press(p, 'Добавить ссылку')
  await p.getByLabel('Адрес страницы').fill(link)
  await p.getByLabel('Текст ссылки').fill('План этажа')
  await fit(p)
  await p.screenshot({ path: 'tmp/help-edit-' + engine + '.png' })
  await press(p, 'Подсказки к броням')
  const hint = p.getByLabel(/^Текст подсказки/)
  await selectedStage(p, hint)
  assert.match(await hint.inputValue(), /\{кто\}/)
  await hint.fill('Убрали обязательную метку')
  assert(await button(p, saveName).isDisabled())
  await hint.fill('Ожидаем решения {кто}. Срок пока неизвестен.')
  await p.getByText('Ожидаем решения старшего администратора. Срок пока неизвестен.').waitFor()
  await fit(p)
  const first = await save(p)
  assert.equal(first.helpPhotoIds.length, 1)
  const member = await actor('member')
  const booking = await member('rental/bookings', {
    kind: '626',
    start: '2027-01-19T14:35:00+03:00',
    end: '2027-01-19T16:17:00+03:00',
    title: 'Пример',
    org: 'Media BMSTU',
  })
  const viewer = await open('member', 'booking/' + booking.number, 390, 'light')
  await viewer
    .getByText(/Ожидаем решения (старшего )?администратора\. Срок пока неизвестен\./)
    .first()
    .waitFor()
  await viewer.close()
  await inspect(320, 'dark')
  await inspect(1280, 'light')
  await press(p, 'Вернуть стандартный текст')
  assert.match(await hint.inputValue(), /Ждём решения/)
  assert.equal((await save(p)).helpPhotoIds, undefined)
  await p.reload()
  await press(p, /Где вход в студию/)
  assert.equal(await p.getByLabel('Ссылка на видео').inputValue(), video)
  await p.getByRole('img', { name: title }).waitFor()
  await picture(p, await doorSign(p, 628), true)
  await press(p, 'Убрать материал 2')
  assert.equal(await p.getByLabel('Ссылка на видео').count(), 0)
  const second = await save(p)
  assert.notDeepEqual(second.helpPhotoIds, first.helpPhotoIds)
  const info = (await member('bootstrap')).config.help.at(-1)
  assert.deepEqual(
    info.materials.map((m) => m.kind),
    ['photo', 'link'],
  )
  assert.equal(info.materials[0].photo, second.helpPhotoIds[0])
  assert.match((await member('rental/booking/' + booking.number)).next, /Ждём решения/)
  await press(p, 'Убрать вопрос')
  await press(p, 'Да, убрать вопрос')
  await save(p)
  assert(!(await member('bootstrap')).config.help.some((item) => item.question === question))
  await longFields(p)
  await p.close()
  assert.deepEqual(errors, [])
  console.log(engine, '· фото, видео, ссылки, поиск до регистрации, правка и сброс подсказок · OK')
} finally {
  await browser.close()
}
