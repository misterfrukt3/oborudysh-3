import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { resolve, relative } from 'node:path'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
async function open(actor, route, width = 390, origin = site) {
  const page = await browser.newPage({
    viewport: { width, height: width < 360 ? 680 : 880 },
    hasTouch: width < 600,
    isMobile: width < 600,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('response', (r) => {
    if (r.status() >= 500) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.route('**/*', (r) =>
    new URL(r.request().url()).origin === origin.origin ? r.continue() : r.abort(),
  )
  await page.goto(new URL('/?as=' + actor + '#' + route, origin).href)
  await page.locator('[data-screen]').first().waitFor()
  return page
}
async function fit(p) {
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.tk,.tk-detail-wrap,.tk-compose,.tk-thread,.tk-upload,.tk-reader,.tk-msg,.tk-pending,dialog[open],.modal-body',
      ),
    ]
      .filter((x) => x.scrollWidth - x.clientWidth > 2 && x.clientWidth > 0)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [], p.url())
}
async function shot(p, kind) {
  if (!process.env.TALK_MEDIA_OUTPUT) return
  const dir = resolve(process.env.TALK_MEDIA_OUTPUT)
  assert(!relative(resolve('tmp'), dir).startsWith('..'))
  await p.screenshot({ path: resolve(dir, engine.name() + '-' + kind + '.png') })
}
async function toggle(p) {
  const picker = p.locator('details.tk-upload')
  await picker.waitFor()
  if ((await picker.getAttribute('open')) === null) await picker.locator('summary').click()
}
async function pick(p, input, items) {
  // Opening the bottom panel moves the file button under its previous summary.
  await p.waitForTimeout(460)
  const filechooser = p.waitForEvent('filechooser')
  await button(p, input).click()
  await (await filechooser).setFiles(items)
}
async function send(p, label, path) {
  // Allow the shell's 420 ms protection after a control moves under a pointer.
  await p.waitForTimeout(460)
  const response = p.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      new URL(r.url()).pathname === '/api/v3/talk/' + path &&
      r.request().postDataJSON().action !== 'read',
  )
  await button(p, label).click()
  const r = await response
  assert(r.ok(), r.status() + ' ' + label)
  return await r.json()
}
async function show(p) {
  await p.waitForTimeout(460)
  const photo = button(p, 'Открыть фото 1').first()
  await photo.scrollIntoViewIfNeeded()
  await photo.click()
  const img = p.getByRole('dialog').getByRole('img', { name: 'Фото из переписки' })
  await img.waitFor()
  assert.deepEqual(
    await img.evaluate(async (x) => {
      await x.decode()
      return [x.naturalWidth, x.naturalHeight]
    }),
    [1600, 800],
  )
  await p.waitForTimeout(460)
  await button(p, 'Увеличить').click()
  await button(p, 'Показать целиком').waitFor()
  assert(await p.locator('.tk-viewport').evaluate((x) => x.scrollWidth > x.clientWidth))
  await fit(p)
  await p.waitForTimeout(460)
  await button(p, 'Показать целиком').click()
  await button(p, 'Закрыть').last().click()
}
async function broadcast(origin, file, connected) {
  const page = await open('senior', 'broadcasts', connected ? 1366 : 320, origin)
  const text = connected ? 'Учебный кадр '.repeat(85).trim() : 'Открытый показ студии'
  await page.getByLabel('Сообщение', { exact: true }).fill(text)
  await button(page, 'Всем').click()
  assert.equal(await page.getByText(/Тестовые фото/).count(), connected ? 0 : 1)
  await toggle(page)
  await pick(page, connected ? 'Выбрать фото' : 'Камера', connected ? [file, file] : file)
  await page.getByAltText('Выбрано фото ' + (connected ? 2 : 1)).waitFor()
  assert.equal(await page.getByText(/Тестовые фото/).count(), 0)
  assert.equal(await page.evaluate(() => JSON.stringify(sessionStorage).includes('data:image/')), false)
  await fit(page)
  await send(page, 'Посмотреть получателей', 'broadcasts')
  await page.getByAltText('Фото рассылки 1').waitFor()
  await page.locator('.tk-audience input').last().uncheck()
  const result = await send(page, 'Пересчитать список', 'broadcasts')
  await page.getByText('№' + result.number, { exact: true }).waitFor()
  await page.getByAltText('Фото рассылки ' + (connected ? 2 : 1)).waitFor()
  await page.waitForFunction(() =>
    [...document.querySelectorAll('.tk-post img')].every((x) => x.complete && x.naturalWidth === 240),
  )
  await page.locator('.tk-post .tk-pics').scrollIntoViewIfNeeded()
  assert.equal(await page.locator('.tk-audience input:not(:checked)').count(), 1)
  await fit(page)
  await shot(page, connected ? 'broadcast-pc' : 'broadcast-mobile')
  await page.waitForTimeout(460)
  await button(page, 'Перейти к отправке').click()
  const modal = page.getByRole('dialog')
  await modal
    .getByText(connected ? 'Отправить в Telegram?' : 'Отправить на стенде?', { exact: true })
    .waitFor()
  await fit(page)
  if (connected) {
    assert((await modal.innerText()).includes('Фото · 2'))
    assert(!(await modal.innerText()).includes('не будут'))
    await button(page, 'Отмена').click()
  } else {
    await send(page, 'Подтвердить отправку', 'broadcasts/' + result.number)
    await page.getByText('Результат рассылки', { exact: true }).waitFor()
    const retry = button(page, 'Повторить для неуспешных')
    await retry.waitFor()
    await page.waitForTimeout(460)
    await retry.click()
    await modal.getByText('Повторить недоставленные?', { exact: true }).waitFor()
    assert((await modal.innerText()).includes('Получателей · 1. Фото · 1.'))
    const submitted = page.waitForRequest(
      (r) =>
        r.method() === 'POST' && new URL(r.url()).pathname === '/api/v3/talk/broadcasts/' + result.number,
    )
    await send(page, 'Подтвердить отправку', 'broadcasts/' + result.number)
    const retried = (await submitted).postDataJSON()
    assert.equal(retried.action, 'retry')
    assert.equal(retried.retryIds.length, 1)
    await retry.waitFor({ state: 'detached' })
    await button(page, 'К рассылкам').click()
    await page.getByLabel('Сообщение', { exact: true }).waitFor()
    assert.equal(await page.getByLabel('Сообщение', { exact: true }).inputValue(), '')
    const receiver = await open('member', 'talk', 390)
    await button(receiver, 'Личный чат с ботом').click()
    await receiver.getByRole('dialog').getByText(text, { exact: true }).waitFor()
    await receiver.getByAltText('Фото рассылки 1').waitFor()
    await fit(receiver)
    await receiver.close()
  }
  await page.close()
}
try {
  const guest = await open('anna', 'ask', 320)
  const png = await guest.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 1900
    canvas.height = 950
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#15364b'
    ctx.fillRect(0, 0, 1900, 950)
    ctx.fillStyle = '#e3f6ad'
    ctx.fillRect(220, 190, 420, 525)
    ctx.fillStyle = '#fefefe'
    ctx.font = 'bold 92px sans-serif'
    ctx.fillText('КАМЕРА 02', 756, 520)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  const file = { name: 'private-name.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') }
  await guest.getByRole('combobox', { name: 'Тема' }).selectOption('other')
  await guest.getByLabel('Что случилось?').fill('Нужна помощь с подключением.')
  await toggle(guest)
  await pick(guest, 'Камера', file)
  await guest.getByAltText('Выбрано фото 1').waitFor()
  await fit(guest)
  await guest.getByLabel('Отправить анонимно').check()
  assert.equal(await guest.locator('.tk-upload').count(), 0)
  await guest.getByLabel('Отправить анонимно').uncheck()
  await toggle(guest)
  assert.equal(await guest.locator('.tk-pending').count(), 0)
  await pick(guest, 'Выбрать фото', Array(6).fill(file))
  await guest.getByText(/до пяти фото/).waitFor()
  await pick(guest, 'Выбрать фото', { ...file, buffer: Buffer.from('bad') })
  await guest.getByText(/Не удалось открыть фото/).waitFor()
  await pick(guest, 'Выбрать фото', [file, file])
  await guest.getByAltText('Выбрано фото 2').waitFor()
  await button(guest, 'Убрать фото 2').click()
  await guest.getByAltText('Выбрано фото 2').waitFor({ state: 'detached' })
  await shot(guest, 'ask')
  await fit(guest)
  assert.equal(await guest.evaluate(() => JSON.stringify(sessionStorage).includes('data:image/')), false)
  await guest.reload()
  await toggle(guest)
  await guest.getByAltText('Выбрано фото 1').waitFor()
  assert.equal(await guest.getByLabel('Что случилось?').inputValue(), 'Нужна помощь с подключением.')
  const ticket = await send(guest, 'Отправить обращение', 'ask')
  await show(guest)
  const staff = await open('admin', 'talk/' + ticket.number, 1440)
  await show(staff)
  await button(staff, 'Внутренний комментарий').click()
  await toggle(staff)
  await pick(staff, 'Выбрать фото', file)
  await staff.getByAltText('Выбрано фото 1').waitFor()
  await button(staff, 'Ответить пользователю').click()
  assert.equal(await staff.locator('.tk-pending').count(), 0)
  await button(staff, 'Внутренний комментарий').click()
  await toggle(staff)
  await staff.getByAltText('Выбрано фото 1').waitFor()
  await send(staff, 'Сохранить комментарий', String(ticket.number))
  await staff.locator('.tk-msg.tk-note img').waitFor()
  await guest.reload()
  await guest.locator('.tk-msg img').waitFor()
  assert.equal(await guest.locator('.tk-msg.tk-note').count(), 0)
  await shot(staff, 'note')
  await fit(staff)
  for (const [id, width] of [
    [1, 390],
    [2, 1366],
    [3, 320],
  ]) {
    const member = await open('member', 'chat/' + id, width)
    await toggle(member)
    assert.equal(await member.locator('.tk-compose input[type=file]').count(), 0)
    await pick(member, width < 600 ? 'Камера' : 'Выбрать фото', file)
    await member.getByAltText('Выбрано фото 1').waitFor()
    await fit(member)
    await member.locator('details.tk-upload > summary').click()
    await send(member, 'Отправить', 'chat/' + id)
    await show(member)
    await shot(member, 'chat-' + id)
    await fit(member)
    await member.close()
  }
  await broadcast(site, file, false)
  if (process.env.TALK_CONTROL) {
    const control = new URL(process.env.TALK_CONTROL)
    assert(control.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(control.hostname))
    const connected = await open('member', 'ask', 390, control)
    await connected.getByText('Канал вложений отключён. Пока можно отправить только текст.').waitFor()
    assert.equal(await button(connected, 'Через бота').count(), 0)
    assert.equal(await connected.locator('input[type=file]').count(), 0)
    await connected.getByRole('combobox', { name: 'Тема' }).selectOption('other')
    await connected.getByLabel('Что случилось?').fill('Можно уточнить время?')
    await send(connected, 'Отправить обращение', 'ask')
    await connected.locator('.tk-msg').first().waitFor()
    assert.equal(await connected.getByText('Ответить через тестовый бот').count(), 0)
    assert.equal(await button(connected, 'Личный чат с ботом').count(), 0)
    await fit(connected)
    await connected.close()
    await broadcast(control, file, true)
  }
  assert.deepEqual(errors, [])
  console.log(
    engine.name() +
      ': mobile and desktop photo uploads, anonymous discard, reload, private note, equipment, 626, 628 and broadcast previews passed',
  )
} catch (error) {
  for (const ctx of browser.contexts())
    for (const p of ctx.pages()) {
      console.error(p.url().split('#').pop(), (await p.locator('body').innerText()).slice(-680))
      await shot(p, 'failure-' + p.viewportSize().width)
    }
  console.error(errors)
  throw error
} finally {
  await browser.close()
}
