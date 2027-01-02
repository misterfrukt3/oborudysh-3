/** 03.07. Replace only a shortage, merge quantities, preserve dates and all other lines. */
import assert from 'node:assert/strict'
import { actor } from './loopback-actor.mjs'
import { scenarios } from './pilot-cart-browser.mjs'

const [owner, other] = await Promise.all(['member', 'head'].map(actor))
const period = (day) => ({
  start: '2027-01-' + day + 'T13:00:00+03:00',
  end: '2027-01-' + day + 'T17:00:00+03:00',
})
const event = { title: 'Проба с камерой', org: 'Media BMSTU' }
const reserve = async (day, items) =>
  other('rental/bookings', {
    kind: 'equipment',
    ...event,
    ...period(day),
    items,
    draftVersion: (await other('rental/draft')).version,
  })
const put = async (data) =>
  owner(
    'rental/draft',
    {
      version: (await owner('rental/draft')).version,
      data,
    },
    'PUT',
  )

await scenarios(async function alternatives({ page: p, scheme, goto, save, fit, writes }) {
  const day = scheme === 'light' ? 19 : 21
  await reserve(day, { 1: 1, 6: 2 })
  const meta = {
    ...event,
    ...period(day),
    note: 'Оставить штатив',
    responsible: false,
    own: ['lens:1'],
    purpose: 'Видео',
  }
  await put({ ...meta, items: { 1: 2, 2: 1, 6: 3, 7: 1, 10: 1 } })
  const alternative = (name) => p.getByLabel('Замена · ' + name, { exact: true })
  const camera = alternative('Sony α7 IV')
  const sound = alternative('DJI Mic 2')
  await goto('gear-cart')
  await camera.waitFor()
  await sound.waitFor()
  // The chosen Sony lens still fits, the incompatible Canon and the special camera are excluded.
  assert.deepEqual(await camera.locator('option').evaluateAll((a) => a.map((x) => x.value)), ['', '4'])
  assert.deepEqual(await sound.locator('option').evaluateAll((a) => a.map((x) => x.value)), ['', '7'])
  assert.match(await sound.locator('option').last().innerText(), /заменить 1 шт/)
  await fit('swap')
  const after = await save(() => camera.selectOption('4'))
  assert.deepEqual(after.data, { ...meta, items: { 1: 1, 2: 1, 4: 1, 6: 3, 7: 1, 10: 1 } })
  await sound.waitFor()
  const partial = await save(() => sound.selectOption('7'))
  assert.deepEqual(partial.data, { ...meta, items: { 1: 1, 2: 1, 4: 1, 6: 2, 7: 2, 10: 1 } })
  await p
    .getByText(/Подходящей свободной замены нет/)
    .first()
    .waitFor()
  assert.equal(await sound.count(), 0)
  await p.reload()
  await p
    .getByText(/Подходящей свободной замены нет/)
    .first()
    .waitFor()
  assert.deepEqual((await owner('rental/draft')).data, partial.data)
  assert.equal(writes.length, 2)
  await fit('swap-partial')

  // Place a competing reservation after selection but before the verification request reaches the server.
  const next = day + 1
  await reserve(next, { 1: 2 })
  await put({ ...meta, ...period(next), items: { 1: 1, 10: 1 } })
  await p.reload()
  await camera.waitFor()
  const before = await owner('rental/draft')
  const gate = Promise.withResolvers()
  let hold = true
  await p.route('**/api/v3/planning', async (route) => {
    const body = route.request().postDataJSON()
    if (hold && body.view === 'cart' && !body.month) {
      hold = false
      // In dark mode let a newer monthly preview reach the screen first.
      const delayed = scheme === 'dark' ? await route.fetch() : undefined
      await reserve(next, { 4: 1 })
      if (delayed) {
        await p.waitForFunction(() => {
          const field = document.querySelector('[aria-label="Замена · Sony α7 IV"]')
          return (
            field &&
            field.disabled &&
            !field.querySelector('[value="4"]') &&
            field.querySelector('[value="5"]') !== null
          )
        })
        gate.resolve()
        return route.fulfill({ response: delayed })
      }
      gate.resolve()
    }
    await route.fallback()
  })
  const rechecked = p.waitForResponse(
    (r) =>
      r.url().endsWith('/api/v3/planning') &&
      r.request().postDataJSON().view === 'cart' &&
      !r.request().postDataJSON().month,
  )
  await camera.selectOption('4')
  assert.equal((await rechecked).status(), 200)
  await gate.promise
  await p.waitForFunction(() => {
    const field = document.querySelector('[aria-label="Замена · Sony α7 IV"]')
    return (
      field &&
      !field.disabled &&
      !field.querySelector('[value="4"]') &&
      field.querySelector('[value="5"]') !== null
    )
  })
  assert.equal(writes.length, 2)
  assert.deepEqual(await owner('rental/draft'), before)
  const moved = await save(() => camera.selectOption('5'))
  assert.deepEqual(moved.data, { ...meta, ...period(next), items: { 5: 1, 10: 1 }, own: [] })
  await camera.waitFor({ state: 'hidden' })
  assert.equal(writes.length, 3)
  assert.deepEqual((await owner('rental/draft')).data, moved.data)
  await fit('swap-done')
})
