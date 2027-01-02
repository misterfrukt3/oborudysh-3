/** Per-model package contents. Only the disposable loopback instance supplied by browser_suite. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const scheme = process.env.TEST_SCHEME || 'dark'
const errors = []
const name = 'Контровой свет'
const original = 'Свет в дорогу'
const perUnit = 'В комплекте · Фильтр × 3, Чехол × 1'
const button = (where, label) => where.getByRole('button', { name: label, exact: true })
const field = (where, label) => where.getByLabel(label, { exact: true })

async function open(actor, path, width) {
  const phone = width < 600
  const page = await browser.newPage({
    viewport: { width, height: phone ? 720 : 820 },
    isMobile: phone,
    hasTouch: phone,
    reducedMotion: 'reduce',
    colorScheme: scheme,
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(18000)
  page.on('pageerror', (err) => errors.push(err.message))
  page.on('response', (r) => {
    if (r.status() >= 500) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  await page.goto(new URL('/?as=' + actor + '#' + path, site).href)
  return page
}

async function fit(p, label) {
  await p.evaluate(() => document.fonts.ready)
  const bad = await p
    .locator(
      'body,.work,.inv,.inv-stack,.inv-part,.model-tile,.gear-stock,.gear-line,.rent-counter,dialog[open],.modal-body',
    )
    .evaluateAll((nodes) =>
      nodes
        .filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 2)
        .map((e) => [e.className, e.scrollWidth, e.clientWidth]),
    )
  assert.deepEqual(bad, [], label)
  if (process.env.PACKAGE_SHOTS)
    await p.screenshot({ path: 'tmp/contents-' + engine.name() + '-' + scheme + '-' + label + '.png' })
}

async function edit() {
  const p = await open('senior', 'inventory', 320)
  const dialog = p.getByRole('dialog')
  const click = async (label, where = dialog) => {
    const target = button(where, label)
    await target.scrollIntoViewIfNeeded()
    // Successive modal actions may occupy the same point after navigation.
    await p.waitForTimeout(460)
    await target.tap()
  }
  const toggle = field(dialog, 'Неделимый комплект')
  const part = (n) => field(dialog, 'Позиция ' + n)
  const quantity = (n) => field(dialog, 'Количество в комплекте · ' + n)
  await click('Добавить оборудование', p)
  await click('Новая модель')
  await field(dialog, 'Короткое название').fill(original)
  await field(dialog, 'Полное название').fill('Свет на выезд')
  await field(dialog, 'Производитель').fill('Учебный')
  await dialog.getByRole('combobox', { name: 'Категория' }).selectOption('5')
  await field(dialog, 'Максимум одновременно в рентале').fill('3')
  await field(dialog, 'Краткое описание').fill('Для интервью')
  await field(dialog, 'Опубликовать модель').check()
  await toggle.check()
  await part(1).fill('Фильтр')
  await quantity(1).fill('0')
  assert(await button(dialog, 'Сохранить модель').isDisabled())
  await quantity(1).fill('3')
  await click('Добавить позицию')
  await part(2).fill('  фИльтр  ')
  await dialog.getByText(/Такая позиция уже есть/).waitFor()
  assert(await button(dialog, 'Сохранить модель').isDisabled())
  await part(2).fill('Чехол')
  await click('Добавить позицию')
  await part(3).fill('Держатель')
  await click('Удалить позицию 3')
  await dialog.getByText('В двух комплектах · Фильтр × 6, Чехол × 2').waitFor()
  await toggle.uncheck()
  await field(dialog, 'Что входит в одну единицу').waitFor()
  await toggle.check()
  assert.equal(await quantity(1).inputValue(), '3')
  await part(2).evaluate((e) => e.scrollIntoView({ block: 'center' }))
  await fit(p, 'editor')
  await click('Как увидит участник')
  await dialog.getByText(perUnit, { exact: true }).waitFor()
  await click('Сохранить модель')
  await p.getByRole('heading', { name: original, exact: true }).waitFor()
  await click('Добавить экземпляры', p)
  await field(dialog, 'Номера наклеек через запятую').fill('1, 2, 3')
  await click('Создать паспорта')
  await p.getByText('Паспорта · 3', { exact: true }).waitFor()
  await click('Изменить модель', p)
  await field(dialog, 'Короткое название').fill(name)
  await field(dialog, 'Полное название').fill('Новая версия')
  assert(await toggle.isChecked())
  await click('Сохранить модель')
  await p.getByRole('heading', { name, exact: true }).waitFor()
  await p.reload()
  await click('Создать копию', p)
  assert(await toggle.isChecked())
  assert.equal(await part(2).inputValue(), 'Чехол')
  assert.equal(await quantity(1).inputValue(), '3')
  await p.close()
}

async function select() {
  const p = await open('member', 'catalog', 390)
  const tile = p.locator('.model-tile').filter({ hasText: name })
  await p.getByRole('searchbox').first().fill(name)
  await tile.getByText(perUnit, { exact: true }).waitFor()
  await button(tile, 'Добавить · ' + name).tap()
  await button(tile, 'Увеличить · ' + name).tap()
  const two = 'Всего · Фильтр × 6, Чехол × 2'
  await tile.getByText(two).waitFor()
  await fit(p, 'catalog')
  await button(tile, 'Открыть · ' + name).tap()
  const card = p.locator('.gear-product-main')
  await field(card, 'Количество · ' + name).fill('3')
  const three = 'Всего · Фильтр × 9, Чехол × 3'
  await card.getByText(three).waitFor()
  await fit(p, 'product')
  await button(card, 'Корзина · 3').tap()
  const basket = p.locator('.gear-basket')
  await basket.getByText(three).waitFor()
  await button(basket, 'Уменьшить · ' + name).tap()
  await basket.getByText(two).waitFor()
  await fit(p, 'basket')
  await p.setViewportSize({ width: 1366, height: 900 })
  await button(basket, 'Уменьшить · ' + name).click()
  await basket.getByText(perUnit, { exact: true }).waitFor()
  assert.equal(await basket.getByText(/Всего · Фильтр/).count(), 0)
  await fit(p, 'desktop')
  await p.close()
}

try {
  await edit()
  await select()
  assert.deepEqual(errors, [])
  console.log(engine.name(), scheme, '✓ Неделимый комплект · создание, состав, копия, новое имя и корзина')
} finally {
  await browser.close()
}
