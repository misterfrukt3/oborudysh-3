import { useState } from 'react'
import { Button, date, Modal, Notice, useApp } from './ui'
import { day, kinds, type Booking, type Cart, type StudioDraft } from './bookingTypes'
import { initialCart, retrieve, stash } from './planning'
import { accessoryLabel } from './own'

type StudioLocal = StudioDraft & { date: string }
type Local = { version: number; data: Cart } | StudioLocal
const key = (r: Booking, uid: number) =>
  r.kind === 'equipment'
    ? ['booking-edit', r.number, uid, r.version].join('-')
    : ['studio-draft', uid, r.number, r.version].join('-')

const group = {
  time: ['Срок и место', 'kind', 'start', 'end'],
  kit: ['Состав', 'items', 'own'],
  purpose: ['Тип съёмки', 'purpose'],
  needs: ['Что понадобится', 'needs', 'assistance'],
  note: ['Комментарий', 'note'],
} as const
type Field = keyof typeof group

function text(r: Booking, field: Field) {
  switch (field) {
    case 'time':
      return [kinds[r.kind], date(r.start, true), date(r.end, true)].join(' · ')
    case 'kit':
      return (
        [
          ...Object.entries(r.items).map(([k, n]) => (r.models[k] || 'Модель №' + k) + ' × ' + n),
          ...r.own.map((v) => accessoryLabel(v, r.models)).sort(),
        ].join(', ') || 'Нет позиций'
      )
    case 'needs':
      return [...r.needs, r.assistance].filter(Boolean).join(', ') || 'Без дополнительных условий'
    default:
      return r[field] || 'Не указано'
  }
}

export function CompareBooking({
  before,
  current,
  close,
  resume,
}: {
  before: Booking
  current: Booking
  close: () => void
  resume: (r: Booking) => void
}) {
  const { b } = useApp()
  const draft = retrieve<Local>(key(before, b.me.id))
  const mine: Booking = { ...before, ...(draft && ('data' in draft ? draft.data : draft)) }
  const keys: Field[] =
    before.kind === 'equipment' ? ['time', 'kit', 'purpose', 'note'] : ['time', 'needs', 'note']
  const differences = keys.filter(
    (k) => text(before, k) !== text(current, k) || text(before, k) !== text(mine, k),
  )
  // Only edits that do not conflict are preselected. All values come from the server until confirmed.
  const [picked, pick] = useState<Field[]>(() =>
    differences.filter((k) => text(before, k) === text(current, k)),
  )
  const [failed, warn] = useState(false)
  const next = () => {
    const merged = { ...current }
    for (const k of picked) {
      const [, ...fields] = group[k]
      for (const field of fields) Object.assign(merged, { [field]: mine[field] })
    }
    const value: Local =
      merged.kind === 'equipment'
        ? { version: 0, data: initialCart(merged.org, merged) }
        : {
            kind: merged.kind,
            date: day(merged.start),
            start: merged.start,
            end: merged.end,
            org: merged.org,
            title: merged.title,
            needs: merged.needs,
            assistance: merged.assistance,
            note: merged.note,
          }
    const k = key(current, b.me.id)
    if (picked.length) {
      stash(k, value)
      if (JSON.stringify(retrieve(k)) !== JSON.stringify(value)) {
        warn(true)
        return
      }
    } else stash(k, null)
    stash(key(before, b.me.id), null)
    resume(current)
  }
  return (
    <Modal title={'Сравнение · ' + kinds[current.kind] + ' №' + current.displayNo} close={close}>
      <div className="stack">
        <p>
          При открытии · {before.label}. Сейчас · {current.label}.
        </p>
        <p>
          Проверь новые условия. Отметь, что перенести из своего черновика. Остальные поля возьмём из
          текущей заявки.
        </p>
        {!differences.length && (
          <Notice>Состав, время и детали не изменились. Проверь статус и назначения в карточке.</Notice>
        )}
        {differences.map((k) => (
          <div key={k} className="subcard stack tight booking-compare">
            <h3>{group[k][0]}</h3>
            <small>При открытии</small>
            <p>{text(before, k)}</p>
            <small>Сейчас на сервере</small>
            <p>{text(current, k)}</p>
            {text(mine, k) !== text(before, k) && text(mine, k) !== text(current, k) && (
              <>
                <small>Мой черновик</small>
                <p>{text(mine, k)}</p>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={picked.includes(k)}
                    onChange={(e) =>
                      pick(e.target.checked ? [...picked, k] : picked.filter((v) => v !== k))
                    }
                  />
                  Перенести из черновика
                </label>
              </>
            )}
          </div>
        ))}
        {!draft && (
          <Notice>
            В этой вкладке нет сохранённого черновика. Перед продолжением скопируй нужный текст из формы.
          </Notice>
        )}
        {failed && (
          <Notice tone="error">
            Не удалось сохранить выбор в этой вкладке. Исходная форма остаётся открытой.
          </Notice>
        )}
        <Button onClick={next}>Продолжить редактирование</Button>
        <Button kind="secondary" onClick={close}>
          Вернуться к черновику
        </Button>
        <small>Заявка на сервере изменится только после повторного сохранения.</small>
      </div>
    </Modal>
  )
}
