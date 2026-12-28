/** 02.11, 17.03. Start a disposable local demo on Monday, 09:00 MSK. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const p = await browser.newPage({
  viewport: { width: 320, height: 680 },
  timezoneId: 'Asia/Yekaterinburg',
  isMobile: true,
  hasTouch: true,
  serviceWorkers: 'block',
  reducedMotion: 'reduce',
})
p.setDefaultTimeout(25000)
const errors = []
p.on('pageerror', (e) => errors.push(String(e)))
await p.route('**/*', (r) => (new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort()))
const input = (name) => p.getByLabel('Время · ' + name, { exact: true })
const button = (name) => p.getByRole('button', { name, exact: true })
const next = button('Далее')
const start = input('Начало')
const end = input('Конец')
const ready = () =>
  p.waitForFunction(
    () =>
      !![...document.querySelectorAll('button')].find((x) => x.innerText.trim() === 'Далее' && !x.disabled),
  )
async function fits() {
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.cols,.stack,.field,.exact-time,.time-pair,.clock-input,.clock-duration,.quick-time,select,input',
      ),
    ]
      .filter((x) => x.clientWidth && x.scrollWidth - x.clientWidth > 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [])
}
try {
  const policy = p.waitForResponse((r) => r.url().endsWith('/rental/policy'))
  await p.goto(new URL('/?as=member#studio/626', site).href)
  const step = (await (await policy).json()).data['626'].quickStep
  await button('Завтра').click()
  await p
    .getByRole('button', { name: /Студия 626 · свободно 09:00/ })
    .first()
    .waitFor()
  await start.fill('930')
  await start.press('Tab')
  assert.equal(await start.inputValue(), '09:30')
  await end.fill('')
  await end.pressSequentially('14')
  assert.equal(await end.inputValue(), '14:')
  await end.pressSequentially('35')
  assert.equal(await end.inputValue(), '14:35')
  await ready()
  await fits()
  for (const [text, reason] of [
    ['14:', /Допиши минуты/],
    ['14:7', /Допиши минуты/],
    ['25:10', /Часы должны/],
    ['14:60', /Минуты должны/],
    ['09:15', /позже начала/],
  ]) {
    await end.fill(text)
    await end.press('Tab')
    await p.getByText(reason).first().waitFor()
    assert.equal(await end.inputValue(), text)
    assert.equal(await start.inputValue(), '09:30')
    assert.equal(await end.getAttribute('aria-invalid'), 'true')
    assert(await next.isDisabled())
  }
  await end.fill('19:00')
  await ready()
  await button('1 ч').click()
  await ready()
  assert.equal(await end.inputValue(), '10:30')
  await p.locator('#field-end .quick-time summary').click()
  const choices = p.getByLabel('Варианты · Конец')
  await choices.waitFor()
  const times = await choices.locator('option').evaluateAll((nodes) => nodes.map((x) => x.value))
  const flat = times
    .filter((t) => /^1[1-7]:/.test(t))
    .map((v) => Number(v.slice(0, 2)) * 60 + Number(v.slice(3)))
  assert(flat.length > 1)
  assert.equal(flat[1] - flat[0], step)
  await fits()
  await choices.selectOption('15:00')
  assert.equal(await end.inputValue(), '15:00')
  await ready()
  const route = '**/api/v3/planning'
  await p.route(route, (r) => r.abort('failed'))
  await end.fill('15:17')
  await p
    .getByText(/Показаны данные последней проверки/)
    .first()
    .waitFor()
  assert.equal(await end.inputValue(), '15:17')
  assert(await next.isDisabled())
  await p.unroute(route)
  await p.evaluate(() => window.dispatchEvent(new Event('ob3-reconnected')))
  await ready()
  await next.click()
  await p.locator('#field-title').fill('Локальная съёмка')
  const changeTime = button('Изменить время')
  assert.equal(await changeTime.count(), 1, 'Выбор времени нужен один раз, под отправкой')
  await changeTime.click()
  assert.equal(await end.inputValue(), '15:17')
  await end.fill('15:00')
  await ready()
  await next.click()
  assert.equal(await p.locator('#field-title').inputValue(), 'Локальная съёмка')
  await p.setViewportSize({ width: 1280, height: 840 })
  await p.goto(new URL('/?as=member#gear-time', site).href)
  await p.getByRole('heading', { name: 'Срок выдачи', exact: true }).waitFor()
  await p.waitForTimeout(460)
  await button('Завтра').click()
  await p.waitForFunction(() => !!document.querySelector('#field-start .date-input input')?.value)
  const issue = input('Выдача'),
    ret = input('Возврат')
  await issue.fill('1435')
  assert.equal(await issue.inputValue(), '14:35')
  await button('Сутки').click()
  await p.waitForFunction(() => document.querySelector('#field-end .clock-input input')?.value === '14:35')
  assert.equal(await ret.inputValue(), '14:35')
  const utc = (s) => new Date(s.split('.').reverse().join('-') + 'T00:00:00Z')
  const first = utc(await p.getByLabel('Дата · Выдача').inputValue())
  const later = utc(await p.getByLabel('Дата · Возврат').inputValue())
  assert.equal(later - first, 86400000)
  await fits()
  // An availability check still in flight cannot swallow the tap that keeps the dates.
  // This navigation is local. No booking or reservation is submitted.
  const gate = Promise.withResolvers()
  const requested = p.waitForRequest(
    (r) => r.url().endsWith('/api/v3/planning') && !!r.postDataJSON().month,
  )
  let sent = 0
  p.on('request', (r) => {
    if (r.method() === 'POST' && r.url().endsWith('/rental/bookings')) sent++
  })
  await p.route(route, async (r) => {
    if (r.request().postDataJSON().month) {
      await gate.promise
    }
    await r.continue()
  })
  const newDay = new Date(+later + 86400000).toISOString().slice(0, 10)
  await p.getByLabel('Дата · Возврат').fill(newDay)
  assert.equal(await ret.inputValue(), '14:35')
  try {
    await p.getByText('Проверяем доступность…', { exact: true }).waitFor()
    await requested
    assert(await button('Применить срок').isEnabled())
    await button('Применить срок').click()
    await p.locator('.model-open').first().waitFor()
    assert.equal(new URL(p.url()).hash, '#catalog')
    assert.equal(sent, 0)
  } finally {
    gate.resolve()
  }
  assert.deepEqual(errors, [])
  console.log(engine.name(), '02.11/17.03 · 930, 1435, ошибки, точные минуты, смена дня, сеть · OK')
} catch (error) {
  console.error((await p.locator('body').innerText()).slice(-720))
  throw error
} finally {
  await browser.close()
}
