/** Preserve the author's edits across reviews and require a new comparison after a sheet update. */
import assert from 'node:assert/strict'
import { realpathSync, utimesSync } from 'node:fs'
import { basename, join } from 'node:path'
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
const pauseTitle = 'Регистрация приостановлена'
const pauseMode = { mode: 'pause', reason: 'Проверяем список участников', from: null, until: null }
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
  if (path === 'entry') await btn(p, 'Исправить анкету').waitFor()
  else await field(p, 'last').waitFor()
  return p
}
async function registration(senior, value) {
  const {
    version,
    data: { modes },
  } = await senior('settings')
  const previous = modes.registration
  await senior('settings', { version, data: { modes: { ...modes, registration: value } } }, 'PUT')
  return previous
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
  // The registration gate must not block profile changes or their corrections.
  const previous = await registration(senior, pauseMode)
  assert.equal((await member('bootstrap')).rights.register, false)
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
  assert.equal(await p.getByText(pauseTitle, { exact: true }).count(), 0)
  await press(p, 'Исправить запрос')
  await field(p, 'last').waitFor()
  assert.equal(await p.getByText(pauseTitle, { exact: true }).count(), 0)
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
  await registration(senior, previous)
}
async function pausedRegistration() {
  const marker = realpathSync(process.env.TEST_CLOCK)
  assert(marker.startsWith(realpathSync(join(process.cwd(), 'tmp')) + '/'))
  assert.equal(basename(marker), process.env.TEST_ENGINE + '.clock')
  const jump = (iso) => utimesSync(marker, Date.parse(iso) / 1000, Date.parse(iso) / 1000)
  const senior = await actor('senior')
  const author = await actor('nick')
  const initial = await author('bootstrap')
  await author('registration/actions', { action: 'start', version: initial.me.version })
  const rules = await author('bootstrap')
  await author('registration/actions', {
    action: 'accept',
    version: rules.me.version,
    versions: Object.fromEntries(rules.rules.map((rule) => [rule.id, rule.version])),
  })
  const boot = await author('bootstrap')
  assert.equal(boot.stage, 'manual')
  const { number } = await author('registration/actions', {
    action: 'submit',
    version: boot.me.version,
    scenario: 'manual',
    data: {
      last: 'Полянская',
      first: 'Полина',
      org: ['ССО'],
      squad: boot.config.squads[0],
      level: 'Активист',
    },
  })
  const p = await open('nick', 'entry')
  await registration(senior, pauseMode)
  await seen(p, pauseTitle)
  await seen(p, pauseMode.reason)
  await seen(p, 'Дата открытия пока неизвестна.')
  await press(p, 'Исправить анкету')
  await field(p, 'middle').waitFor()
  await seen(p, pauseMode.reason)
  assert(await btn(p, repeat).isDisabled())
  const draftVersion = await edit(p, 'middle', 'Ивановна')
  const draft = await author('registration/drafts/application-' + number)
  assert.equal(draft.data.middle, 'Ивановна')
  const submitted = responses.length
  await p.locator('#member-form').evaluate((form) => form.requestSubmit())

  // Change the schedule once. Both boundaries must then work without any writes or navigation.
  const from = '2027-01-18T09:01:00+03:00'
  const until = '2027-01-18T09:02:00+03:00'
  await registration(senior, { ...pauseMode, from, until })
  const ready = p.locator('#member-form button[type=submit]:enabled')
  await ready.waitFor()
  const snapshot = await author('bootstrap')
  assert.equal(snapshot.stage, 'waiting')
  assert.equal(snapshot.application.history.length, 1)
  assert.equal(responses.length, submitted)
  await field(p, 'middle').focus()
  jump(from)
  await seen(p, pauseTitle)
  await p.getByText(/^Планируем открыть .*09:02 мск$/).waitFor()
  assert(await btn(p, repeat).isDisabled())
  assert.equal((await author('bootstrap')).revision, snapshot.revision)
  jump(until)
  await ready.waitFor()
  assert.equal(await p.getByText(pauseTitle, { exact: true }).count(), 0)
  assert.equal((await author('bootstrap')).revision, snapshot.revision)
  assert.equal(await p.locator('#field-middle:focus').count(), 1)
  assert.equal(await field(p, 'middle').inputValue(), 'Ивановна')
  const [body] = await send(p, 'applications/' + number + '/actions', repeat)
  assert.equal(body.draftVersion, draftVersion)
  assert.equal(body.data.middle, 'Ивановна')
  await seen(p, 'Снова на проверке')
  assert.equal((await author('bootstrap')).application.history.length, 2)
  await p.close()
}
try {
  await collision()
  await reviews()
  await pausedRegistration()
  assert.deepEqual(responses, [409, 200, 200, 200])
  assert.deepEqual(errors, [])
  console.log(
    process.env.TEST_ENGINE,
    '· черновик в двух окнах, исправление профиля, пауза и возобновление регистрации · OK',
  )
} finally {
  await browser.close()
}
