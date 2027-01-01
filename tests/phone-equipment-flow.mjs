/** Shared path through the controls of a single signed, simulated Telegram window. */
import assert from 'node:assert/strict'
import { engine, title, screen, seen, tap, choose, openPicker, noStaffTools } from './phone-bridge.mjs'

async function visit(p, kind) {
  await openPicker(p)
  await tap(p, 'Учебные часы и сброс')
  await screen(p, 'training')
  await tap(p, p.getByRole('button', { name: new RegExp('Техника №1 · ' + kind) }))
  await tap(p, 'Перевести часы')
  await tap(p, 'Открыть бронь по этому визиту')
  await title(p, 'Техника №1')
}
export async function showHolder(p) {
  await openPicker(p)
  await tap(p, 'Вернуться · София')
  await p.locator('[data-phone-role="member"]').waitFor()
  await title(p, 'Техника №1')
  await noStaffTools(p)
}
// Telegram for Mac can present a live, tappable window with a suspended CSS clock.
// Reproduce both the translucent panel and the arrow frozen in the closed position.
async function stalledDisclosure(p) {
  await p.emulateMedia({ reducedMotion: 'no-preference' })
  const box = p.locator('.gear-product-info details.gear-fit')
  await box.waitFor()
  await p.waitForFunction(() => !matchMedia('(prefers-reduced-motion: reduce)').matches)
  await p.evaluate(() => document.fonts.ready)
  const first = await box.evaluate(async (el) => {
    Object.defineProperty(document, 'hidden', { value: true, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
    const body = el.querySelector('.stack')
    const arrow = el.querySelector('summary svg')
    const stop = (event) => event.stopImmediatePropagation()
    const blocked = ['animationstart', 'transitionrun']
    for (const name of blocked) window.addEventListener(name, stop, true)
    el.open = true
    const paused = []
    for (const node of [body, arrow]) {
      for (const a of node.getAnimations()) {
        a.pause()
        a.currentTime = 0
        paused.push(a.animationName || a.transitionProperty)
      }
    }
    const opacity = () => Number(getComputedStyle(body).opacity)
    const initial = opacity()
    // A busy renderer can skip the entire 220 ms reveal between two reads.
    // Advance the clock under test by at most one frame per sample until we
    // actually see motion. Completion and the deadline use real elapsed time.
    const now = performance.now.bind(performance)
    const start = now()
    let frame = start
    Object.defineProperty(performance, 'now', { value: () => frame, configurable: true })
    let mid = false
    let done = false
    try {
      while (now() - start < 2200) {
        await new Promise((resolve) => setTimeout(resolve, 16))
        frame = Math.min(now(), frame + 16)
        const current = opacity()
        if (!mid && current > initial && current < 1) {
          mid = true
          delete performance.now
        }
        if (current === 1 && new DOMMatrixReadOnly(getComputedStyle(arrow).transform).a < -0.99) {
          done = true
          break
        }
      }
    } finally {
      delete performance.now
      for (const name of blocked) window.removeEventListener(name, stop, true)
    }
    return { paused, initial, mid, done, active: window.Telegram.WebApp.isActive }
  })
  assert(first.active && first.paused.includes('rent-reveal') && first.paused.includes('ob-arrow'))
  assert(first.initial < 0.6 && first.mid && first.done, JSON.stringify(first))
  await box.evaluate((el) => {
    el.open = false
    delete document.hidden
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await p.emulateMedia({ reducedMotion: 'reduce' })
  console.log(engine, '· при остановке CSS текст стал непрозрачным, стрелка раскрытия повернулась · OK')
}
export async function issue(owner, quantity = 1) {
  const { p } = owner
  await choose(owner, 'member', 'home')
  await tap(p, p.locator('.launch-gear'))
  await title(p, 'Техника')
  await p.getByRole('searchbox').first().fill('A7M4')
  await tap(p, 'Открыть · Sony α7 IV')
  await title(p, 'Карточка модели')
  if (quantity === 1) await stalledDisclosure(p)
  await tap(p, 'Добавить в корзину · Sony α7 IV')
  if (quantity === 2) await tap(p, 'Увеличить · Sony α7 IV')
  await tap(p, 'Корзина · ' + quantity)
  await title(p, 'Корзина')
  await tap(p, p.locator('[data-day="2027-01-19"]'))
  await tap(p, p.locator('[data-day="2027-01-20"]'))
  await seen(p, 'На этот срок всё доступно')
  await tap(p, 'Перейти к оформлению')
  await title(p, 'Детали и отправка')
  await p.locator('#field-title').fill('Учебный репортаж')
  await p.locator('#field-org').selectOption({ label: 'Media BMSTU' })
  await tap(p, 'Трансляция')
  await tap(p, 'Отправить заявку')
  await title(p, 'Техника №1')
  await noStaffTools(p)
  assert.equal(owner.writes(), 1)
  await openPicker(p)
  await tap(p, 'Открыть бронь у старшего')
  await title(p, 'Техника №1')
  await tap(p, 'Согласовать и взять')
  await tap(p, p.locator('dialog[open] .primary'))
  await seen(p, 'Согласована')
  console.log(engine, '· корзина → заявка → согласование старшим · OK')
  await visit(p, 'Выдача')
  await tap(p, 'Собрать комплект и выдать')
  await tap(p, 'Сверить и выдать')
  const pieces = p.locator('.wk-pieces .wk-line')
  const line = pieces.first()
  await tap(p, line.getByRole('button', { name: '№1', exact: true }))
  if (quantity === 2) await tap(p, pieces.last().getByRole('button', { name: '№2', exact: true }))
  const note = p.getByLabel('Заметка о выдаче')
  assert(await note.isHidden())
  await tap(p, p.locator('.wk-note summary', { hasText: 'Комментарий к выдаче' }))
  await note.waitFor()
  await note.fill('Сверили номера')
  await assertToastClear(p, 'Выдать')
  assert.equal(await note.inputValue(), 'Сверили номера')
  await note.fill('')
  await tap(p, 'Выдать')
  await title(p, 'Сейчас на руках')
}
export async function checkReturn(p) {
  await visit(p, 'Возврат')
  await tap(p, 'Выдача и приём')
  await title(p, 'Проверка возврата')
}

// Use on the three synthetic handover screens. No clipboard access or timer override.
// With a message argument check the real success toast. Otherwise exercise a longer
// multiline notice through the existing input limit, including on slow test runs.
export async function assertToastClear(p, name, message) {
  const action = p.getByRole('button', { name, exact: true })
  await action.scrollIntoViewIfNeeded()
  if (!message) {
    const note = p.locator('main.work textarea[maxlength]:visible').first()
    const before = await note.inputValue()
    assert(
      await note.evaluate((field) => {
        const event = new Event('paste', { bubbles: true, cancelable: true })
        const getData = () => 'я'.repeat(field.maxLength + 1)
        Object.defineProperty(event, 'clipboardData', { value: { getData } })
        return !field.dispatchEvent(event)
      }),
    )
    assert.equal(await note.inputValue(), before)
  }
  const toast = p.locator('.toast[role="status"]')
  await toast.filter({ hasText: message || 'Слишком длинный текст' }).waitFor({ timeout: 1800 })
  assert.equal(await toast.count(), 1)
  const result = await action.evaluate((item) => {
    const banner = document.querySelector('.toast')
    if (!banner) return { error: 'Уведомление успело исчезнуть' }
    const rect = banner.getBoundingClientRect()
    const work = item.closest('.work').getBoundingClientRect()
    const button = item.getBoundingClientRect()
    const boxes = [item, item.closest('.wk-sticky'), ...document.querySelectorAll('.apphead,.footnav')]
    const overlaps = boxes.filter(Boolean).filter((node) => {
      const box = node.getBoundingClientRect()
      return (
        Math.min(rect.right, box.right) > Math.max(rect.left, box.left) + 0.5 &&
        Math.min(rect.bottom, box.bottom) > Math.max(rect.top, box.top) + 0.5
      )
    })
    return {
      overlaps: overlaps.map((el) => el.className),
      fullyVisible: button.top >= work.top - 1 && button.bottom <= work.bottom + 1,
      fits: rect.left >= -1 && rect.right <= innerWidth + 1 && banner.scrollWidth <= banner.clientWidth + 1,
      toastY: [rect.top, rect.bottom],
      buttonY: [button.top, button.bottom],
    }
  })
  assert(result.fits && result.fullyVisible && !result.overlaps.length, name + ' ' + JSON.stringify(result))
}
