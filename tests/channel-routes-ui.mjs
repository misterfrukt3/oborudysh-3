/** Senior-only routing on an isolated demo. No Telegram requests. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './loopback-actor.mjs'

const origin = new URL(process.env.BASE_URL).origin
const name = process.env.TEST_ENGINE
const path = 'reports/work-route'
const endpoint = '/api/v3/' + path
const [senior, second, member, admin] = await Promise.all(
  ['senior', 'second', 'member', 'admin'].map(actor),
)
const browser = await { chromium, webkit }[name].launch()
const errors = []
const button = (parent, name) => parent.getByRole('button', { name, exact: true })
const panel = (page) => page.getByRole('region', { name: 'Рабочий канал', exact: true })
const popup = (page) => page.getByRole('dialog', { name: 'Сменить рабочий канал?' })
const select = (page) => panel(page).getByRole('combobox', { name: 'Новый рабочий канал' })
const press = async (control) => {
  await control.waitFor()
  await control.press('Enter')
}
const current = (state) => state.options.find((x) => x.key === state.current)
const target = (state) => state.options.find((x) => x.key !== state.current)

async function open(alias, width, fixture) {
  const page = await browser.newPage({
    viewport: { width, height: width < 600 ? 640 : 840 },
    isMobile: width < 600,
    hasTouch: width < 600,
    colorScheme: width < 600 ? 'light' : 'dark',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  page.on('pageerror', (e) => errors.push(e.message))
  page.setDefaultTimeout(18000)
  await page.route('**/*', (req) => {
    const url = new URL(req.request().url())
    if (url.origin !== origin) return req.abort()
    if (fixture && url.pathname === endpoint) {
      assert.equal(req.request().method(), 'GET')
      return req.fulfill({ json: fixture })
    }
    return req.continue()
  })
  await page.goto(origin + '/?as=' + alias + '#reminders')
  return page
}

async function fit(page) {
  const outliers = await page.evaluate(() =>
    Array.from(document.querySelectorAll('body,.rp,.panel,.subcard,.modal-body,select,button'))
      .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
      .map((el) => [el.className, el.scrollWidth, el.clientWidth]),
  )
  assert.deepEqual(outliers, [])
}

async function review(page, state) {
  const box = panel(page)
  const modal = popup(page)
  await box.getByText(current(state).name, { exact: true }).waitFor()
  assert.equal(await box.locator('input,textarea').count(), 0)
  assert.equal(await box.evaluate((el) => !!el.closest('form')), false)
  const choices = select(page)
  await choices.waitFor()
  assert.deepEqual(await choices.locator('option').allTextContents(), ['Выбери канал', target(state).name])
  await choices.selectOption({ label: target(state).name })
  await press(button(box, 'Перейти к подтверждению'))
  await modal.getByText(current(state).name, { exact: true }).waitFor()
  await modal.getByText(target(state).name, { exact: true }).waitFor()
  await modal.getByText('Активных заявок к переносу · ' + state.active).waitFor()
  const text = await modal.innerText()
  assert.match(text, /Архив останется в прежнем рабочем канале/)
  assert.match(text, /Отдельный канал истории не изменится/)
  assert.match(text, /В Telegram ничего не изменится/)
  assert(!text.includes(state.token) && !text.includes(state.current) && !text.includes(target(state).key))
  assert(await button(modal, 'Сменить канал').isEnabled())
  await fit(page)
}
async function recheck(page) {
  const modal = popup(page)
  await button(modal, 'Проверить заново').waitFor()
  assert(await button(modal, 'Сменить канал').isDisabled())
  await press(button(modal, 'Проверить заново'))
  await modal.waitFor({ state: 'hidden' })
  await select(page).waitFor()
  assert.equal(await select(page).inputValue(), '')
  assert(await button(panel(page), 'Перейти к подтверждению').isDisabled())
}

async function save(page, state, status) {
  const reply = page.waitForResponse((r) => r.url().endsWith(endpoint) && r.request().method() === 'PUT')
  await press(button(popup(page), 'Сменить канал'))
  const result = await reply
  assert.equal(result.status(), status)
  assert.deepEqual(result.request().postDataJSON(), {
    version: state.version,
    token: state.token,
    target: target(state).key,
    confirm: true,
  })
  if (status === 200) {
    await popup(page).waitFor({ state: 'hidden' })
    await panel(page).getByText(target(state).name, { exact: true }).waitFor()
  }
}

