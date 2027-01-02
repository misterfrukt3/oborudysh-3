/** 06.01. No implicit overwrite, no equipment hold, server Moscow time on a differently set phone. */
import assert from 'node:assert/strict'
import { realpathSync, utimesSync } from 'node:fs'
import { basename, join } from 'node:path'
import { actor } from './loopback-actor.mjs'
import { scenarios, site } from './pilot-cart-browser.mjs'

const file = realpathSync(process.env.TEST_CLOCK)
assert(file.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
assert.equal(basename(file), process.env.TEST_ENGINE + '.clock')
const member = await actor('member')
const draft = () => member('rental/draft')
const day = 86400000
await scenarios(async function earlyDraft({ page: p, scheme, goto, button, act, save, fit, writes }) {
  const first = scheme === 'light'
  const kind = first ? '626' : '628'
  const date = first ? '2027-01-27' : '2027-01-28'
  const title = 'Запись в ' + kind
  const spec = {
    title,
    org: 'Media BMSTU',
    kind,
    start: date + 'T15:17:00+03:00',
    end: date + 'T16:17:00+03:00',
  }
  const studio = await member('rental/bookings', spec)
  const path = 'booking/' + studio.number
  const readStudio = () => member('rental/' + path)
  if (!first) {
    const prior = await draft()
    await member(
      'rental/draft',
      {
        version: prior.version,
        data: {
          ...prior.data,
          note: 'Только для старой съёмки',
          purpose: 'Интервью',
          responsible: true,
          own: ['lens:1'],
        },
      },
      'PUT',
    )
  }
  const before = await draft()
  const entry = first ? 'Подобрать оборудование' : 'Готовые наборы'
  await goto(path)
  await act(entry)
  const window = p.locator('[data-draft-window]')
  await window.waitFor()
  const text = await window.innerText()
  assert.match(text, first ? /20 января 2027/ : /21 января 2027/)
  assert.match(text, /15:17 мск/)
  assert.match(text, /10 дней с последней правки/)
  assert.match(text, /Бронь студии останется в силе/)
  await fit('studio-offer')
  await act('Не менять')
  assert.deepEqual(await draft(), before)
  assert.equal(writes.length, 0)
  await act(entry)
  await window.waitFor()
  if (!first) {
    await button('Заменить черновик').waitFor()
    await p.getByText(/Уже есть черновик «Запись в 626»/).waitFor()
  }
  const sent = await save(() => act(first ? 'Собрать черновик на 10 дней' : 'Сохранить текущий состав'))
  assert.equal(sent.studioVersion, studio.version)
  assert.equal(sent.data.linked, studio.number)
  assert.equal(sent.data.title, title)
  assert.equal(Date.parse(sent.data.start), Date.parse(spec.start))
  assert.equal(Date.parse(sent.data.end), Date.parse(spec.end))
  assert.deepEqual(sent.data.items, first ? {} : { 1: 1 })
  assert.deepEqual(sent.data.own, first ? [] : ['lens:1'])
  assert.equal(sent.data.responsible, false)
  assert.equal(sent.data.note, '')
  assert.equal(sent.data.purpose, '')
  if (first) {
    await p.locator('.model-tile').first().waitFor()
    const edited = await save(() => act('Добавить · Sony α7 IV'))
    assert.deepEqual(edited.data.items, { 1: 1 })
    assert.equal(edited.data.linked, studio.number)
  } else {
    await p.locator('.kit-card').first().waitFor()
  }
  const saved = await draft()
  assert.equal(Date.parse(saved.expires) - Date.parse(saved.updated), 10 * day)
  await p.goto(site.origin + '/?as=member&open=cart#gear-cart')
  await p.locator('.gear-basket').waitFor()
  await window.waitFor()
  assert.match(await window.innerText(), /Черновик доступен до 28 января 2027.*09:00 мск/)
  assert.equal(await button('Перейти к оформлению').count(), 0)
  await button('Вернуться к брони студии').scrollIntoViewIfNeeded()
  await fit('studio-cart')
  await act('Вернуться к брони студии')
  await button('Подобрать оборудование').waitFor()
  assert.deepEqual(await draft(), saved)
  const current = await readStudio()
  assert.equal(current.version, studio.version)
  assert.equal(current.closed, null)
  assert.equal(current.links.length, 0)
  if (!first) {
    await act('Подобрать оборудование')
    const blank = await save(() => act('Заменить черновик'))
    assert.deepEqual(blank.data.items, {})
    const edited = await save(() => act('Добавить · Sony α7 IV'))
    assert.deepEqual(edited.data.items, { 1: 1 })
    // At the exact opening minute, a fresh session can continue without another copy.
    const opens = (Date.parse(spec.start) - 7 * day) / 1000
    utimesSync(file, opens, opens)
    await p.goto(site.origin + '/?as=member&reopen=1#gear-cart')
    await p.locator('.gear-basket').waitFor()
    await act('Перейти к оформлению')
    assert.equal(await window.count(), 0)
    assert.equal(await p.locator('#field-title').inputValue(), title)
    const fresh = await actor('member')
    assert.deepEqual((await fresh('rental/draft')).data, edited.data)
    assert.equal((await fresh('rental/' + path)).links.length, 0)
    await fit('studio-open')
  }
})
