/** A fresh local database per TEST_ENGINE. No external services or bot. */
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
// A fresh document re-authenticates and reads the newest state even if the
// previous screen has the same hash (e.g. after a decision in the second tab).
let navigation = 0
const url = (actor, route = '') =>
  new URL('/?as=' + actor + '&view=' + ++navigation + '#' + route, site).href
const button = (p, name) => p.getByRole('button', { name, exact: true })
const act = (p, name) => button(p, name).press('Enter')
const field = (p, name) => p.locator('#field-' + name)
const screen = (p, name) => p.locator('[data-screen="' + name + '"]').waitFor()
const saved = (p) => p.locator('#member-form').getByText('Черновик сохранён', { exact: true }).waitFor()
const facts = (p) => p.locator('.facts:visible').first()
const labels = ['Факультет', 'Отряд']
const names = ['faculty', 'squad']
const parents = ['ССФ', 'ССО']

async function page(width, theme) {
  const p = await browser.newPage({
    viewport: { width, height: width === 320 ? 680 : 850 },
    isMobile: width === 320,
    hasTouch: width === 320,
    colorScheme: theme,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(30000)
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  p.on('pageerror', (e) => errors.push(String(e)))
  p.on('request', (req) => {
    if (req.method() !== 'PUT' || !req.url().includes('/registration/drafts/')) return
    const { data } = req.postDataJSON()
    for (const [i, key] of names.entries())
      if (!data.org.includes(parents[i]) && key in data) errors.push('Скрытое поле в черновике ' + key)
  })
  return p
}

async function fits(p) {
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,main,.member-form,.field,.facts,.diff,.detail,dialog[open],.config,.dialog-actions',
      ),
    ]
      .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [])
}

async function settings() {
  const p = await page(320, 'dark')
  try {
    await p.goto(url('senior', 'settings'))
    await act(p, 'Регистрация')
    const lines = (label) => p.locator('label.field').filter({ hasText: label }).locator('textarea')
    const departments = (await lines('Отделы Media BMSTU').inputValue()).split('\n')
    assert.deepEqual(departments, ['Фотоотдел', 'Видеоотдел', 'Прод', 'Дизайн', 'SMM', 'VFX'])
    assert(!departments.some((line) => line.trim() === 'Media Tech'))
    const choices = []
    for (const [label, extra] of [
      ['Факультеты ССФ', 'Учебный факультет кинематографии'],
      ['Отряды ССО', 'Учебный отряд'],
    ]) {
      const field = lines(label)
      const list = (await field.inputValue()).split('\n')
      assert(list.length >= 2)
      list.push(extra)
      await field.fill(list.join('\n'))
      choices.push(list)
    }
    await fits(p)
    await act(p, 'Сохранить настройки')
    await p.getByText('Настройки сохранены', { exact: true }).first().waitFor()
    const column = (label) => p.getByRole('combobox', { name: label, exact: true })
    for (const enabled of [false, true]) {
      await p.goto(url('senior', 'settings/sync'))
      for (const label of labels) {
        const select = column(label)
        assert.equal(await select.inputValue(), enabled ? '' : label)
        if (enabled) assert.equal(await select.locator('option:checked').innerText(), 'Не использовать')
        await select.selectOption(enabled ? label : '')
      }
      const result = p.waitForResponse(
        (r) => r.request().method() === 'PUT' && r.url().endsWith('/api/v3/settings'),
      )
      await act(p, 'Сохранить настройки')
      const response = await result
      assert.equal(response.status(), 200)
      const { columns } = response.request().postDataJSON().data.sync
      for (const [i, name] of names.entries()) {
        assert.equal(name in columns, enabled)
        if (enabled) assert.equal(columns[name], labels[i])
      }
      await p.getByText('Настройки сохранены', { exact: true }).first().waitFor()
    }
    // Read-only response fixture: an older table has nine headers while the
    // stored settings still refer to the two recently removed columns.
    await p.route('**/api/v3/settings', async (route) => {
      const response = await route.fetch({ maxRedirects: 0 })
      const data = await response.json()
      data.columns = data.columns.filter((x) => !labels.includes(x))
      await route.fulfill({ response, json: data })
    })
    await p.goto(url('senior', 'settings/sync'))
    for (const label of labels) {
      const select = column(label)
      assert.equal(await select.inputValue(), label)
      assert.equal(await select.locator('option:checked').innerText(), label + ' · столбец отсутствует')
    }
    await fits(p)
    return choices
  } finally {
    await p.context().close()
  }
}

