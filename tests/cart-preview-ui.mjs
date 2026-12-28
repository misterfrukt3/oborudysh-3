/** No equipment chosen yet. Transient filters must not create an account-wide draft. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const mobile = engine === 'webkit'
const browser = await (mobile ? webkit : chromium).launch()
const errors = []
const writes = []
const route = '/api/v3/rental/draft'
async function open(actor, screen) {
  const p = await browser.newPage({
    viewport: mobile ? { width: 320, height: 680 } : { width: 1366, height: 840 },
    colorScheme: mobile ? 'dark' : 'light',
    hasTouch: mobile,
    isMobile: mobile,
    timezoneId: 'Asia/Yekaterinburg',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(18000)
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status())
  })
  await p.route('**/*', (r) => {
    const req = r.request()
    const url = new URL(req.url())
    if (url.origin !== site.origin) {
      errors.push('Внешняя сеть')
      return r.abort()
    }
    if (url.pathname === route && req.method() === 'PUT') writes.push(req.postDataJSON())
    return r.continue()
  })
  await p.goto(site.origin + '/?as=' + actor + '#' + screen)
  return p
}
const btn = (page, name) =>
  page.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const field = (p, name) => p.getByLabel(name, { exact: true })
const action = (p, name) => (mobile ? btn(p, name).tap() : btn(p, name).click())
const home = async (p) => {
  await p.getByText('Здесь появятся твои заявки на технику и студии.', { exact: true }).waitFor()
  assert.equal(await btn(p, 'Удалить черновик').count(), 0)
  assert.equal(await p.getByText(/Срок не выбран · 0 шт/).count(), 0)
}
try {
  const p = await open('manual', 'catalog')
  const flag = p.getByRole('checkbox', { name: /Ответственный за медиа/ }).first()
  await flag.check()
  // Longer than the autosave delay, then unmount the catalog immediately after unchecking.
  await p.waitForTimeout(480)
  await flag.uncheck()
  await action(p, 'Назад')
  await home(p)
  await p.reload()
  await home(p)
  assert.equal(writes.length, 0, 'Одна отметка и её снятие не создают заявку')
  await p.route('**/api/v3/rental', async (r) => {
    const response = await r.fetch()
    const data = await response.json()
    assert.equal(data.draft.version, 0)
    assert.equal(data.draft.data, null)
    // An older client saved a default form. Opening the home screen must not display or edit it.
    await r.fulfill({
      response,
      json: {
        ...data,
        draft: { ...data.draft, version: 1, data: { org: 'ССК', items: {}, responsible: false } },
      },
    })
  })
  await p.reload()
  await home(p)
  await p.route('**/api/v3/rental/draft', async (r) => {
    if (r.request().method() !== 'GET') return r.fallback()
    const response = await r.fetch()
    await r.fulfill({
      response,
      json: { version: 1, data: { org: 'ССК', items: {}, responsible: true }, updated: null },
    })
  })
  await p.goto(site.origin + '/?as=manual&legacy=1#catalog')
  await flag.waitFor()
  assert.equal(await flag.isChecked(), false, 'Отдельная старая отметка не включается в новой заявке')
  assert.equal(writes.length, 0)
  await p.close()

  const first = await open('member', 'gear-time')
  const fill = async (label, value) => field(first, label).fill(value)
  await fill('Дата · Выдача', '19.01.2027')
  await fill('Время · Выдача', '14:35')
  await first.waitForTimeout(400)
  await first.reload()
  await field(first, 'Время · Выдача').waitFor()
  assert.equal(await field(first, 'Дата · Выдача').inputValue(), '19.01.2027')
  assert.equal(await field(first, 'Время · Выдача').inputValue(), '14:35')
  // A separate browser keeps its own preliminary dates until a real draft wins.
  const stale = await open('member', 'gear-time')
  await field(stale, 'Дата · Выдача').fill('21.01.2027')
  await field(stale, 'Время · Выдача').fill('17:00')
  await stale.goto(site.origin + '/?as=member&pause=1#home')
  await home(stale)
  await first.bringToFront()
  await fill('Дата · Возврат', '20.01.2027')
  await fill('Время · Возврат', '16:40')
  await action(first, 'Применить срок')
  await first.locator('.model-tile').first().waitFor()
  await first.waitForTimeout(450)
  const other = await open('member', 'home')
  await home(other)
  assert.equal(writes.length, 0, 'Выбор времени до добавления первой модели остаётся в текущей вкладке')
  await first.bringToFront()
  const put = first.waitForResponse(
    (r) => new URL(r.url()).pathname === route && r.request().method() === 'PUT',
  )
  const add = first.locator('.model-tile button[aria-label^="Добавить ·"]:enabled').first()
  if (mobile) await add.tap()
  else await add.click()
  assert.equal((await put).status(), 200)
  assert.equal(writes.length, 1)
  assert.equal(writes[0].version, 0)
  const saved = writes[0].data
  assert.deepEqual(Object.values(saved.items), [1])
  assert.equal(saved.start, '2027-01-19T14:35:00+03:00')
  assert.equal(saved.end, '2027-01-20T16:40:00+03:00')
  await other.reload()
  await btn(other, 'Удалить черновик').waitFor()
  await other.getByText(/19 января · 14:35 – 20 января · 16:40 · 1 шт/).waitFor()
  await action(other, 'Удалить черновик')
  await action(other, 'Удалить')
  await btn(other, 'Удалить черновик').waitFor({ state: 'hidden' })
  await home(other)
  assert.equal(writes.length, 2)
  assert.equal(writes[1].data, null)
  await stale.goto(site.origin + '/?as=member&after=1#gear-time')
  await field(stale, 'Дата · Выдача').waitFor()
  assert.equal(
    await field(stale, 'Дата · Выдача').inputValue(),
    '',
    'Старая дата не возвращается после удаления',
  )
  assert.equal(await field(stale, 'Время · Выдача').inputValue(), '')
  await stale.reload()
  await field(stale, 'Дата · Выдача').waitFor()
  assert.equal(await field(stale, 'Дата · Выдача').inputValue(), '')
  assert.equal(writes.length, 2)
  assert.deepEqual(errors, [])
  console.log(
    engine,
    '· фильтры без корзины, срок в одной вкладке и первая позиция на двух устройствах · OK',
  )
} finally {
  await browser.close()
}
