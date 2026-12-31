/** Б5.3 — одна заявка, замена модели, приём с повреждением и решение старшего. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { engine, origin, phone, title, seen, tap, choose, button } from './phone-bridge.mjs'
import { issue, showHolder, checkReturn, assertToastClear } from './phone-equipment-flow.mjs'

const browser = await { chromium, webkit }[engine].launch()
const width = engine === 'chromium' ? 320 : 390
const theme = engine === 'chromium' ? 'light' : 'dark'
try {
  const owner = await phone(browser, 'owner', width, theme)
  const { p } = owner
  p.setDefaultTimeout(10500)
  const photo = async (n) => {
    await tap(p, 'Добавить учебный снимок')
    await p
      .locator('.wk-frame img')
      .nth(n - 1)
      .waitFor()
  }
  const work = async (action) => {
    const reply = await p.waitForResponse(
      (r) =>
        r.url() === origin + '/api/v3/work/1' &&
        r.request().method() === 'POST' &&
        r.request().postDataJSON().action === action,
    )
    assert(reply.ok(), action + ' ' + reply.status())
    return reply.request().postDataJSON()
  }
  const submit = async (label, action) => {
    const [data] = await Promise.all([work(action), tap(p, label)])
    return data
  }
  try {
    await issue(owner, 2)
    const exchange = p.getByRole('button', { name: 'Заменить', exact: true })
    assert.equal(await exchange.count(), 2)
    await tap(p, exchange.first())
    await seen(p, 'Свободных номеров нет. Проверь замену.')
    await p.getByLabel('Заменить модель 1').selectOption({ label: 'Sony α7S III' })
    assert.equal(
      await p.getByLabel('Заменить модель 1').locator('option:checked').innerText(),
      'Sony α7S III',
    )
    await tap(p, '№1')
    assert(await button(p, 'Подтвердить обмен').isDisabled())
    await photo(1)
    const swap = await submit('Подтвердить обмен', 'exchange')
    assert.equal(swap.photos.length, 1)
    await seen(p, 'Обмен записан')
    await title(p, 'Проверить изменения')
    assert((await submit('Согласовать', 'review')).accept)
    await seen(p, 'Состав согласован')
    await showHolder(p)
    await seen(p, 'На руках')
    console.log(engine, '· выданы №1 и №2, №1 обменяли на α7S III №1 со снимком и согласованием · OK')
    await checkReturn(p)
    const lines = p.locator('.wk-receive .wk-line')
    assert.equal(await lines.count(), 2)
    const same = lines.filter({ hasText: 'Sony α7 IV' })
    const changed = lines.filter({ hasText: 'Sony α7S III' })
    await same.getByText('№2', { exact: true }).waitFor()
    await changed.getByText('№1', { exact: true }).waitFor()
    await tap(p, same.locator('.wk-check'))
    await tap(p, changed.locator('.wk-inspect'))
    await changed.locator('select').first().selectOption('damage')
    await p.getByPlaceholder('Укажи детали для старшего').fill('Скол на крышке отсека')
    await p.getByLabel('Где оставили вещь').fill('Рубка, полка для проверки')
    const result = 'Зафиксировать результат'
    const block = async () =>
      assert(
        await button(p, result).isDisabled(),
        'Нельзя подтвердить повреждение без отдельного крупного плана',
      )
    await block()
    await assertToastClear(p, result)
    await photo(1)
    await block()
    await photo(2)
    await block()
    await p.getByLabel('Крупный план повреждения').selectOption({ label: 'Кадр 2' })
    await seen(p, 'Останется у получателя · 0')
    const received = await submit(result, 'receive')
    assert.equal(received.issues.length, 1)
    assert.equal(received.units.length, 1)
    assert.equal(received.photos.length, 2)
    assert.equal(received.issues[0].photo, received.photos[1])
    assert.equal(new Set([...swap.photos, ...received.photos]).size, 3)
    assert.notEqual(swap.old, received.issues[0].unit)
    assert.equal(swap.units[0].id, received.issues[0].unit)
    assert.notEqual(received.units[0], received.issues[0].unit)
    await tap(p, 'Случай №1')
    await title(p, 'Проблема №1')
    await seen(p, 'Скол на крышке отсека')
    await seen(p, 'Место · Рубка, полка для проверки')
    await p.getByRole('heading', { name: /Sony α7S III.*№1/ }).waitFor()
    console.log(
      engine,
      '· α7 IV №2 исправна, α7S III №1 повреждена, общий кадр и крупный план на месте · OK',
    )
    await p.getByLabel('Результат', { exact: false }).selectOption('repair')
    assert(await button(p, 'Записать решение').isDisabled())
    await p.getByPlaceholder('Укажи основание').fill('Согласовали замену крышки')
    const decision = await submit('Записать решение', 'resolve')
    assert.equal(decision.verdict, 'repair')
    await button(p, 'Открыть случай заново').waitFor()
    await assertToastClear(p, 'Открыть случай заново', 'Решение записано')
    await seen(p, 'Требуется ремонт')
    await tap(p, 'Передача · Техника №1')
    await seen(p, 'Проверка завершена. Бронь закрыта.')
    await showHolder(p)
    await seen(p, 'Завершена')
    await title(p, 'Итоговый состав')
    const models = p.locator('.bk-contents .bk-model')
    assert.deepEqual((await models.locator('b').allTextContents()).sort(), ['Sony α7 IV', 'Sony α7S III'])
    assert.equal(await models.getByText('1 шт.', { exact: true }).count(), 2)
    await title(p, 'Выдача и возврат')
    const movements = p.locator('.bk-followup .subcard')
    assert.equal(await movements.count(), 3)
    assert.equal(
      await movements.filter({ hasText: 'Заменено' }).getByText('Sony α7 IV №1', { exact: true }).count(),
      1,
    )
    assert.equal(
      await p.getByText(/Согласовали замену крышки|полка для проверки|Скол на крышке/).count(),
      0,
    )
    await tap(p, 'Мои брони')
    await tap(p, 'История')
    await tap(p, 'Фильтры')
    const search = p.getByPlaceholder('Номер, оборудование или мероприятие')
    const cards = p.locator('.my-grid .summary-card')
    for (const [q, n] of [
      ['A7M4', 1],
      ['Такой модели нет', 0],
      ['A7S3', 1],
    ]) {
      const [response] = await Promise.all([
        p.waitForResponse(
          (r) =>
            r.url() === origin + '/api/v3/planning' &&
            r.request().method() === 'POST' &&
            r.request().postDataJSON().q === q,
        ),
        search.fill(q),
      ])
      assert.equal((await response.json()).items.length, n)
      await cards.first().waitFor({ state: n ? 'visible' : 'hidden' })
      assert.equal(await cards.count(), n)
    }
    await tap(p, cards.first())
    await title(p, 'Итоговый состав')
    await tap(p, 'Повторить состав')
    const [draft] = await Promise.all([
      p.waitForResponse(
        (r) => r.url() === origin + '/api/v3/rental/draft' && r.request().method() === 'PUT',
      ),
      tap(p, 'Продолжить'),
    ])
    assert(draft.ok())
    assert.deepEqual(draft.request().postDataJSON().data.items, { 1: 1, 4: 1 })
    await title(p, 'Корзина')
    console.log(
      engine,
      '· в истории обе модели, в корзине только итоговый состав, повторного резерва нет · OK',
    )
    await choose(owner, 'self', 'intro')
    await owner.check()
    assert.equal(owner.writes(), 1)
    console.log(engine, '· решение о ремонте, закрытие, возврат к автору и личной анкете · OK')
  } catch (error) {
    await p
      .screenshot({ path: 'tmp/phone-incident-' + engine + '.png', animations: 'disabled' })
      .catch(() => {})
    console.error(engine, (await p.locator('body').innerText()).slice(-800))
    throw error
  }
} finally {
  await browser.close()
}
