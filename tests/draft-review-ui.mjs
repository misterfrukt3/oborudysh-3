/** Preserve the author's edits across reviews and require a new comparison after a sheet update. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const mobile = process.env.TEST_ENGINE === 'webkit'
const browser = await (mobile ? webkit : chromium).launch()
const errors = []
const api = site.origin + '/api/v3/'
const submit = 'Отправить изменения'
const repeat = 'Отправить повторно'
const btn = (p, name) => p.getByRole('button', { name, exact: true })
const press = (p, name) => btn(p, name).press('Enter')
const field = (p, name) => p.locator('#field-' + name)
const seen = (p, text) => p.getByText(text, { exact: true }).first().waitFor()
const confirm = (p) => p.getByRole('checkbox', { name: /сверил изменения с новым профилем/ })
const responses = []
async function open(alias, path = 'edit') {
  const p = await browser.newPage({
    viewport: mobile ? { width: 320, height: 680 } : { width: 1366, height: 840 },
    colorScheme: mobile ? 'dark' : 'light',
    hasTouch: mobile,
    isMobile: mobile,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(18000)
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('response', (r) => {
    if (r.status() >= 400 && !(r.url() === api + 'me/changes' && r.status() === 409))
      errors.push(r.status())
    if (
      r.url() === api + 'me/changes' ||
      (r.url().includes('/applications/') && r.url().endsWith('/actions'))
    )
      responses.push(r.status())
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    errors.push('Внешняя сеть')
    return r.abort()
  })
  await p.goto(site.origin + '/?as=' + alias + '#' + path)
  await field(p, 'last').waitFor()
  return p
}
async function edit(p, key, value) {
  const [res] = await Promise.all([
    p.waitForResponse(
      (r) =>
        r.url().startsWith(api + 'registration/drafts/') &&
        r.request().method() === 'PUT' &&
        r.request().postDataJSON().data[key] === value,
    ),
    field(p, key).fill(value),
  ])
  assert.equal(res.status(), 200)
  await seen(p, 'Черновик сохранён')
  return (await res.json()).version
}
async function send(p, path, name, status = 200) {
  const [reply] = await Promise.all([
    p.waitForResponse((r) => r.url() === api + path && r.request().method() === 'POST'),
    press(p, name),
  ])
  assert.equal(reply.status(), status)
  return [reply.request().postDataJSON(), await reply.json()]
}
async function refresh(senior, member, p, surname) {
  const sheet = await senior('test-table')
  sheet.data.rows.find((row) => row[0] === 'r10')[3] = surname
  await senior('test-table', sheet, 'PUT')
  await senior('sync', {})
  const latest = (await member('bootstrap')).me
  assert.equal(latest.profile.last, surname)
  await p.locator('.diff span').filter({ hasText: surname }).first().waitFor()
  await confirm(p).waitFor()
  await p.waitForFunction(
    () =>
      document.querySelector('#member-form input[type=checkbox]') &&
      [...document.querySelectorAll('#member-form label')].some(
        (l) => l.innerText.includes('сверил изменения') && !l.querySelector('input').checked,
      ),
  )
  assert.equal(await confirm(p).isChecked(), false)
  return latest.profileVersion
}
async function collision() {
  const p = await open('manual')
  const first = await edit(p, 'middle', 'Андреевна')
  const other = await open('manual')
  assert.equal(await field(other, 'middle').inputValue(), 'Андреевна')
  const second = await edit(other, 'middle', 'Ивановна')
  assert.equal(second, first + 1)
  await p.bringToFront()
  const [submitted, failure] = await send(p, 'me/changes', submit, 409)
  assert.equal(submitted.draftVersion, first)
  assert.equal(failure.code || failure.error?.code, 'DRAFT_CHANGED')
  await btn(p, 'Загрузить сохранённый').waitFor()
  assert.equal(await field(p, 'middle').inputValue(), 'Андреевна')
  await p.reload()
  await btn(p, 'Загрузить сохранённый').waitFor()
  await field(p, 'middle').fill('Матвеевна')
  await p.reload()
  await btn(p, 'Загрузить сохранённый').waitFor()
  assert.equal(await field(p, 'middle').inputValue(), 'Матвеевна')
  await press(p, 'Загрузить сохранённый')
  await p.waitForFunction(() => document.querySelector('#field-middle')?.value === 'Ивановна')
  await p.close()
  await other.close()
}
async function reviews() {
  const member = await actor('member')
  const senior = await actor('senior')
  const p = await open('member')
  const saved = await edit(p, 'middle', 'Алексеевна')
  await refresh(senior, member, p, 'Чистова')
  await confirm(p).check()
  const current = await refresh(senior, member, p, 'Снежная')
  assert.equal(await field(p, 'middle').inputValue(), 'Алексеевна')
  await press(p, submit)
  await seen(p, 'Сравни новые данные с предложением и подтверди отправку')
  await edit(p, 'last', 'Снежная')
  await confirm(p).check()
  const [request, app] = await send(p, 'me/changes', submit)
  assert.equal(request.comparedVersion, current)
  assert.equal(request.draftVersion, saved + 1)
  const path = 'applications/' + app.number
  await btn(p, 'Исправить запрос').waitFor()
  await press(p, 'Исправить запрос')
  await field(p, 'last').waitFor()
  await edit(p, 'middle', 'Богдановна')
  await senior(path + '/actions', {
    version: app.version,
    action: 'return',
    fields: ['middle'],
    reason: 'Проверь отчество',
  })
  await seen(p, 'Замечание старшего')
  await p.reload()
  await field(p, 'middle').waitFor()
  assert.equal(await field(p, 'middle').inputValue(), 'Богдановна')
  const prior = await senior(path)
  assert.equal(prior.status, 'correction')
  assert.equal(prior.data.middle, 'Алексеевна')
  assert.equal(prior.history.length, 1)
  await refresh(senior, member, p, 'Лесная')
  await confirm(p).check()
  const newest = await refresh(senior, member, p, 'Озёрная')
  await press(p, repeat)
  await seen(p, 'Сравни новые данные с предложением и подтверди отправку')
  assert.deepEqual(responses, [409, 200])
  await edit(p, 'last', 'Озёрная')
  await confirm(p).check()
  const [update, next] = await send(p, path + '/actions', repeat)
  assert.equal(update.profileVersion, newest)
  assert.equal(next.number, app.number)
  const after = await senior(path)
  assert.equal(after.status, 'pending')
  assert.equal(after.data.middle, 'Богдановна')
  assert.equal(after.data.last, 'Озёрная')
  assert.equal(after.history.length, 2)
  assert.notEqual((await member('bootstrap')).me.profile.middle, 'Богдановна')
  await p.close()
}
try {
  await collision()
  await reviews()
  assert.deepEqual(responses, [409, 200, 200])
  assert.deepEqual(errors, [])
  console.log(
    process.env.TEST_ENGINE,
    '· черновик в двух окнах, возврат на исправление и четыре обновления профиля · OK',
  )
} finally {
  await browser.close()
}