async function start(p, actor) {
  await p.goto(url(actor))
  await act(p, 'Начать регистрацию')
  await act(p, 'Принимаю правила')
  if (actor === 'missing') {
    await p.getByRole('radio', { name: 'Имя появилось' }).check()
    await act(p, 'Проверить ещё раз')
  }
  if (actor === 'anna' || actor === 'auto') {
    await screen(p, 'match')
    if (actor === 'auto') await facts(p).getByText('Факультет', { exact: true }).waitFor()
    await act(p, 'Нашли не меня')
    await screen(p, 'other')
  } else await screen(p, 'manual')
  assert.equal(await field(p, 'last').inputValue(), '')
}

async function setPair(p, values) {
  for (const [i, key] of names.entries()) await field(p, key).selectOption(values[i])
}
async function checkPair(p, values) {
  for (const [i, key] of names.entries()) assert.equal(await field(p, key).inputValue(), values[i])
}
async function checkDepartments(p) {
  const choices = field(p, 'unit')
  assert.equal(await button(choices, 'Прод').getAttribute('aria-pressed'), 'true')
  assert.equal(await button(choices, 'Media Tech').count(), 0)
}
async function checkFacts(p, values) {
  const card = facts(p)
  await card.waitFor()
  for (const [i, label] of labels.entries()) {
    const row = card.locator('dl > div').filter({ has: p.getByText(label, { exact: true }) })
    if (values[i]) assert.equal(await row.locator('dd').innerText(), values[i])
    else assert.equal(await row.count(), 0)
  }
  assert((await card.innerText()).includes('Прод'))
}
async function checkDiff(container, before, after) {
  for (const [i, label] of labels.entries()) {
    const row = container
      .locator('.diff > div')
      .filter({ has: container.page().getByText(label, { exact: true }) })
      .first()
    const sides = await row.locator('span').allTextContents()
    assert.equal(sides.length, 2, label)
    assert(sides[0].endsWith(before[i]) && sides[1].endsWith(after[i] || '—'), JSON.stringify(sides))
  }
}

