/** Условия сдачи. Только временная база браузерной проверки на этой машине. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert.equal(site.hostname, '127.0.0.1')
assert.equal(site.protocol, 'http:')
const engine = process.env.TEST_ENGINE
const scheme = process.env.TEST_SCHEME || 'light'
const browser = await (engine === 'webkit' ? webkit : chromium).launch()
const errors = []
const writes = []
const endpoint = site.origin + '/api/v3/work/settings'
const term = (p) => p.getByLabel('Хранить фото сдачи, мес.')
const button = (p, name) => p.getByRole('button', { name, exact: true })
const save = (p) => button(p, 'Сохранить')
const dialog = (p) => p.getByRole('dialog', { name: 'Сократить срок хранения?' })

async function open(actor, phone = false) {
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1366, height: 900 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: scheme,
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(18000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status())
  })
  await page.route('**/*', (route) => {
    const req = route.request()
    if (new URL(req.url()).origin !== site.origin) {
      errors.push('Внешний запрос')
      return route.abort()
    }
    if (req.url() === endpoint) {
      if (['admin', 'member'].includes(actor)) errors.push('Открыт доступ к настройкам')
      if (req.method() === 'PUT') writes.push(req.postDataJSON())
    }
    return route.continue()
  })
  await page.goto(site.origin + '/?as=' + actor + '#work-settings')
  return page
}

async function frame(page, name) {
  await page.evaluate(() => document.fonts.ready)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2))
  if (process.env.RETENTION_SHOTS === '1')
    await page.screenshot({
      path: 'tmp/retention-' + engine + '-' + scheme + '-' + name + '.png',
      animations: 'disabled',
    })
}

async function saved(page, action) {
  const pending = page.waitForResponse((r) => r.url() === endpoint && r.request().method() === 'PUT')
  await action()
  assert.equal((await pending).status(), 200)
  await page.getByText('Условия сохранены', { exact: true }).first().waitFor()
}

try {
  for (const role of ['member', 'admin']) {
    const page = await open(role)
    await page.locator('[data-screen="home"]').waitFor()
    assert.equal(await term(page).count(), 0)
    await page.close()
  }
  const other = await open('second')
  await term(other).fill('18')
  const phone = await open('senior', true)
  assert.equal(await term(phone).inputValue(), '12')
  const panel = await phone.locator('[data-step="work-settings"] .panel').first().boundingBox()
  assert(panel.x >= 10 && panel.x + panel.width <= 310)
  assert(await save(phone).isDisabled())
  for (const invalid of ['', '0', '-1', '1.5', '121']) {
    await term(phone).fill(invalid)
    assert.equal(await term(phone).getAttribute('aria-invalid'), 'true')
    assert(await save(phone).isDisabled())
  }
  await term(phone).fill('2')
  await phone.getByText(/Копии в закрытом канале Telegram сохраняются независимо/).waitFor()
  await term(phone).blur()
  await term(phone).evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await frame(phone, 'months')
  await save(phone).tap()
  await dialog(phone).waitFor()
  assert.equal(writes.length, 0)
  assert((await dialog(phone).innerText()).includes('с 12 до 2 мес.'))
  assert(await dialog(phone).evaluate((d) => d.scrollWidth <= d.clientWidth + 2))
  await frame(phone, 'shorter')
  await button(phone, 'Отмена').tap()
  await dialog(phone).waitFor({ state: 'hidden' })
  assert.equal(writes.length, 0)
  assert.equal(await term(phone).inputValue(), '2')
  await save(phone).tap()
  await saved(phone, () => button(phone, 'Сократить до 2 мес.').tap())
  assert.equal(writes.length, 1)
  assert.equal(writes[0].retentionMonths, 2)
  assert.equal(writes[0].confirmShortening, true)
  await phone.reload()
  assert.equal(await term(phone).inputValue(), '2')
  assert(await save(phone).isDisabled())
  assert(await phone.locator('.wk').evaluate((x) => x.scrollWidth <= x.clientWidth + 2))
  await other.bringToFront()
  await other.getByText('Срок хранения фото сейчас · 2 мес.', { exact: true }).waitFor()
  assert.equal(await term(other).inputValue(), '18')
  assert(await save(other).isDisabled())
  await frame(other, 'desktop')
  await button(other, 'Отбросить мои правки').click()
  assert.equal(await term(other).inputValue(), '2')
  await term(other).fill('120')
  await saved(other, () => save(other).click())
  assert.equal(writes.length, 2)
  assert.equal(writes[1].retentionMonths, 120)
  assert.equal(writes[1].confirmShortening, undefined)
  await other.reload()
  assert.equal(await term(other).inputValue(), '120')
  assert.deepEqual(errors, [])
  console.log(engine, scheme, '· сроки фото сдачи, права, границы, подтверждение и две вкладки · OK')
} finally {
  await browser.close()
}
