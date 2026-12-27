// Reload a real page in the middle of an uncertain submission, before and after the server commit.
import assert from 'node:assert/strict'
import { repeatCommand } from './repeat-command.mjs'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && site.hostname === '127.0.0.1')
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const phone = engine === webkit
const p = await browser.newPage({
  viewport: phone ? { width: 390, height: 844 } : { width: 1366, height: 840 },
  colorScheme: phone ? 'light' : 'dark',
  isMobile: phone,
  hasTouch: phone,
  reducedMotion: 'reduce',
})
p.setDefaultTimeout(25000)
const errors = []
p.on('pageerror', (e) => errors.push(e.message))
const button = (name) =>
  p
    .getByRole('button', { name, exact: typeof name === 'string' })
    .filter({ visible: true })
    .first()
const hit = async (name) => {
  const t = button(name)
  await t.waitFor()
  await p.waitForTimeout(475)
  if (phone) await t.tap()
  else await t.click()
}
await p.route('**/*', (r) => {
  if (new URL(r.request().url()).origin === site.origin) return r.continue()
  errors.push('external')
  return r.abort()
})
const writes = []
let interrupt = 'before'
let miss = true
const checks = []
await p.route('**/api/v3/operations/*', async (r) => {
  checks.push(new URL(r.request().url()).pathname.split('/').at(-1))
  if (miss) {
    miss = false
    return r.abort()
  }
  await r.continue()
})
await p.route('**/api/v3/rental/bookings', async (r) => {
  if (r.request().method() !== 'POST') return r.continue()
  writes.push({ key: r.request().headers()['idempotency-key'], text: r.request().postDataJSON().title })
  const mode = interrupt
  interrupt = ''
  if (mode === 'after') {
    const saved = await r.fetch()
    assert.equal(saved.status(), 200)
    return r.abort()
  }
  if (mode === 'before') return r.abort()
  return r.continue()
})
const send = 'Отправить заявку'
const title = p.locator('#field-title')
async function draft(room, label) {
  await p.goto(site.origin + '/?as=member#studio/' + room)
  await hit('Завтра')
  await button(new RegExp('Студия ' + room + ' · свободно 09:00')).waitFor()
  await p.getByLabel('Время · Начало', { exact: true }).fill('09:30')
  await p.getByLabel('Время · Конец', { exact: true }).fill('10:30')
  await hit('Далее')
  await title.fill(label)
  await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
}
async function uncertain() {
  await repeatCommand(p, button(send), 'rental/bookings', () =>
    p
      .getByText(/Связь прервалась/)
      .first()
      .waitFor(),
  )
  const records = await p.evaluate(() =>
    Object.entries(sessionStorage).filter(([k]) => k.startsWith('ob3.retry.')),
  )
  assert.equal(records.length, 1)
  assert(!/Кадр|Гость|csrf|initData|Bearer|token|auth_date|Media BMSTU/.test(JSON.stringify(records)))
  assert.equal(JSON.parse(records[0][1]).key, writes.at(-1).key)
}
try {
  await draft('626', 'Кадр')
  await uncertain()
  assert.equal(writes.length, 1)
  await p.reload()
  await title.waitFor()
  assert.equal(await title.inputValue(), 'Кадр')
  assert.equal(writes.length, 1)
  assert(checks.length >= 2)
  await repeatCommand(
    p,
    button(send),
    'rental/bookings',
    () => p.getByRole('heading', { name: 'Студия 626 №1' }).waitFor(),
    { after: true },
  )
  assert.equal(writes.length, 2)
  assert.equal(writes[0].key, writes[1].key)
  assert(checks.every((k) => k === writes[0].key))
  interrupt = 'after'
  miss = true
  await draft('628', 'Гость')
  await uncertain()
  assert.equal(writes.length, 3)
  await p.reload()
  await p.getByRole('heading', { name: 'Студия 628 №1' }).waitFor()
  assert.equal(writes.length, 3)
  assert.notEqual(writes[1].key, writes[2].key)
  assert.equal(checks.at(-1), writes[2].key)
  const cache = await p.evaluate(() =>
    Object.keys(sessionStorage).filter((k) => k.startsWith('ob3.retry.') || k.startsWith('studio-draft-')),
  )
  assert.deepEqual(cache, [])
  await hit('Мои брони')
  await p.getByText('Гость', { exact: true }).first().waitFor()
  assert.equal(await p.locator('.summary-card').count(), 2)
  assert.deepEqual(errors, [])
  console.log(
    '✓',
    engine.name(),
    '· перезагрузка до и после записи, повтор с прежним ключом и восстановление карточки',
  )
} finally {
  await browser.close()
}