async function submit(p, name, path) {
  const request = p.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith(path))
  await act(p, name)
  return (await request).postDataJSON().data
}
async function openReview(p, s) {
  const number = (await p.locator('.number').innerText()).replace('№', '')
  assert.match(number, /^\d+$/)
  await s.bringToFront()
  await s.goto(url('senior', 'review/' + number))
  await s.locator('.detail [data-detail-title]').waitFor()
  return number
}
async function approve(s, change) {
  await s.bringToFront()
  await act(s, change ? 'Подтвердить изменения' : 'Подтвердить профиль')
  const modal = s.getByRole('dialog')
  await modal.waitFor()
  if (!change) {
    assert.equal(await modal.locator('input:checked').count(), 0)
    await modal.getByRole('radio', { name: 'ССФ', exact: true }).check()
  }
  await field(modal, 'reason').fill('Данные проверены на стенде')
  await act(modal, change ? 'Применить изменения' : 'Подтвердить уровень')
  await modal.waitFor({ state: 'hidden' })
  await button(s, 'К очереди').waitFor()
}
// The local simulator should recover a draft after a reload without a network
// write. A simulated WebView must keep the same unsaved values out of storage.
async function offline(p, inMemory) {
  const block = '**/api/v3/registration/drafts/*'
  const noWrite = (r) => (r.request().method() === 'PUT' ? r.abort('failed') : r.continue())
  const draftResponse = (method) =>
    p.waitForResponse(
      (res) =>
        res.request().method() === method &&
        new URL(res.url()).pathname.startsWith('/api/v3/registration/drafts/'),
    )
  await p.route(block, noWrite)
  const marker = inMemory ? 'Только текущая вкладка' : 'Мой локальный черновик'
  await field(p, 'note').fill(marker)
  await p
    .getByText(inMemory ? /Не закрывай вкладку/ : /Сохранили ввод на устройстве/)
    .first()
    .waitFor()
  const stored = await p.evaluate(
    (text) => JSON.stringify([localStorage, sessionStorage]).includes(text),
    marker,
  )
  assert.equal(stored, !inMemory)
  if (!inMemory) {
    // Chromium can send a pagehide keepalive after the document has lost its
    // Playwright route. Fail that last write in this document too, then check
    // the real server read so we know the restored text came from this tab.
    await p.evaluate(() => {
      const fetch = window.fetch.bind(window)
      window.fetch = (input, init) => {
        if (
          init?.keepalive &&
          init.method === 'PUT' &&
          new URL(input, location.href).pathname.startsWith('/api/v3/registration/drafts/')
        )
          return Promise.reject(new TypeError('offline'))
        return fetch(input, init)
      }
    })
    const [before] = await Promise.all([draftResponse('GET'), p.reload()])
    assert.equal(before.status(), 200)
    assert.notEqual((await before.json()).data?.note, marker)
    assert.equal(await field(p, 'note').inputValue(), marker)
    await p
      .getByText(/Сохранили ввод на устройстве/)
      .first()
      .waitFor()
  }
  await p.unroute(block)
  await act(p.locator('#member-form'), 'Повторить')
  await saved(p)
  assert.equal(await field(p, 'note').inputValue(), marker)
  if (!inMemory) {
    // The opposite case: ordinary saves fail, but the network comes back as
    // the user leaves. Exercise the real pagehide handler and read it back.
    const last = marker + ' при выходе'
    await p.route(block, noWrite)
    await field(p, 'note').fill(last)
    await p
      .getByText(/Сохранили ввод на устройстве/)
      .first()
      .waitFor()
    await p.unroute(block, noWrite)
    const [write] = await Promise.all([
      draftResponse('PUT'),
      p.evaluate(() => window.dispatchEvent(new Event('pagehide'))),
    ])
    assert.equal(write.status(), 200)
    await saved(p)
    const [after] = await Promise.all([draftResponse('GET'), p.reload()])
    assert.equal(after.status(), 200)
    assert.equal((await after.json()).data?.note, last)
    assert.equal(await field(p, 'note').inputValue(), last)
    assert.equal(await p.getByText(/Сохранили ввод на устройстве/).count(), 0)
  }
  return marker
}

async function accountSwitch(choices) {
  const p = await page(320, 'dark')
  try {
    // All credentials are issued by the disposable loopback fixture itself.
    const launch = await p.request.post(new URL('/local/launch', site).href, {
      maxRedirects: 0,
      headers: { Origin: site.origin },
      data: { actor: 'member', expired: false, found: false },
    })
    assert.equal(launch.status(), 200)
    const { initData } = await launch.json()
    await p.addInitScript((initData) => {
      if (new URLSearchParams(location.search).get('as') === 'member')
        window.Telegram = { WebApp: { initData } }
    }, initData)
    await p.goto(url('member', 'profile'))
    await act(p, 'Изменить данные')
    for (const parent of parents)
      if ((await button(p, parent).getAttribute('aria-pressed')) === 'false') await act(p, parent)
    const values = choices.map((x) => x.at(-1))
    await setPair(p, values)
    await saved(p)
    const marker = await offline(p, true)
    await act(p, 'ССО')
    await saved(p)
    // Before p5, a verified profile could have parent organisations only.
    // The historical profile must stay readable, with no first-option defaults.
    const boot = '**/api/v3/bootstrap'
    await p.route(boot, async (route) => {
      const response = await route.fetch({ maxRedirects: 0 })
      const data = await response.json()
      const profile = data.me.profile
      profile.org = [...new Set([...profile.org, ...parents])]
      for (const key of names) delete profile[key]
      await route.fulfill({ response, json: data })
    })
    await p.goto(url('manual', 'profile'))
    await screen(p, 'profile')
    assert.equal(await facts(p).getByText('Не указан', { exact: true }).count(), 2)
    await act(p, 'Изменить данные')
    assert.notEqual(await field(p, 'note').inputValue(), marker)
    await checkPair(p, ['', ''])
    await act(p, 'Отправить изменения')
    for (const key of names) await p.locator('#err-' + key).waitFor()
    await p.unroute(boot)
    const data = await p.evaluate(() => JSON.stringify([sessionStorage, localStorage]))
    assert(![marker, ...values].some((value) => data.includes(value)))
    await p.goto(url('member', 'profile'))
    await act(p, 'Изменить данные')
    assert.equal(await field(p, 'note').inputValue(), marker)
    assert.equal(await field(p, 'faculty').inputValue(), values[0])
    await act(p, 'ССО')
    assert.equal(await field(p, 'squad').inputValue(), '')
    await saved(p)
    console.log(engine.name(), 'смена аккаунта и восстановление после потери связи — OK')
  } finally {
    await p.context().close()
  }
}

