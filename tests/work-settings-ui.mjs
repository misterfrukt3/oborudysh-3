/** Two staff sessions share only the disposable loopback database. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { repeatCommand } from './repeat-command.mjs'

const url = new URL(process.env.BASE_URL)
assert.equal(url.hostname, '127.0.0.1')
assert.equal(url.protocol, 'http:')
const engine = process.env.TEST_ENGINE
const browser = await (engine === 'webkit' ? webkit : chromium).launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
const save = (p) => button(p, 'Сохранить')
const place = (p) => p.getByLabel('Место 1', { exact: true })
const endpoint = url.origin + '/api/v3/work/settings'
let writes = 0
async function open(actor, phone) {
  const page = await browser.newPage({
    viewport: phone ? { width: 320, height: 680 } : { width: 1366, height: 1000 },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: phone ? 'light' : 'dark',
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(16000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status())
  })
  await page.route('**/*', (r) => {
    const req = r.request()
    if (new URL(req.url()).origin !== url.origin) {
      errors.push('Внешняя сеть')
      return r.abort()
    }
    if (req.url() === endpoint && req.method() === 'PUT') writes++
    return r.continue()
  })
  await page.goto(url.origin + '/?as=' + actor + '#work-settings')
  await place(page).waitFor()
  return page
}
try {
  const lead = await open('senior', false)
  const other = await open('second', true)
  const old = await place(lead).inputValue()
  await place(other).fill('Стойка в фойе')
  await place(lead).fill('Учебный зал')
  await repeatCommand(
    lead,
    save(lead),
    'work/settings',
    async () => {
      await lead.getByText('Условия сохранены', { exact: true }).first().waitFor()
      await lead.locator('.wk input').first().waitFor()
    },
    { method: 'PUT', delay: 650, after: true },
  )
  assert.equal(writes, 1, 'Повтор на том же месте не меняет версию дважды')
  assert(await save(lead).isDisabled(), 'Повторное сохранение без правок закрыто')
  assert.equal(await place(lead).inputValue(), 'Учебный зал')
  await place(lead).fill(' Учебный зал ')
  assert(await save(lead).isDisabled(), 'Пробелы по краям не меняют условия')
  await place(lead).fill(old)
  assert(await save(lead).isEnabled())
  await button(lead, 'Главная').first().press('Enter')
  await button(lead, 'Остаться').press('Enter')
  assert.equal(await place(lead).inputValue(), old)
  await other.bringToFront()
  await other.getByText('Условия уже изменились', { exact: true }).waitFor()
  assert.equal(await place(other).inputValue(), 'Стойка в фойе')
  await other.getByText('Учебный зал', { exact: true }).waitFor()
  assert(await save(other).isDisabled())
  const overflow = await other.locator('.wk').evaluate((x) => x.scrollWidth - x.clientWidth)
  assert(overflow <= 2)
  await button(other, 'Отбросить мои правки').press('Enter')
  assert.equal(await place(other).inputValue(), 'Учебный зал')
  assert(await save(other).isDisabled())
  await other.getByLabel('Снимков за одну сдачу').selectOption({ label: '4' })
  await button(other, 'Ещё место').press('Enter')
  await other.getByLabel('Место 2', { exact: true }).fill('Стойка в фойе')
  const saved = other.waitForResponse((r) => r.request().method() === 'PUT' && r.url() === endpoint)
  await save(other).tap()
  assert.equal((await saved).status(), 200)
  await other.reload()
  await other.getByLabel('Место 2', { exact: true }).waitFor()
  assert.equal(await other.getByLabel('Место 2', { exact: true }).inputValue(), 'Стойка в фойе')
  assert.equal(await other.getByLabel('Снимков за одну сдачу').inputValue(), '4')
  assert(await save(other).isDisabled())
  assert.equal(writes, 2)
  assert.deepEqual(errors, [])
  console.log(engine, '· условия сдачи, долгий ответ, две вкладки, защита правок · OK')
} finally {
  await browser.close()
}
