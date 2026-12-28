import { useEffect, useState } from 'react'
import {
  ArrowUpRight,
  CalendarRange,
  ChevronRight,
  Clock3,
  Layers3,
  Trash2,
  MessageCircle,
} from 'lucide-react'
import { Button, Modal, Notice, Tag, useApp, useLoad, date } from './ui'
import {
  type Brief,
  type CartSnapshot,
  cartDraft,
  type Counters,
  type Visit,
  kinds,
  period,
  qty,
  titleSlot,
} from './bookingTypes'

export function visitText(row: Brief, slot: Visit, name: string | null) {
  if (name) return name + (row.reconfirm.includes(slot) ? ' · ждём подтверждения нового времени' : '')
  if (slot === 'opener' && ['issued', 'returned', 'problem'].includes(row.status))
    return row.kind === 'equipment' ? 'Комплект выдан' : 'Студия открыта'
  return 'Ожидается назначение'
}

export function SummaryCard({ row: r, unread = 0 }: { row: Brief; unread?: number }) {
  const { go } = useApp()
  const card = (
    <button
      type="button"
      className={'summary-card stack tight ' + (r.urgent ? 'requires' : '')}
      onClick={() => go('booking/' + r.number)}
    >
      <span className="row">
        <small>
          {kinds[r.kind]} · №{r.displayNo}
        </small>
        <ChevronRight size={17} />
      </span>
      <b>{r.title}</b>
      <span>{period(r)} · мск</span>
      <span className="tags">
        <Tag tone={r.status === 'approved' || r.status === 'closed' ? 'good' : 'accent'}>{r.label}</Tag>
        {unread > 0 && (
          <Tag>
            <MessageCircle size={15} /> {unread}
          </Tag>
        )}
      </span>
      <small>{r.next}</small>
      {!r.closed &&
        (r.mine || r.opener || r.receiver) &&
        (['opener', 'receiver'] as const).map((slot) => (
          <small key={slot}>
            {titleSlot(r.kind, slot)} · {visitText(r, slot, r[slot])}
          </small>
        ))}
    </button>
  )
  if (!r.mine || r.closed) return card
  return (
    <div className="stack tight">
      {card}
      <button type="button" className="textlink" onClick={() => go('chat/' + r.number)}>
        <MessageCircle size={16} /> Чат · {kinds[r.kind]} №{r.displayNo}
      </button>
    </div>
  )
}

export function BookingSummary() {
  const { go, b, busy, send, toast } = useApp()
  const [confirm, show] = useState<number | null>(null)
  const { data, error } = useLoad<{ items: Brief[]; total: number; draft: CartSnapshot; board?: number }>(
    '/rental',
    b.revision,
  )
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const d = cartDraft(data?.draft.data)
  const amount = qty(d?.items || {})
  const version = data?.draft.version
  useEffect(() => {
    if (confirm !== null && version !== confirm) {
      show(null)
      if (d) toast('Черновик изменился. Проверь состав перед удалением.')
    }
  }, [version, confirm])
  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}

      {d && data && (
        <div className="panel stack tight">
          <div className="row">
            <Tag>Черновик</Tag>
            <button
              type="button"
              className="round"
              aria-label="Удалить черновик"
              onClick={() => show(data.draft.version)}
            >
              <Trash2 size={19} />
            </button>
          </div>
          <h2>{d.title || 'Корзина'}</h2>
          <p>
            {period(d)} · {amount ? amount + ' шт.' : 'Осталось выбрать технику'}
          </p>
          <small>Изменён {date(data.draft.updated)}</small>
          <Button onClick={() => go('gear-cart')} arrow>
            Продолжить
          </Button>
          {confirm !== null && confirm === version && (
            <Modal title="Удалить черновик?" close={() => !busy && show(null)}>
              <p>Состав, время и детали будут удалены на всех устройствах.</p>
              <Button kind="secondary" disabled={busy} onClick={() => show(null)}>
                Оставить
              </Button>
              <Button
                kind="danger"
                disabled={busy}
                onClick={async () => {
                  if (
                    await send(
                      '/rental/draft',
                      { version: confirm, data: null },
                      { method: 'PUT', message: 'Черновик удалён' },
                    )
                  )
                    show(null)
                }}
              >
                Удалить
              </Button>
            </Modal>
          )}
        </div>
      )}
      <div className="panel stack">
        <div className="row">
          <h2>Ближайшие брони</h2>
          <button className="textlink" onClick={() => go('mine')}>
            Все {data?.total || ''}
          </button>
        </div>
        {data?.items.map((r) => (
          <SummaryCard key={r.number} row={r} unread={counts?.bookings?.[r.number]} />
        ))}
        {data && !data.items.length && (
          <div className="summary-placeholder">
            <CalendarRange size={28} />
            <p>Здесь появятся твои заявки на технику и студии.</p>
          </div>
        )}
      </div>
      {data?.board !== undefined && (
        <Button kind="secondary" onClick={() => go('board')}>
          <Clock3 size={19} />
          Сейчас в рубке · свободны {data.board}
        </Button>
      )}
      <Button kind="secondary" onClick={() => go('talk')}>
        <MessageCircle size={19} />
        Переписки {counts?.unread ? '· ' + counts.unread : ''}
      </Button>
    </>
  )
}

export function ReturnLinks() {
  const { b, go } = useApp()
  const { data } = useLoad<{ items: Pick<Brief, 'number' | 'displayNo' | 'kind' | 'title'>[] }>(
    '/rental/returns',
    b.revision,
  )
  return (
    <>
      {data?.items?.map((r) => (
        <Button key={r.number} onClick={() => go('work/' + r.number)}>
          Сдать · {kinds[r.kind]} №{r.displayNo} · {r.title}
        </Button>
      ))}
    </>
  )
}

export function StartBooking() {
  const { go } = useApp()
  return (
    <div className="launch-grid">
      <button className="launch-gear" onClick={() => go('catalog')}>
        <span>
          <b>Техника</b>
          <small>Выбрать технику</small>
        </span>
        <img src="/art/equipment-camera.svg" alt="" />
        <ArrowUpRight />
      </button>
      {(['626', '628'] as const).map((n) => (
        <button key={n} className={'launch-room launch-' + n} onClick={() => go('studio/' + n)}>
          <small>Студия</small>
          <b>{n}</b>
          <ArrowUpRight />
        </button>
      ))}
      <button className="launch-kits" onClick={() => go('kits')}>
        <Layers3 size={21} />
        <b>Готовые наборы</b>
        <ChevronRight size={19} />
      </button>
    </div>
  )
}