async function form(p, actor, choices, first) {
  await start(p, actor)
  await field(p, 'last').fill(
    { nick: 'Лесная', anna: 'Озёрная', auto: 'Горная', missing: 'Полевая' }[actor],
  )
  await field(p, 'first').fill('Вера')
  await field(p, 'note').fill('Уточняю данные для проверки')
  await act(p, 'Media BMSTU')
  await act(p, 'Прод')
  await checkDepartments(p)
  assert.equal(await button(p, 'Дизайн').count(), 1)
  await p.getByRole('radio', { name: 'Активист', exact: true }).check()
  for (const [i, parent] of parents.entries()) {
    assert.equal(await field(p, names[i]).count(), 0)
    await act(p, parent)
    const input = field(p, names[i])
    assert.equal(await input.inputValue(), '')
    assert.deepEqual(
      await input.locator('option:enabled').evaluateAll((options) => options.map((x) => x.value)),
      choices[i],
    )
  }
  await act(p, 'Отправить на проверку')
  await p.waitForFunction(() => document.activeElement?.id === 'field-faculty')
  for (const name of names) await p.locator('#err-' + name).waitFor()
  await fits(p)
  await setPair(p, first)
  await saved(p)
  if (actor === 'nick') await offline(p, false)
  for (const [i, parent] of parents.entries()) {
    await act(p, parent)
    await saved(p)
    assert.equal(await field(p, names[i]).count(), 0)
    assert.equal(await field(p, names[1 - i]).inputValue(), first[1 - i])
    await act(p, parent)
    await checkPair(p, first)
  }
  await saved(p)
  await p.reload()
  await checkPair(p, first)
  assert.equal(await button(p, 'Прод').getAttribute('aria-pressed'), 'true')
  await fits(p)
  const data = await submit(p, 'Отправить на проверку', '/registration/actions')
  assert.deepEqual(new Set(data.org), new Set(['Media BMSTU', ...parents]))
  assert.deepEqual(data.unit, ['Прод'])
  assert.deepEqual([data.faculty, data.squad], first)
  await screen(p, 'waiting')
  await checkFacts(p, first)
}

