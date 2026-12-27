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
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [...document.querySelectorAll('body,.work,.rp,.rp>.panel,.rp .rp-grid,.rp .rp-actions')]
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
async function submit(p, name, path) {
  await p.waitForTimeout(460) // Дождаться окончания общей защиты от повторного нажатия после перехода.
  const [r] = await Promise.all([
    p.waitForResponse((r) => r.url().endsWith(path) && r.request().method() !== 'GET'),
    button(p, name).click(),
  ])
  assert(r.ok(), r.status() + ' ' + path)
  await p.waitForTimeout(460)
  return r.json()
}
try {
  const phone = await open('admin', 'digest', 320)
  await button(phone, 'Получить сводку сейчас').waitFor()
  await fit(phone)
  assert.equal(await button(phone, 'Опубликовать в канал').count(), 0)
  const issue = phone.locator('.rp-msg button').filter({ hasText: 'Техника №1' }).first()
  await issue.click()
  await phone.getByRole('dialog').getByText('Учебная съёмка 1', { exact: false }).waitFor()
  await button(phone, 'Открыть заявку').click()
  await phone.locator('[data-screen="booking/1"]').waitFor()
  await phone.locator('main h1').first().waitFor()
  await phone.goBack()
  await button(phone, 'Получить сводку сейчас').waitFor()
  await phone.getByLabel('Утро, мск').fill('09:30')
  await submit(phone, 'Сохранить настройки', '/reports/personal')
  const second = await open('admin', 'digest', 1366)
  await button(second, 'Получить сводку сейчас').waitFor()
  assert.equal(await second.getByLabel('Утро, мск').inputValue(), '09:30')
  await fit(second)
  await submit(second, 'Получить сводку сейчас', '/reports/personal')
  await button(second, 'Открыть уведомления').click()
  await second.locator('[data-screen="inbox"] .rp-msg').first().waitFor()
  await button(phone, 'Завтра').click()
  await phone.getByText('Отправку пропустим.', { exact: false }).waitFor()
  await button(phone, 'Визиты и события').click()
  await phone.locator('summary').filter({ hasText: 'Выдача техники' }).first().click()
  await phone.getByLabel('Минут до визита').first().fill('20')
  await button(phone, 'Добавить напоминание').click()
  await submit(phone, 'Сохранить настройки', '/reports/personal')
  await button(phone, 'Общая сводка').click()
  await button(phone, 'Отправить себе').waitFor()
  assert.equal(await button(phone, 'Опубликовать в канал').count(), 0)
  await button(phone, 'Рабочий канал').click()
  await button(phone, 'Карточки').click()
  for (const label of ['Техника №1', 'Студия 626 №1', 'Студия 628 №1'])
    await phone.locator('summary').filter({ hasText: label }).first().waitFor()
  await fit(phone)
  const senior = await open('senior', 'digest', 390)
  await button(senior, 'Общая сводка').click()
  await button(senior, 'Опубликовать в канал').click()
  await submit(senior, 'Подтвердить публикацию', '/reports/publish')
  const reports = await open('senior', 'reports', 320)
  await button(reports, 'Экземпляры').waitFor()
  await fit(reports)
  await button(reports, 'Экземпляры').click()
  await reports.locator('.rp-category').first().click()
  await reports.getByRole('dialog').locator('.button').first().waitFor()
  await reports.keyboard.press('Escape')
  for (const option of ['Техника', 'Студии', 'Сотрудники', 'Обращения', 'Проблемы и ремонты']) {
    await button(reports, option).click()
    await button(reports, 'Скачать Excel').waitFor()
    await fit(reports)
  }
  const desktop = await open('senior', 'reports', 1366)
  await button(desktop, 'Экземпляры').waitFor()
  await fit(desktop)
  const download = desktop.waitForEvent('download')
  await button(desktop, 'Скачать Excel').click()
  assert((await download).suggestedFilename().endsWith('.xlsx'))
  const scores = await open('senior', 'scores', 320)
  await button(scores, 'Ставки').waitFor()
  await button(scores, 'Студия 628 №1').first().waitFor()
  const query = scores.getByLabel('Сотрудник, заявка или событие')
  assert.equal(await query.getAttribute('maxlength'), '100')
  await query.fill('🎥'.repeat(50))
  assert.equal(await query.inputValue(), '🎥'.repeat(50))
  await scores.locator('html.typing').waitFor()
  await scores.locator('.footnav').waitFor({ state: 'hidden' })
  await query.fill('')
  await query.blur()
  await scores.locator('.footnav nav [aria-current="page"]').waitFor()
  await fit(scores)
  await button(scores, 'Ставки').click()
  await scores.getByRole('dialog').getByLabel('Открытие 626').fill('0,035')
  await submit(scores, 'Сохранить ставки', '/reports/rates')
  await scores.locator('article summary').first().click()
  await button(scores, 'Корректировать').first().click()
  await scores.getByLabel('Изменение в баллах').fill('-0,005')
  await scores.getByLabel('Причина').fill('Учебная проверка')
  await submit(scores, 'Добавить корректировку', '/reports/correction')
  await scores.getByText('Исходное начисление', { exact: true }).waitFor()
  const config = await open('senior', 'reminders', 390)
  await button(config, 'Отправить тест себе').waitFor()
  await fit(config)
  await submit(config, 'Отправить тест себе', '/reports/template')
  const checks = await open('senior', 'deliveries', 320)
  await button(checks, 'Повторить обмен').waitFor()
  await fit(checks)
  await desktop.locator('.apphead .identity-link').click()
  await desktop.locator('[data-screen="profile"]').waitFor()
  await desktop.locator('.apphead nav button').filter({ hasText: 'Админка' }).click()
  await desktop.locator('[data-screen="admin"]').waitFor()
  await desktop.getByText('Статистика и баллы', { exact: true }).click()
  await button(desktop, 'Экземпляры').waitFor()
  await fit(desktop)
  await desktop.locator('.apphead nav button').filter({ hasText: 'Главная' }).click()
  await desktop.locator('[data-screen="home"]').waitFor()
  // Один видимый номер и три записи. Выбираем только студию 626, без отправки.
  const audience = await open('senior', 'broadcasts', 390)
  await audience.getByLabel('Сообщение', { exact: true }).fill('Синтетический пример')
  await button(audience, 'По группам').click()
  await audience.getByLabel('Добавить условие').selectOption('booking')
  await audience.getByLabel('Номер заявки', { exact: true }).fill('1')
  await button(audience, 'Найти заявку').click()
  for (const label of ['Техника №1', 'Студия 626 №1', 'Студия 628 №1'])
    await button(audience, 'Добавить · ' + label).waitFor()
  await button(audience, 'Добавить · Студия 626 №1').click()
  await button(audience, 'Студия 626 №1').waitFor()
  await fit(audience)
  await submit(audience, 'Посмотреть получателей', '/talk/broadcasts')
  await audience.getByText('Студия 626 №1', { exact: true }).waitFor()
  const member = await open('member', 'scores')
  assert.notEqual(new URL(member.url()).hash, '#scores')
  assert.deepEqual(errors, [])
  console.log('✓', engine.name(), 'сводки, переходы, роли, 2 устройства, баллы, экспорт и диагностика')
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
