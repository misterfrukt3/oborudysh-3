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
export async function issue(owner, quantity = 1) {
  const { p } = owner
  await choose(owner, 'member', 'home')
  await tap(p, p.locator('.launch-gear'))
  await title(p, 'Техника')
  await p.getByRole('searchbox').first().fill('A7M4')
  await tap(p, 'Открыть · Sony α7 IV')
  await title(p, 'Карточка модели')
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
  await tap(p, 'Выдать')
  await title(p, 'Сейчас на руках')
}
export async function checkReturn(p) {
  await visit(p, 'Возврат')
  await tap(p, 'Выдача и приём')
  await title(p, 'Проверка возврата')
}