async function correction(p, s, first, second) {
  const number = await openReview(p, s)
  await checkFacts(s, first)
  await act(s, 'Вернуть на исправление')
  const modal = s.getByRole('dialog')
  for (const label of labels) await act(modal, label)
  const reason = 'Проверь факультет и отряд'
  await field(modal, 'reason').fill(reason)
  await fits(s)
  await act(modal, 'Отправить замечание')
  await modal.waitFor({ state: 'hidden' })
  await button(s, 'К очереди').waitFor()
  await p.bringToFront()
  await p.reload()
  await p.getByRole('heading', { name: 'На исправлении' }).waitFor()
  await act(p, 'Исправить анкету')
  await p.waitForFunction(() => document.activeElement?.id === 'field-faculty')
  for (const name of names) {
    await p
      .locator('#hint-' + name + ' .remark')
      .filter({ hasText: reason })
      .waitFor()
  }
  await act(p, 'Отправить повторно')
  for (const name of names) await p.locator('#err-' + name).waitFor()
  await setPair(p, second)
  await fits(p)
  const data = await submit(p, 'Отправить повторно', '/applications/' + number + '/actions')
  assert.deepEqual([data.faculty, data.squad], second)
  await screen(p, 'waiting')
  assert.equal(await openReview(p, s), number)
  await checkFacts(s, second)
  const history = s.locator('.subcard').filter({ hasText: 'Что изменилось в анкете' }).first()
  await history.waitFor()
  await checkDiff(history, first, second)
  await fits(s)
  await approve(s, false)
}

async function profile(p, s, actor, first, second) {
  const open = async (values) => {
    await p.bringToFront()
    const response = p.waitForResponse((r) => r.url().endsWith('/api/v3/bootstrap'))
    await p.goto(url(actor, 'profile'))
    const boot = await (await response).json()
    assert.equal(boot.me.staff, 'none')
    assert(
      !boot.me.head &&
        !boot.me.mediaTech &&
        !boot.rights.admin &&
        !boot.rights.senior &&
        !boot.rights.special,
    )
    await screen(p, 'profile')
    await checkFacts(p, values)
    await p.locator('.access').getByText('Доступ закрыт').waitFor()
    await fits(p)
  }
  await open(second)
  await act(p, 'Изменить данные')
  await checkPair(p, second)
  await checkDepartments(p)
  assert.equal(await p.locator('#member-form [name=level]').count(), 0)
  const next = [null, first[1]]
  await act(p, 'ССФ')
  await field(p, 'squad').selectOption(next[1])
  await checkDiff(p.locator('#member-form'), second, next)
  await saved(p)
  await p.reload()
  assert.equal(await field(p, 'squad').inputValue(), next[1])
  assert.equal(await field(p, 'faculty').count(), 0)
  await act(p, 'ССФ')
  assert.equal(await field(p, 'faculty').inputValue(), '')
  await act(p, 'Отправить изменения')
  await p.locator('#err-faculty').waitFor()
  await act(p, 'ССФ')
  const data = await submit(p, 'Отправить изменения', '/me/changes')
  assert(!('faculty' in data) && !data.org.includes('ССФ') && !('level' in data))
  assert.equal(data.squad, next[1])
  await screen(p, 'status')
  await openReview(p, s)
  await checkFacts(s, next)
  await checkDiff(s.locator('.detail'), second, next)
  await open(second)
  await approve(s, true)
  await open(next)
}

async function run(actor, width, theme, choices) {
  const p = await page(width, theme),
    s = await page(width === 320 ? 1366 : 320, theme === 'light' ? 'dark' : 'light')
  const first = choices.map((values) => values.at(-1)),
    second = choices.map((values) => values[1])
  try {
    await form(p, actor, choices, first)
    assert.equal(await p.locator('html').getAttribute('data-theme'), theme)
    await correction(p, s, first, second)
    await profile(p, s, actor, first, second)
    assert.deepEqual(errors, [])
    console.log(engine.name(), actor, width, theme, 'анкета, уточнения, сравнение и профиль — OK')
  } catch (error) {
    console.error(engine.name(), actor, width, theme)
    for (const tab of [p, s]) console.error((await tab.locator('body').innerText()).slice(-650))
    throw error
  } finally {
    await p.context().close()
    await s.context().close()
  }
}

try {
  const choices = await settings()
  await accountSwitch(choices)
  for (const [actor, width, theme] of [
    ['nick', 320, 'light'],
    ['anna', 320, 'dark'],
    ['auto', 1366, 'light'],
    ['missing', 1366, 'dark'],
  ]) {
    await run(actor, width, theme, choices)
  }
} finally {
  await browser.close()
}
