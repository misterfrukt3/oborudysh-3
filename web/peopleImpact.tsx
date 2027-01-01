import { useEffect, useRef } from 'react'
import { date, levelName, Notice } from './ui'

type Position = { id: number; name: string; count?: number }
type Changes = { gained: Position[]; lost: Position[] }
export type LevelPreview = Changes & {
  token: string
  before: string
  after: string
  bookings: (Changes & { number: number; start: string; end: string; status: string })[]
  held: { number: number; name: string; unit: number | null; end: string; returned: boolean }[]
}

function Positions({ title, items }: { title: string; items: Position[] }) {
  if (!items.length) return null
  return (
    <div>
      <b>
        {title} · {items.length}
      </b>
      <ul>
        {items.map((item) => (
          <li key={item.id}>
            {item.name}
            {item.count && ' × ' + item.count}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function LevelChanges({ preview: p }: { preview: LevelPreview }) {
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    title.current?.focus()
  }, [p])
  return (
    <section className="stack level-impact" aria-labelledby="impact-title">
      <h3 ref={title} tabIndex={-1} id="impact-title">
        {levelName(p.before)} → {levelName(p.after)}
      </h3>
      <div className="subcard">
        <h4>Доступ к технике сейчас</h4>
        {!p.lost.length && !p.gained.length && <p>Доступные позиции не изменятся.</p>}
        <Positions title="Станут доступны" items={p.gained} />
        <Positions title="Станут недоступны" items={p.lost} />
        <small>
          Права главы и администраторов, а также ограничения сохранятся. Свободные экземпляры зависят от
          срока.
        </small>
      </div>
      <div className="subcard">
        <h4>Брони до выдачи · {p.bookings.length}</h4>
        {!p.bookings.length && <p>Изменение не затронет ни одной заявки.</p>}
        {p.bookings.map((row) => (
          <div className="stack tight" key={row.number}>
            <b>
              Техника №{row.number} · {row.status === 'approved' ? 'Согласована' : 'На рассмотрении'}
            </b>
            <small>
              {date(row.start)} – {date(row.end)}
            </small>
            <Positions title="Доступ появится" items={row.gained} />
            <Positions title="Доступ пропадёт" items={row.lost} />
            {!!row.lost.length && (
              <Notice>Бронь сохранится. Перед выдачей нужно пересмотреть состав.</Notice>
            )}
          </div>
        ))}
      </div>
      <div className="subcard">
        <h4>На руках · {p.held.length}</h4>
        {!p.held.length ? (
          <p>Нет выданной техники.</p>
        ) : (
          <>
            <p>Срок и состав выдачи сохранятся. Технику можно вернуть.</p>
            <ul>
              {p.held.map((item, index) => (
                <li key={index}>
                  {item.name}
                  {item.unit !== null && ' №' + item.unit}
                  <small>
                    Бронь №{item.number} · {item.returned ? 'Ожидает приёма' : 'до ' + date(item.end)}
                  </small>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </section>
  )
}
