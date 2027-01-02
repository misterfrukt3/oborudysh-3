/** Disposable demo only. A fresh database per browser, no Telegram bridge. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
const modal = (p) => p.getByRole('dialog')
const card = (p, name) => p.locator('.kit-card').filter({ hasText: name })
const field = (p, name) => p.getByLabel(name, { exact: true })
async function open(who, width) {
  const p = await browser.newPage({
    viewport: { width, height: width < 600 ? 680 : 900 },
    isMobile: width < 600,
    hasTouch: width < 600,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(25000)
  p.on('pageerror', (e) => errors.push(String(e)))
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  await p.goto(new URL('/?as=' + who + '#kits', site).href)
  await card(p, 'Интервью').waitFor()
  return p
}
async function fit(p) {
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.kit-grid,.kit-card,dialog,.modal-body,.gear-line,.rent-counter,.apphead',
      ),
    ]
      .filter((x) => x.scrollWidth - x.clientWidth > 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [], p.url())
}
async function sent(p, name) {
  await p.waitForTimeout(460) // общая защита от второго клика в той же точке после перехода
  const [r] = await Promise.all([
    p.waitForResponse((r) => r.url().endsWith('/rental/kits') && r.request().method() === 'POST'),
    button(modal(p), name).click(),
  ])
  assert.equal(r.status(), 200, JSON.stringify(await r.json()))
  await modal(p).waitFor({ state: 'hidden' })
  return r.request().postDataJSON()
}
async function savedCart(p, name) {
  await p.waitForTimeout(460)
  const [r] = await Promise.all([
    p.waitForResponse((r) => r.url().endsWith('/rental/draft') && r.request().method() === 'PUT'),
    button(modal(p), name).click(),
  ])
  assert.equal(r.status(), 200, JSON.stringify(await r.json()))
  await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
  return r.request().postDataJSON().data
}
async function edit(p, name) {
  await card(p, name).click()
  await p.waitForTimeout(460)
  await button(modal(p), 'Изменить сам набор').click()
  await modal(p).getByLabel('Название набора').waitFor()
  await modal(p).getByLabel('Добавить модель').waitFor()
}
async function moreKits(p) {
  await button(p, 'Подобрать технику').click()
  await p.waitForTimeout(460)
  await button(p, 'Готовые наборы').click()
  await p.waitForTimeout(460)
  await button(p, 'Мои наборы').click()
}

async function previewDates(who, width) {
  const p = await open(who, width)
  const dlg = modal(p)
  const interview = card(p, 'Интервью')
  assert.equal(await interview.locator('.kit-art img').count(), 3)
  assert.match(await interview.locator('.kit-summary').innerText(), /\d+ поз\. · \d+ шт\./)
  await interview.getByText('Нужны даты', { exact: true }).waitFor()
  const writes = []
  p.on('request', (r) => {
    if (r.method() === 'PUT' || (r.method() === 'POST' && r.url().endsWith('/rental/bookings')))
      writes.push(new URL(r.url()).pathname)
  })
  const pick = async () => {
    await card(p, 'Интервью').click()
    await button(dlg, 'Увеличить · Sony α7 IV').click()
    await button(dlg, 'Проверить наличие на дату').click()
    await field(dlg, 'Дата · Выдача').fill('19012027')
    await field(dlg, 'Время · Выдача').fill('0930')
    await field(dlg, 'Дата · Возврат').fill('2027-01-20')
    await field(dlg, 'Время · Возврат').fill('18:15')
    await dlg.getByText('На этот срок всё доступно', { exact: true }).waitFor()
    await fit(p)
    await button(dlg, 'Вернуться к набору').click()
    await dlg.getByText('Москва · 32 ч 45 мин', { exact: true }).waitFor()
    assert.equal(await field(dlg, 'Количество · Sony α7 IV').inputValue(), '2')
  }
  await pick()
  await button(dlg, 'Изменить').click()
  await field(dlg, 'Дата · Возврат').fill('21.01.2027')
  await button(dlg, 'Отмена').click()
  await dlg.getByText('Москва · 32 ч 45 мин', { exact: true }).waitFor()
  // The two cancel buttons can occupy the same point in successive dialogs.
  await p.waitForTimeout(470)
  await button(dlg, 'Отмена').click()
  await dlg.waitFor({ state: 'hidden' })
  await p.waitForTimeout(500)
  assert.deepEqual(writes, [])
  await pick()
  const draft = await savedCart(p, 'Добавить в корзину')
  assert.equal(draft.start, '2027-01-19T09:30:00+03:00')
  assert.equal(draft.end, '2027-01-20T18:15:00+03:00')
  assert.equal(draft.items[1], 2)
  assert.equal(await p.locator('[data-range-editor]').count(), 0)
  assert.equal(await button(p, 'Применить срок').count(), 0)
  await fit(p)
  await button(p, 'Изменить').click()
  await p.locator('[data-range-editor]').waitFor()
  assert.equal(await field(p, 'Дата · Выдача').inputValue(), '19.01.2027')
  assert.equal(await field(p, 'Время · Возврат').inputValue(), '18:15')
  await button(p, 'Перейти к оформлению').click()
  await p.getByText('Москва · 32 ч 45 мин', { exact: true }).waitFor()
  assert.deepEqual(writes, ['/api/v3/rental/draft'])
  await p.close()
}

async function memberFlow() {
  const p = await open('member', 320)
  await fit(p)
  assert.equal(await button(p, 'Создать общий набор').count(), 0)
  await card(p, 'Интервью').click()
  const dlg = modal(p)
  await dlg.getByText(/Наличие проверим/).waitFor()
  assert.equal(await button(dlg, 'Изменить сам набор').count(), 0)
  await fit(p)
  await button(dlg, 'Увеличить · Sony α7 IV').click()
  assert.equal(await field(dlg, 'Количество · Sony α7 IV').inputValue(), '2')
  const original = await savedCart(p, 'Добавить в корзину')
  assert.equal(original.items[1], 2)
  await button(p, 'Сохранить как набор').click()
  await dlg.getByLabel('Название набора').fill('Личный комплект')
  await dlg.getByLabel('Добавить модель').selectOption('8')
  await button(dlg, 'Увеличить · amaran PT4c').click()
  await dlg.getByText('Всего · Световая трубка × 4, Длинная сумка × 2', { exact: true }).waitFor()
  assert.equal(await dlg.getByRole('checkbox').count(), 0)
  await fit(p)
  const saved = await sent(p, 'Сохранить')
  assert.equal(saved.shared, false)
  assert.deepEqual(saved.items, { ...original.items, 8: 2 })
  assert.equal(await field(p, 'Количество · amaran PT4c').count(), 0)
  await moreKits(p)
  await edit(p, 'Личный комплект')
  await dlg.getByLabel('Название набора').fill('На выезде')
  await button(dlg, 'Уменьшить · Sony α7 IV').click()
  await button(dlg, 'Уменьшить · DJI Mic 2').click()
  await dlg.getByLabel('Добавить модель').selectOption('11')
  const changed = await sent(p, 'Сохранить')
  assert.equal(changed.items[1], 1)
  assert.equal(changed.items[11], 1)
  assert.equal(changed.items[6], undefined)
  await card(p, 'На выезде').click()
  assert(await button(dlg, 'Добавить в корзину').isDisabled())
  await button(dlg, 'Добавить к текущему').click()
  await dlg.getByText('Нужно 3 · в рентале 2', { exact: true }).first().waitFor()
  await fit(p)
  await field(dlg, 'Замена · Sony α7 IV').selectOption('4')
  assert.equal(await field(dlg, 'Количество · Sony α7S III').inputValue(), '1')
  await button(dlg, 'Отмена').click()
  await card(p, 'На выезде').click()
  assert.equal(await field(dlg, 'Количество · Sony α7S III').count(), 0)
  await button(dlg, 'Заменить состав').click()
  const replaced = await savedCart(p, 'Добавить в корзину')
  assert.deepEqual(replaced.items, changed.items)
  assert.equal(await p.locator('[data-range-editor]').count(), 1)
  assert.equal(await button(p, 'Применить срок').count(), 0)
  const days = p.locator('[data-day]:not([disabled])')
  await days.first().waitFor()
  const day = await days.evaluateAll((days) =>
    days
      .slice(1)
      .map((d) => d.dataset.day)
      .find((d) => new Date(d + 'T08:00:00Z').getUTCDay() === 2),
  )
  assert(day)
  const select = p.locator('[data-day="' + day + '"]')
  await select.click()
  await p.waitForTimeout(470)
  await select.click()
  await p.getByText('На этот срок всё доступно', { exact: true }).first().waitFor()
  await p.getByText('Черновик сохранён', { exact: true }).first().waitFor()
  await moreKits(p)
  await card(p, 'На выезде').click()
  await button(dlg, 'Добавить к текущему').click()
  const demand = p.waitForRequest((r) => r.url().endsWith('/reports/demand'))
  const merged = await savedCart(p, 'Добавить доступное')
  assert.equal((await demand).postDataJSON().starts, merged.start)
  assert.equal(merged.items[1], 2)
  assert.equal(merged.items[11], 2)
  assert.equal(merged.items[8], 2)
  assert.equal(merged.start.slice(0, 10), day)
  await fit(p)
  await moreKits(p)
  await edit(p, 'На выезде')
  await button(dlg, 'Удалить набор').click()
  await p.waitForTimeout(460)
  await button(dlg, 'Оставить').click()
  await p.waitForTimeout(460)
  await button(dlg, 'Удалить набор').click()
  await sent(p, 'Удалить')
  await card(p, 'На выезде').waitFor({ state: 'hidden' })
  await button(p, 'Media BMSTU').click()
  await card(p, 'Интервью').click()
  assert.equal(await field(dlg, 'Количество · Sony α7 IV').inputValue(), '1')
  await button(dlg, 'Добавить к текущему').click()
  await dlg.getByText('В корзине 2 + из набора 1', { exact: true }).first().waitFor()
  await p.close()
}

async function sharedFlow() {
  const senior = await open('senior', 1280)
  const dlg = modal(senior)
  const name = 'Кино и звук'
  await button(senior, 'Создать общий набор').click()
  await dlg.getByLabel('Название набора').fill(name)
  await dlg.getByLabel('Для какой съёмки').fill('Проба камер')
  for (const id of ['15', '1', '7']) await dlg.getByLabel('Добавить модель').selectOption(id)
  await fit(senior)
  const fresh = await sent(senior, 'Сохранить')
  assert(fresh.shared && !fresh.published)
  await card(senior, name).getByText('Черновик', { exact: true }).waitFor()
  const admin = await open('admin', 390)
  assert.equal(await card(admin, name).count(), 0)
  await edit(senior, name)
  await dlg.getByLabel('Опубликовать для участников').check()
  assert((await sent(senior, 'Сохранить')).published)
  await admin.reload()
  await card(admin, name).click()
  const team = modal(admin)
  await button(team, 'Добавить в корзину').waitFor()
  assert.equal(await button(team, 'Изменить сам набор').count(), 0)
  assert.equal(await team.getByText(/Только для глав/).count(), 0)
  await fit(admin)
  const member = await open('member', 390)
  await card(member, name).click()
  const other = modal(member)
  // The participant saved a cart in memberFlow. Preview replacing that cart without applying it.
  await button(other, 'Заменить состав').click()
  await other.getByText(/Только для глав/).waitFor()
  assert.equal(await button(other, 'Изменить сам набор').count(), 0)
  assert(await button(other, 'Добавить в корзину').isDisabled())
  await fit(member)
  await edit(senior, name)
  await dlg.getByLabel('Опубликовать для участников').uncheck()
  assert.equal((await sent(senior, 'Сохранить')).published, false)
  await button(other, 'Добавить доступное').click()
  await other.getByText(/Корзина не изменена/).waitFor()
  await edit(senior, name)
  await button(dlg, 'Удалить набор').click()
  await sent(senior, 'Удалить')
  await card(senior, name).waitFor({ state: 'hidden' })
  await admin.close()
  await member.close()
  await senior.close()
}

try {
  await memberFlow()
  await previewDates('head', 390)
  await previewDates('tech', 1366)
  await sharedFlow()
  assert.deepEqual(errors, [])
  console.log(
    engine.name(),
    '03.11–13, 19.08 · срок до применения, отмена без записи, сохранение, права, публикация, замена, объединение, удаление · OK',
  )
} catch (err) {
  for (const context of browser.contexts())
    for (const p of context.pages()) {
      console.error(
        new URL(p.url()).hash,
        ((await p.locator('dialog[open]').count())
          ? await modal(p).innerText()
          : await p.locator('body').innerText()
        ).slice(-900),
      )
    }
  throw err
} finally {
  await browser.close()
}
