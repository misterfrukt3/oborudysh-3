// Real loopback API, synthetic people. No Telegram requests and no system clipboard access.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
const base = site.origin
assert(site.protocol === 'http:' && site.hostname === '127.0.0.1')
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const button = (p, name) =>
  p
    .getByRole('button', { name, exact: typeof name === 'string' })
    .filter({ visible: true })
    .first()
const seen = (p, name) => p.getByText(name, { exact: true }).filter({ visible: true }).first().waitFor()
const hit = async (p, name) => {
  const t = typeof name === 'string' || name instanceof RegExp ? button(p, name) : name
  await t.waitFor()
  await p.waitForTimeout(460)
  if (engine === webkit) await t.tap()
  else await t.click()
}
async function actor(who) {
  const post = async (path, data, session) => {
    const res = await fetch(base + path, {
      method: 'POST',
      headers: {
        Origin: base,
        'Content-Type': 'application/json',
        ...(session
          ? {
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
              'Idempotency-Key': randomUUID(),
            }
          : {}),
      },
      body: JSON.stringify(data),
    })
    const output = await res.json()
    assert.equal(res.status, 200, path + ' ' + (output.code || ''))
    return output
  }
  const { initData } = await post('/local/launch', { actor: who })
  const key = await post('/api/v3/session', { transport: 'memory', initData })
  return {
    cmd: (path, data) => post('/api/v3/' + path, data, key),
    get: async (path) => {
      const r = await fetch(base + '/api/v3/' + path, { headers: { Authorization: 'Bearer ' + key.token } })
      assert.equal(r.status, 200)
      return r.json()
    },
  }
}
async function page(as) {
  const phone = engine === webkit
  const p = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1366, height: 840 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: phone ? 'dark' : 'light',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(25000)
  p.on('pageerror', (e) => errors.push(e.message))
  await p.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (text) => {
          window.copied = text
        },
      },
    })
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === base) return r.continue()
    errors.push('external request')
    return r.abort()
  })
  await p.goto(base + '/?as=' + as)
  return p
}
async function link(p, expected) {
  await hit(p, 'Скопировать ссылку')
  await p.waitForFunction(() => !!window.copied)
  const value = await p.evaluate(() => {
    const url = window.copied
    window.copied = ''
    return url
  })
  assert.equal(value, base + '/#' + expected)
  assert(!value.includes('?') && !value.includes('initData'))
}
try {
  const member = await actor('member')
  const booking = {
    kind: 'equipment',
    title: 'Закрытая репетиция',
    org: 'Media BMSTU',
    items: { 1: 1 },
    start: '2027-01-19T14:00:00+03:00',
    end: '2027-01-19T16:00:00+03:00',
  }
  const { number } = await member.cmd('rental/bookings', booking)
  assert.equal(number, 1)
  const row = await member.get('rental/booking/1')
  const p = await page('member#booking/1')
  await seen(p, booking.title)
  await link(p, 'booking/1')
  const outside = await page('manual#booking/1')
  await seen(outside, 'Эта страница недоступна.')
  assert(!(await outside.locator('body').innerText()).includes(booking.title))
  assert.equal(await button(outside, 'Скопировать ссылку').count(), 0)
  await outside.close()
  await p.bringToFront()
  // Abort one read, then let its automatic retry fetch the confirmed state.
  let attempts = 0
  await p.route('**/api/v3/rental/booking/1', (r) => (++attempts === 1 ? r.abort() : r.continue()))
  await hit(p, 'Изменить заявку')
  await seen(p, 'Нестабильная связь. Проверяем данные…')
  await p.getByRole('heading', { name: 'Корзина', exact: true }).waitFor()
  assert(attempts >= 2)
  await hit(p, 'Перейти к оформлению')
  await p.locator('#field-note').fill('Локальное предложение')
  // An edit in a second session must not silently overwrite an in-progress draft.
  await member.cmd('rental/booking/1', {
    action: 'edit',
    version: row.version,
    note: 'Новая заметка второй вкладки',
  })
  await p
    .getByText(/Эту заявку уже изменили/)
    .first()
    .waitFor()
  assert.equal(await p.locator('#field-note').inputValue(), 'Локальное предложение')
  assert.equal((await member.get('rental/booking/1')).note, 'Новая заметка второй вкладки')
  await hit(p, 'Сравнить изменения')
  const modal = p.getByRole('dialog')
  await modal.getByText('Локальное предложение', { exact: true }).waitFor()
  await modal.getByText('Новая заметка второй вкладки', { exact: true }).waitFor()
  const keep = modal.getByRole('checkbox', { name: 'Перенести из черновика' })
  assert.equal(await keep.isChecked(), false)
  await keep.check()
  await hit(p, 'Продолжить редактирование')
  await modal.waitFor({ state: 'hidden' })
  await hit(p, 'Перейти к оформлению')
  assert.equal(await p.locator('#field-note').inputValue(), 'Локальное предложение')
  assert.equal((await member.get('rental/booking/1')).note, 'Новая заметка второй вкладки')
  await p.goto(base + '/?as=member#booking/1')
  await seen(p, booking.title)
  await seen(p, 'Новая заметка второй вкладки')
  // Reload after an outage applies the freshest server state, and never an inaccessible cached record.
  await p.context().setOffline(true)
  await p.locator('.offline').filter({ hasText: 'Последняя проверка' }).waitFor()
  await seen(p, booking.title)
  await p.context().setOffline(false)
  await p.locator('.offline').waitFor({ state: 'hidden' })
  await p.goto(base + '/?as=member#catalog')
  const item = p.locator('.model-tile').first()
  await hit(p, item.locator('.model-open'))
  const route = new URL(p.url()).hash.slice(1)
  assert.match(route, /^model\/\d+$/)
  await link(p, route)
  await hit(p, /^Добавить(?: в корзину)? ·/)
  await hit(p, 'Корзина · 1')
  await hit(p, /^Уменьшить ·/)
  await seen(p, 'В корзине пока пусто. Выбери технику или начни с набора.')
  await hit(p, 'Вернуть')
  await seen(p, '1 поз. · 1 шт.')
  await seen(p, 'Черновик сохранён')
  await p.context().setOffline(true)
  await hit(p, /^Увеличить ·/)
  await seen(p, '1 поз. · 2 шт.')
  await seen(p, 'Повторить сохранение')
  await p.context().setOffline(false)
  await p.locator('.offline').waitFor({ state: 'hidden' })
  await seen(p, 'Черновик сохранён')
  assert.deepEqual(Object.values((await member.get('rental/draft')).data.items), [2])
  await p.goto(base + '/?as=member#studio/628')
  await link(p, 'studio/628')
  const s = await actor('senior')
  const observer = await page('second#booking/1')
  await hit(observer, 'Согласовать и взять')
  const step = observer.getByRole('dialog')
  await step.waitFor()
  const original = await s.get('rental/booking/1')
  await s.cmd('rental/booking/1', { action: 'approve_take', version: original.version })
  const result = await s.get('rental/booking/1')
  const winner = result.staff.history.find((v) => v.detail.approved).actor
  await step
    .getByText('Заявка уже согласована. Решение принял сотрудник «' + winner + '».', { exact: true })
    .waitFor()
  assert.equal(await step.locator('.primary').isDisabled(), true)
  await observer.close()
  assert.deepEqual(errors, [])
  console.log(
    '✓',
    engine.name(),
    '· ссылки и доступ, повтор чтения, конфликт, возврат позиции, черновик без сети',
  )
} finally {
  await browser.close()
}
