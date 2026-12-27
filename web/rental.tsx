import { useRef } from 'react'
import { useApp, useLoad, PageTitle, Loading, Notice } from './ui'
import type { Booking } from './bookingTypes'
import Gear from './equipment'
import Studios from './studios'
import BookingCard, { Mine } from './bookings'
import RentalSettings from './schedule'

function Amendment({ number }: { number: number }) {
  const { b } = useApp()
  const q = useLoad<Booking>('/rental/booking/' + number, b.revision)
  const initial = useRef<Booking | null>(null)
  if (!q.data)
    return (
      <div className="narrow stack">
        <PageTitle title="Изменить заявку" back />
        <Loading error={q.error} retry={q.retry} />
      </div>
    )
  if (!q.data.canEdit)
    return (
      <div className="narrow stack">
        <PageTitle title="Изменить заявку" back />
        <Notice>Редактирование недоступно. Проверь актуальный статус.</Notice>
      </div>
    )
  initial.current ??= q.data
  return (
    <>
      {q.data.version !== initial.current.version && (
        <Notice tone="error">Эту заявку уже изменили. Сравни условия в актуальной карточке.</Notice>
      )}
      {initial.current.kind === 'equipment' ? (
        <Gear original={initial.current} />
      ) : (
        <Studios original={initial.current} />
      )}
    </>
  )
}

export default function Rental() {
  const { route } = useApp()
  const [section, id] = route.split('/')
  if (section === 'studio') return <Studios />
  if (section === 'schedule') return <RentalSettings />
  if (section === 'booking') return <BookingCard key={id} id={Number(id)} />
  if (section === 'amend') return <Amendment key={id} number={Number(id)} />
  if (['mine', 'archive'].includes(section)) return <Mine />
  return <Gear />
}
