/** A reservation, a saved set and a linked cart on separate local sessions. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const engine = process.env.TEST_ENGINE
const site = new URL(process.env.BASE_URL)
const browser = await { chromium, webkit }[engine].launch()
const [owner, other] = await Promise.all(['member', 'head'].map(actor))
const api = site.origin + '/api/v3/'
const schedule = (n) => ({
  start: '2027-01-' + n + 'T13:00:00+03:00',
  end: '2027-01-' + n + 'T17:00:00+03:00',
})
const button = (p, name) => p.getByRole('button', { name, exact: true })
async function hit(el) {
  await el.waitFor()
  await el.page().waitForTimeout(460)
  if (engine === 'webkit') await el.tap()
  else await el.click()
}

async function check(mode, day) {
  const phone = engine === 'webkit'
  const p = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1280, height: 820 },
    isMobile: phone,
    hasTouch: phone,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    timezoneId: 'Europe/Moscow',
    colorScheme: phone ? 'light' : 'dark',
  })
  p.setDefaultTimeout(20000)
  const name = 'Запись лекции №' + day
  const kit = await owner('rental/kits', { name, items: { 1: 2 } })
  const meta = { title: 'Съёмка лекции №' + day, org: 'Media BMSTU', ...schedule(day) }
  const booking = await owner('rental/bookings', { ...meta, kind: '626' })
  const data = { ...meta, items: {}, linked: booking.number }
  await owner('rental/draft', { data, version: (await owner('rental/draft')).version }, 'PUT')
  const before = await owner('rental/draft')
  const draftVersion = (await other('rental/draft')).version
  const writes = [],
    errors = []
  p.on('pageerror', (e) => errors.push(e.message))
  const gate = Promise.withResolvers()
  const ready = Promise.withResolvers()
  let hold = false
  await p.route('**/*', async (r) => {
    const q = r.request()
    if (new URL(q.url()).origin !== site.origin) {
      errors.push('external')
      return r.abort()
    }
    if (q.url() === api + 'rental/draft' && q.method() === 'PUT') writes.push(q.postDataJSON())
    if (q.url() === api + 'rental/bookings' && q.method() === 'POST') errors.push('unexpected booking')
    if (hold && q.url() === api + 'planning' && q.postDataJSON().kit === kit.number) {
      hold = false
      ready.resolve()
      await gate.promise
    }
    return r.continue()
  })
  try {
    await p.goto(site.origin + '/?as=member#kits')
    const tab = button(p, 'Мои наборы')
    await tab.waitFor()
    const card = p.locator('.kit-card').filter({ hasText: name })
    if (!(await card.isVisible())) await hit(tab)
    await hit(card)
    const dialog = p.getByRole('dialog')
    await dialog.getByText('Нужно 2 · доступно 2', { exact: true }).waitFor()
    const add = button(dialog, 'Добавить в корзину')
    hold = true
    await hit(add)
    const started = await Promise.race([
      ready.promise.then(() => true),
      p.waitForTimeout(5000).then(() => false),
    ])
    assert(started, 'Не началась повторная проверка набора')
    const checked = p.waitForResponse(
      (r) => r.url() === api + 'planning' && r.ok() && !r.request().postDataJSON().kit,
    )
    await Promise.all([
      checked,
      mode === 'kit'
        ? owner('rental/kits', { id: kit.number, version: kit.version, name, items: { 1: 1 } })
        : other('rental/bookings', {
            ...meta,
            draftVersion,
            kind: 'equipment',
            title: 'Другая запись',
            items: mode === 'stock' ? { 1: 1 } : { 3: 1 },
          }),
    ])
    await p.locator('.kit-grid[aria-busy=false]').waitFor()
    gate.resolve()
    if (mode === 'kit') {
      await dialog.getByText(/Набор изменён/).waitFor()
      assert.deepEqual(await owner('rental/draft'), before)
      assert.equal(writes.length, 0)
    } else {
      if (mode === 'stock') {
        await dialog.getByText(/Проверь состав ещё раз/).waitFor()
        assert.deepEqual(await owner('rental/draft'), before)
        assert.equal(writes.length, 0)
        await hit(button(dialog, 'Добавить доступное'))
      }
      await p.getByRole('heading', { name: 'Корзина', exact: true }).first().waitFor()
      await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
      const saved = await owner('rental/draft')
      assert.equal(writes.length, 1)
      assert.equal(saved.data.kit, kit.number)
      for (const field of ['title', 'org', 'start', 'end', 'linked'])
        assert.equal(saved.data[field], before.data[field], field)
      assert.deepEqual(saved.data.items, { 1: mode === 'stock' ? 1 : 2 })
    }
    assert.deepEqual(errors, [])
    console.log(engine, mode, '· набор, остаток и связь со студией · OK')
  } finally {
    gate.resolve()
    await p.close()
  }
}
try {
  await check('unrelated', 19)
  await check('stock', 20)
  await check('kit', 21)
} finally {
  await browser.close()
}
