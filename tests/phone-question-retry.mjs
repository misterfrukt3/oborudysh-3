/** Keep the same question when the server accepted it but the phone missed the receipt. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { origin, engine, phone, tap, screen, picker, switcher, startRegistration } from './phone-bridge.mjs'

const ask = origin + '/api/v3/talk/ask'
const operations = origin + '/api/v3/operations/*'
const consent = 'Получать ответы и в личном чате с тестовым ботом'
const submit = 'Отправить обращение'
const topic = (p) => p.getByRole('combobox', { name: 'Тема' })
const question = (p) => p.getByLabel('Что случилось?')

async function openQuestion(p) {
  await tap(p, 'Мой профиль')
  await tap(p, 'Задать вопрос')
  await topic(p).waitFor()
}

async function changeRole(p, actor) {
  await tap(p, p.locator(switcher))
  const dialog = p.locator(picker)
  await dialog.waitFor()
  const target = dialog.locator('button[data-actor="' + actor + '"]')
  if (!(await target.count())) await tap(p, 'Сценарии с другими людьми')
  await tap(p, target)
  await dialog.waitFor({ state: 'hidden' })
  await p.locator('[data-phone-role="' + actor + '"]').waitFor()
}

async function openPreview(p) {
  await changeRole(p, 'me-senior')
  await tap(p, 'Переписки и обращения')
  assert.equal(await p.getByRole('button', { name: 'Личный чат с ботом' }).count(), 0)
  await tap(p, 'Задать вопрос')
  await topic(p).waitFor()
  assert.equal(await p.getByLabel(consent).count(), 0, 'Примерка не подключает личку')
  assert.equal(await p.getByRole('button', { name: 'Через бота' }).count(), 0)
}

async function checkDrafts(p, text) {
  const preview = 'Вопрос в примерке старшего'
  await openPreview(p)
  assert.equal(await question(p).inputValue(), '')
  assert.equal(await topic(p).inputValue(), '')
  await question(p).fill(preview)
  await changeRole(p, 'member')
  await openQuestion(p)
  assert.equal(await p.getByLabel(consent).count(), 0)
  assert.equal(await question(p).inputValue(), '')
  const training = 'Учебный вопрос о доступе'
  assert.equal(await p.getByRole('button', { name: 'Через бота' }).count(), 1)
  await question(p).fill(training)
  await changeRole(p, 'self')
  await openQuestion(p)
  assert.equal(await question(p).inputValue(), text)
  assert.equal(await topic(p).inputValue(), 'registration')
  assert(await p.getByLabel(consent).isChecked(), 'Выбор автора в личном черновике потерян')
  assert.equal(await p.getByRole('button', { name: 'Через бота' }).count(), 0)
  await openPreview(p)
  assert.equal(await question(p).inputValue(), preview)
  await changeRole(p, 'member')
  await openQuestion(p)
  assert.equal(await question(p).inputValue(), training)
  await changeRole(p, 'self')
  await openQuestion(p)
  assert.equal(await question(p).inputValue(), text)
  assert(await p.getByLabel(consent).isChecked())
}

async function attach(p) {
  const png = await p.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 480
    canvas.height = 320
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#15364b'
    ctx.fillRect(0, 0, 480, 320)
    ctx.fillStyle = '#e3f6ad'
    ctx.fillRect(20, 20, 90, 110)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  await tap(p, p.locator('details.tk-upload summary'))
  const [dialog] = await Promise.all([p.waitForEvent('filechooser'), tap(p, 'Выбрать фото')])
  await dialog.setFiles({ name: 'fixture.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') })
  await p.getByAltText('Выбрано фото 1').waitFor()
}

async function interrupt(p, text, withPhoto) {
  // Let the real server commit the upload references and the consent. Only
  // the response and the immediate operation lookup fail to reach the phone.
  let number
  let lookups = 0
  const loseResult = async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const body = route.request().postDataJSON()
    assert.equal(body.replyInBot, true)
    assert.equal(body.photos.length, Number(withPhoto))
    const result = await route.fetch({ maxRedirects: 0 })
    assert(result.ok())
    number = (await result.json()).number
    await route.abort()
  }
  const offline = (route) => {
    lookups++
    return route.abort()
  }
  await p.route(ask, loseResult)
  await p.route(operations, offline)
  try {
    await tap(p, submit)
    await p
      .getByText(/Связь прервалась/)
      .first()
      .waitFor()
    assert(Number.isSafeInteger(number) && number > 0 && lookups > 0)
    assert(await p.getByLabel(consent).isChecked())
    if (!withPhoto) {
      // The WebView restarts before the operation endpoint has recovered.
      const before = lookups
      await p.reload()
      await topic(p).waitFor()
      assert(lookups > before)
      assert.equal(await topic(p).inputValue(), 'registration')
      assert.equal(await question(p).inputValue(), text)
      assert(await p.getByLabel(consent).isChecked(), 'Выбор потерян до получения квитанции')
    }
  } finally {
    await p.unroute(ask, loseResult)
    await p.unroute(operations, offline)
  }
  return number
}

const browser = await { chromium, webkit }[engine].launch()
try {
  const tab = await phone(
    browser,
    'owner',
    engine === 'webkit' ? 320 : 390,
    engine === 'webkit' ? 'dark' : 'light',
  )
  const { p } = tab
  let submissions = 0
  p.on('request', (r) => {
    if (r.method() === 'POST' && r.url() === ask) submissions++
  })
  await startRegistration(p, 'match')
  await tap(p, 'Подтвердить и войти')
  await screen(p, 'home')
  await openQuestion(p)
  for (const withPhoto of [false, true]) {
    const text = withPhoto ? 'Пример для проверки анкеты' : 'Уточните мой отдел'
    assert.equal(await question(p).inputValue(), '')
    assert(!(await p.getByLabel(consent).isChecked()))
    await topic(p).selectOption('registration')
    await question(p).fill(text)
    await tap(p, p.getByLabel(consent))
    if (withPhoto) await attach(p)
    else await checkDrafts(p, text)
    const expected = withPhoto ? 2 : 1
    assert.equal(submissions, expected - 1)
    const n = await interrupt(p, text, withPhoto)
    await p.reload()
    await screen(p, 'talk/' + n)
    await p.locator('.tk-msg').getByText(text, { exact: true }).waitFor()
    assert.equal(await p.locator('.tk-msg').count(), 1)
    assert.equal(await p.getByLabel('Ответить через тестовый бот').count(), 0)
    assert.equal(await p.locator('.tk-msg .tk-attachment').count(), Number(withPhoto))
    assert.equal(submissions, expected, 'После обрыва ушла ещё одна отправка')
    await tap(p, 'Главная')
    await openQuestion(p)
    assert.equal(await question(p).inputValue(), '')
    assert.equal(await topic(p).inputValue(), '')
    assert(!(await p.getByLabel(consent).isChecked()), 'Для следующего вопроса нужно новое согласие')
    assert.equal(await p.locator('.tk-pending').count(), 0)
  }
  await tab.check(4)
  console.log(engine, '· личный и учебный черновики, обрыв после приёма вопроса с фото и без · OK')
} finally {
  await browser.close()
}
