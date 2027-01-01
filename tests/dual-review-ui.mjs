// Two independent browser engines share one disposable SQLite application.
// Hold a real approval until the author has corrected a newer version. Drop the
// reply to the valid decision. Both actions still go to the actual HTTP service.
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
const mobileEngine = process.env.TEST_ENGINE
assert(['chromium', 'webkit'].includes(mobileEngine))
assert.equal(site.hostname, '127.0.0.1')
assert.equal(site.protocol, 'http:')
const phone = await { chromium, webkit }[mobileEngine].launch()
const desk = await (mobileEngine === 'webkit' ? chromium : webkit).launch()
const faults = []
const button = (p, name) => p.getByRole('button', { name, exact: true }).filter({ visible: true }).first()
const heading = (p, name) => p.getByRole('heading', { name, exact: true }).first().waitFor()
const actions = '/api/v3/applications/34/actions'
const isAction = (req, name) =>
  req.method() === 'POST' && new URL(req.url()).pathname === actions && req.postDataJSON().action === name
async function hit(page, name) {
  const b = typeof name === 'string' ? button(page, name) : name
  await b.waitFor()
  await b.scrollIntoViewIfNeeded()
  // Deliberate second actions, even when two screens use the same coordinates.
  await page.waitForTimeout(460)
  if (page.viewportSize().width < 500) await b.tap()
  else await b.click()
}
async function actor(person, handset) {
  const p = await (handset ? phone : desk).newPage({
    viewport: handset ? { width: 390, height: 844 } : { width: 1366, height: 820 },
    isMobile: handset,
    hasTouch: handset,
    colorScheme: handset === (mobileEngine === 'webkit') ? 'dark' : 'light',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  p.setDefaultTimeout(18000)
  p.on('pageerror', (e) => faults.push(e.name))
  p.on('response', (r) => {
    if (r.status() >= 500) faults.push(r.status())
  })
  await p.route('**/*', (r) => {
    if (new URL(r.request().url()).origin === site.origin) return r.continue()
    faults.push('external')
    return r.abort()
  })
  await p.goto(new URL('/?as=' + person, site).href)
  await p.locator('[data-screen]').waitFor()
  assert.equal(await p.locator('script[type=module]').getAttribute('src'), process.env.ASSET)
  return p
}
async function prep(p, label) {
  await hit(p, 'Подтвердить профиль')
  await p.getByRole('radio', { name: 'Активист', exact: true }).check()
  await p.locator('#field-reason').fill(label)
}
const delayed = Promise.withResolvers()
const captured = Promise.withResolvers()
const finish = Promise.withResolvers()
try {
  const anna = await actor('anna', true)
  await hit(anna, 'Начать регистрацию')
  await heading(anna, 'Правила')
  await hit(anna, 'Принимаю правила')
  await heading(anna, 'Проверь свой профиль')
  await hit(anna, 'В данных есть ошибка')
  await anna.locator('#field-last').waitFor()
  await hit(anna, 'Видео')
  await hit(anna, 'Фото')
  await anna.locator('#field-note').fill('Нужна сверка отдела.')
  await hit(anna, 'Отправить на проверку')
  await heading(anna, 'Анкета отправлена')
  assert.equal(await anna.locator('.number').textContent(), '№34')
  const [first, second] = await Promise.all([
    actor('senior#review/34', false),
    actor('second#review/34', true),
  ])
  await Promise.all([hit(first, 'Вернуть на исправление'), prep(second, 'Предыдущее решение')])
  await hit(first, 'Отделы Media BMSTU')
  await first.locator('#field-reason').fill('Проверь второй отдел.')
  let attempts = 0
  await second.route('**' + actions, async (route) => {
    try {
      if (!isAction(route.request(), 'approve')) return route.continue()
      attempts++
      captured.resolve(route.request().postDataJSON().version)
      await delayed.promise
      const res = await route.fetch()
      finish.resolve([res.status(), (await res.json()).code])
      await route.fulfill({ response: res })
    } catch (error) {
      finish.reject(error)
    }
  })
  const pending = second.waitForRequest((r) => isAction(r, 'approve'))
  await hit(second, 'Подтвердить уровень')
  await pending
  assert.equal(await captured.promise, 1)
  await hit(first, 'Отправить замечание')
  await heading(anna, 'На исправлении')
  await hit(anna, 'Исправить анкету')
  await hit(anna, 'Отправить повторно')
  await anna.locator('#err-unit').waitFor()
  await hit(anna, 'Видео')
  const correction = anna.waitForResponse((r) => isAction(r.request(), 'resubmit'))
  await hit(anna, 'Отправить повторно')
  assert.equal((await correction).status(), 200)
  delayed.resolve()
  assert.deepEqual(await finish.promise, [409, 'VERSION_CONFLICT'])
  await heading(anna, 'Снова на проверке')
  await heading(first, 'Что изменилось в анкете')
  await heading(second, 'Что изменилось в анкете')
  assert.equal(await second.locator('dialog[open]').count(), 0)
  assert.equal(
    await second.locator('.detail .subcard .diff').first().getByText('Отделы Media BMSTU').count(),
    1,
  )
  console.log(mobileEngine, '· устаревшее решение отклонено, обе вкладки видят новую версию')
  const outcomes = []
  const confirmed = first.waitForResponse(
    (r) => new URL(r.url()).pathname.startsWith('/api/v3/operations/') && r.status() === 200,
  )
  await first.route('**' + actions, async (route) => {
    if (!isAction(route.request(), 'approve')) return route.continue()
    const res = await route.fetch()
    outcomes.push([route.request().postDataJSON().version, res.status()])
    await route.abort()
  })
  await prep(first, 'Проверены оба отдела')
  await hit(first, 'Подтвердить уровень')
  await confirmed
  await heading(anna, 'Главная')
  assert.deepEqual(outcomes, [[3, 200]])
  assert.equal(attempts, 1)
  await hit(anna, 'Мой профиль')
  await anna.getByText('Активист', { exact: true }).first().waitFor()
  await anna.getByText('Доступ закрыт', { exact: true }).first().waitFor()
  const fresh = second.waitForResponse((r) => new URL(r.url()).pathname === '/api/v3/applications/34')
  await second.reload()
  const card = await (await fresh).json()
  assert.equal(card.status, 'approved')
  assert.deepEqual(
    card.history.map((row) => [row.version, row.review.action]),
    [
      [1, 'return'],
      [3, 'approve'],
    ],
  )
  assert.equal(card.review.reason, 'Проверены оба отдела')
  assert.equal(card.review.level, 'Активист')
  assert.equal(card.data.unit.length, 2)
  const other = await actor('member#review/34', false)
  await heading(other, 'Главная')
  assert.doesNotMatch(
    await other.locator('body').innerText(),
    /Смирнова|Проверены оба отдела|Нужна сверка отдела/,
  )
  assert.deepEqual(faults, [])
  console.log(
    mobileEngine,
    '· ответ потерян, одно решение, два отдела и одна анкета, чужие данные недоступны · OK',
  )
} finally {
  delayed.resolve()
  await Promise.all([phone.close(), desk.close()])
}
