import { useRef, useState } from 'react'
import { useApp, useLoad, PageTitle, Loading, Notice, Button } from './ui'
import type { Booking } from './bookingTypes'
import Gear from './equipment'
import Studios from './studios'
import BookingCard, { Mine } from './bookings'
import RentalSettings from './schedule'
import { CompareBooking } from './compareBooking'

function Amendment({ number }: { number: number }) {
  const { b } = useApp()
  const q = useLoad<Booking>('/rental/booking/' + number, b.revision)
  const initial = useRef<Booking | null>(null)
  const [compare, setCompare] = useState(false)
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
        <Notice>
          {q.data.status === 'correction' && q.data.next
            ? q.data.next
            : 'Редактирование недоступно. Проверь актуальный статус.'}
        </Notice>
      </div>
    )
  initial.current ??= q.data
  const stale = q.data.version !== initial.current.version
  return (
    <>
      {stale && (
        <div className="wide stale-booking">
          <Notice tone="error">
            <div className="row wrap">
              <b>Эту заявку уже изменили. Твои правки остались в форме.</b>
              <Button kind="secondary" onClick={() => setCompare(true)}>
                Сравнить изменения
              </Button>
            </div>
          </Notice>
          {compare && (
            <CompareBooking
              key={q.data.version}
              before={initial.current}
              current={q.data}
              close={() => setCompare(false)}
              resume={(r) => {
                initial.current = r
                setCompare(false)
                document.querySelector('.work')?.scrollTo(0, 0)
              }}
            />
          )}
        </div>
      )}
      <div key={initial.current.version} className="edit-form" data-stale={stale || undefined}>
        {initial.current.kind === 'equipment' ? (
          <Gear original={initial.current} stale={stale} />
        ) : (
          <Studios original={initial.current} stale={stale} />
        )}
      </div>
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
