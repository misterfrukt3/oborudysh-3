import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
const site = new URL(process.env.BASE_URL)
assert(site.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(site.hostname))
const engine = process.env.TEST_ENGINE === 'webkit' ? webkit : chromium
const browser = await engine.launch()
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
async function open(who, route, width = 390) {
  const p = await browser.newPage({
    viewport: { width, height: width < 360 ? 660 : 820 },
    isMobile: width < 600,
    hasTouch: width < 600,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  p.setDefaultTimeout(25000)
  p.on('pageerror', (e) => errors.push(String(e)))
  await p.route('**/*', (r) =>
    new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
  )
  await p.goto(new URL('/?as=' + who + '#' + route, site).href)
  await p.locator('[data-screen]').first().waitFor()
  return p
}
async function fit(p) {
  const overflow = await p.evaluate(() =>
    [...document.querySelectorAll('body,.work,.tk,.tk-detail-wrap,.tk-compose,.tk-thread')]
      .filter((x) => x.scrollWidth - x.clientWidth > 2)
      .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
  )
  assert.deepEqual(overflow, [], p.url())
  const nav = await p.evaluate(() => {
    const header = document.querySelector('.apphead')
    if (!header) return null
    const buttons = [...header.querySelectorAll('button')]
      .map((b) => b.getBoundingClientRect())
      .filter((r) => r.width && r.height)
    return {
      overflow: header.scrollWidth - header.clientWidth,
      hidden: buttons.filter((r) => r.left < 0 || r.right > innerWidth + 1 || r.top < 0).length,
      overlap: buttons.filter((r, i) =>
        buttons
          .slice(i + 1)
          .some(
            (b) =>
              Math.min(r.right, b.right) - Math.max(r.left, b.left) > 1 &&
              Math.min(r.bottom, b.bottom) - Math.max(r.top, b.top) > 1,
          ),
      ).length,
      current: [...document.querySelectorAll('nav button[aria-current="page"]')]
        .filter((n) => n.getBoundingClientRect().width)
        .map((n) => n.innerText.trim()),
    }
  })
  if (nav) {
    assert(nav.overflow <= 1 && nav.hidden === 0 && nav.overlap === 0, JSON.stringify(nav))
    if (
      /^#(reports|digest|scores|reminders|deliveries|broadcasts|talk\/inbox)$/.test(new URL(p.url()).hash)
    )
      assert.deepEqual(nav.current, ['Админка'])
  }
}
async function submit(p, name) {
  await p.waitForTimeout(460)
  const [r] = await Promise.all([
    p.waitForResponse(
      (r) =>
        r.url().includes('/api/v3/talk/') && r.request().method() === 'POST' && !r.url().endsWith('/read'),
    ),
    button(p, name).click(),
  ])
  assert(r.ok(), r.status() + ' ' + name)
  await p.waitForTimeout(460)
  return r.json()
}
try {
  const guest = await open('anna', 'ask', 320)
  await guest.getByRole('combobox', { name: 'Тема' }).selectOption('complaint')
  await guest.getByRole('combobox', { name: 'На кого жалоба' }).selectOption({ index: 1 })
  await guest.getByLabel('Отправить анонимно').check()
  await guest.getByText('Без имени и профиля', { exact: true }).waitFor()
  const question = guest.getByLabel('Что случилось?')
  const full = '🎥'.repeat(800)
  assert.equal(await question.getAttribute('maxlength'), '1600')
  await question.fill(full)
  await guest.getByText('1600 / 1600', { exact: true }).waitFor()
  const allowed = await question.evaluate((el) => {
    el.focus()
    el.setSelectionRange(0, 2)
    const paste = (value) => {
      const e = new Event('paste', { cancelable: true, bubbles: true })
      Object.defineProperty(e, 'clipboardData', { value: { getData: () => value } })
      return el.dispatchEvent(e)
    }
    return [paste('🎬'), paste('я🎬')]
  })
  assert.deepEqual(allowed, [true, false])
  assert.equal(await question.inputValue(), full)
  await question.fill('Нужна проверка по учебной заявке')
  await guest.locator('.toast').waitFor({ state: 'hidden' })
  await fit(guest)
  const response = await submit(guest, 'Отправить обращение')
  const route = 'talk/' + response.number
  await guest
    .locator('[data-screen="' + route + '"]')
    .first()
    .waitFor()
  await guest
    .locator('.tk-detail-wrap')
    .getByText('Нужна проверка по учебной заявке', { exact: true })
    .first()
    .waitFor()
  await fit(guest)
  const admin = await open('admin', 'talk', 390)
  await admin.locator('.tk-directory').waitFor()
  assert(!(await admin.locator('main').innerText()).includes('Нужна проверка по учебной заявке'))
  const senior = await open('senior', route, 1366)
  await button(senior, 'Внутренний комментарий').waitFor()
  await fit(senior)
  assert(!(await senior.locator('.tk-detail-wrap').innerText()).includes('Анна'))
  await button(senior, 'Внутренний комментарий').click()
  await senior.locator('.tk-compose textarea').fill('Внутренняя проверка сотрудниками')
  await submit(senior, 'Сохранить комментарий')
  await senior.getByText('Внутренняя проверка сотрудниками', { exact: true }).first().waitFor()
  await button(senior, 'Ответить пользователю').click()
  const answer = senior.locator('.tk-compose textarea')
  const quick = senior.locator('.tk-compose select')
  const template = await quick.locator('option').nth(1).getAttribute('value')
  assert(template)
  const draft = '🎥' + 'я'.repeat(1600 - template.length - 3)
  await answer.fill(draft + 'я')
  await quick.selectOption({ index: 1 })
  await senior
    .locator('.tk-compose')
    .getByText(/Для этого шаблона не хватает места/)
    .waitFor()
  assert.equal(await answer.inputValue(), draft + 'я')
  await answer.fill(draft)
  await quick.selectOption({ index: 1 })
  assert.equal(await answer.inputValue(), draft + '\n' + template)
  await answer.fill('Разобрались в ситуации')
  await submit(senior, 'Отправить ответ')
  await senior.getByText('Разобрались в ситуации', { exact: true }).first().waitFor()
  const refreshed = await open('anna', route, 320)
  await refreshed
    .locator('.tk-detail-wrap')
    .getByText('Разобрались в ситуации', { exact: true })
    .first()
    .waitFor()
  assert(!(await refreshed.locator('main').innerText()).includes('Внутренняя проверка сотрудниками'))
  await fit(refreshed)
  const broadcast = await open('senior', 'broadcasts', 390)
  await button(broadcast, 'Посмотреть получателей').waitFor()
  assert(await button(broadcast, 'Посмотреть получателей').isDisabled())
  await fit(broadcast)
  assert.deepEqual(errors, [])
  console.log(
    '✓',
    engine.name(),
    'доступ до регистрации, анонимная жалоба, разделение прав и заметок, рассылка без отправки',
  )
} catch (error) {
  for (const ctx of browser.contexts()) {
    const p = ctx.pages()[0]
    if (p)
      console.log(
        new URL(p.url()).hash,
        (
          await p
            .locator('main')
            .innerText()
            .catch(() => '')
        ).slice(-160),
      )
  }
  console.error(errors)
  throw error
} finally {
  await browser.close()
}