async function changeRoute() {
  const booking = await member('rental/bookings', {
    kind: '626',
    title: 'Учебный свет',
    org: 'Media BMSTU',
    start: '2027-01-19T13:00:00+03:00',
    end: '2027-01-19T15:00:00+03:00',
  })
  const state = await senior(path)
  assert.equal(state.simulated, true)
  assert.equal(state.options.length, 2)
  assert.equal(state.active, 1)
  const before = await senior('reports/reminders')
  const phone = await open('senior', 320)
  const wide = await open('second', 1280)
  const draft = phone.getByRole('textbox', { name: 'Сдача студии 626' })
  const note = 'Незавершённая правка напоминания'
  await draft.fill(note)
  await review(phone, state)
  // Keep the entire confirmation button visible in the 320 × 640 dialog.
  assert(
    await button(popup(phone), 'Сменить канал').evaluate((el) => {
      const box = el.getBoundingClientRect()
      const dialog = el.closest('dialog').getBoundingClientRect()
      return box.top >= dialog.top && box.bottom <= Math.min(innerHeight, dialog.bottom)
    }),
  )
  await press(button(popup(phone), 'Отмена'))
  assert.equal((await senior(path)).version, state.version)
  await review(phone, state)
  await review(wide, await second(path))

  // Edit one booking after the user confirms but before the PUT reaches the server.
  // The number of cards and the channel version do not change, only the preview token.
  let edit
  await phone.route('**' + endpoint, async (req) => {
    if (req.request().method() === 'PUT' && !edit) {
      edit = await member('rental/booking/' + booking.number, {
        action: 'edit',
        version: booking.version,
        note: 'Принести дополнительный свет',
      })
    }
    return req.continue()
  })
  await save(phone, state, 409)
  const revised = await senior(path)
  assert.equal(revised.version, state.version)
  assert.equal(revised.active, state.active)
  assert.notEqual(revised.token, state.token)
  assert.equal(revised.current, state.current)
  await recheck(phone)
  // The other senior has not submitted. An incoming revision must close
  // the old confirmation even if the transfer count is unchanged.
  await recheck(wide)
  await review(phone, revised)
  await review(wide, await second(path))
  await save(phone, revised, 200)
  const switched = await second(path)
  assert.equal(switched.current, target(revised).key)
  assert.equal(switched.version, state.version + 1)
  assert.equal(await draft.inputValue(), note)
  assert.deepEqual(await senior('reports/reminders'), before)
  await recheck(wide)
  await review(wide, switched)
  await save(wide, switched, 200)
  assert.equal((await senior(path)).current, state.current)
  assert.equal((await member('rental/booking/' + booking.number)).version, edit.version)
  await Promise.all([phone.close(), wide.close()])
}

async function checkAccess() {
  const user = (await admin('bootstrap')).me.id
  const person = 'people/' + user
  const staffPage = await open('admin', 360)
  await staffPage.locator('[data-screen="home"]').waitFor()
  assert.equal(await panel(staffPage).count(), 0)
  await staffPage.close()
  const p = await open('senior', 320)
  await review(p, await senior(path))
  await senior(person + '/actions', {
    action: 'rights',
    staff: 'none',
    head: false,
    version: (await senior(person)).version,
    reason: 'Учебная смена команды',
  })
  const state = await senior(path)
  assert.equal(state.checks, 1)
  await popup(p)
    .getByText(/Проверок доступа · 1/)
    .waitFor()
  assert(await button(popup(p), 'Сменить канал').isDisabled())
  await press(button(popup(p), 'Отмена'))
  await panel(p)
    .getByText(/Проверок доступа · 1/)
    .waitFor()
  assert.equal(await select(p).count(), 0)
  await fit(p)
  await press(button(panel(p), 'Открыть участников'))
  await p.getByRole('heading', { name: 'Участники' }).first().waitFor()
  await p.close()
  const former = await senior(person)
  await senior(person + '/actions', {
    version: former.version,
    action: 'channel_check',
    check: former.impact.check,
  })
  assert.equal((await senior(path)).checks, 0)
}

// Demo always exposes two channels and never contacts Telegram. Only render
// the other installation states from read-only fixtures, without any writes.
async function displayOnly() {
  const s = await senior(path)
  const empty = await open('senior', 320, { ...s, current: null, options: [] })
  await empty.getByText('Сводки рабочего канала', { exact: true }).waitFor()
  await empty.locator('.rp .loading').waitFor({ state: 'hidden' })
  assert.equal(await panel(empty).count(), 0)
  assert.equal(await empty.getByRole('alert').count(), 0)
  await empty.close()
  const single = await open('senior', 1280, { ...s, options: [current(s)] })
  await panel(single).getByText(current(s).name, { exact: true }).waitFor()
  assert.equal(await panel(single).locator('button,select,input').count(), 0)
  assert.equal(await single.getByRole('alert').count(), 0)
  await single.close()
  const longNames = { ...s, options: s.options.map((o, i) => ({ ...o, name: String(i) + 'Ю'.repeat(79) })) }
  const narrow = await open('senior', 320, longNames)
  await review(narrow, longNames)
  await narrow.close()
  const blocked = await open('senior', 320, { ...s, pending: 3, reviews: 2 })
  await panel(blocked)
    .getByText(/В очереди на отправку · 3/)
    .waitFor()
  await panel(blocked)
    .getByText(/Отправок без подтверждения · 2/)
    .waitFor()
  assert.equal(await select(blocked).count(), 0)
  await fit(blocked)
  await press(button(panel(blocked), 'Открыть диагностику'))
  await blocked.getByRole('heading', { name: 'Диагностика' }).first().waitFor()
  await blocked.close()
}

try {
  await changeRoute()
  await checkAccess()
  await displayOnly()
  assert.deepEqual(errors, [])
  console.log(
    name,
    '· смена канала, два старших, обновление брони, проверка доступа, 0/1/2 канала и очередь · OK',
  )
} finally {
  await browser.close()
}
