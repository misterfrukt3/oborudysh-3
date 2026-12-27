import { useState } from 'react'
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
import { type Brief, type CartSnapshot, type Counters, kinds, period, qty } from './bookingTypes'

export function SummaryCard({ row: r, unread = 0 }: { row: Brief; unread?: number }) {
  const { go } = useApp()
  return (
    <button
      type="button"
      className={'summary-card stack tight ' + (r.urgent ? 'requires' : '')}
      onClick={() => go('booking/' + r.number)}
    >
      <span className="row">
        <small>
          {kinds[r.kind]} · №{r.number}
        </small>
        <ChevronRight size={17} />
      </span>
      <b>{r.title}</b>
      <span>{period(r)}</span>
      <span className="tags">
        <Tag tone={r.status === 'approved' || r.status === 'closed' ? 'good' : 'accent'}>{r.label}</Tag>
        {unread > 0 && (
          <Tag>
            <MessageCircle size={15} /> {unread}
          </Tag>
        )}
      </span>
      <small>{r.next}</small>
      {!r.closed && r.opener && (
        <small>
          Куратор · {r.opener}
          {r.receiver && r.receiver !== r.opener ? ' · Приём ' + r.receiver : ''}
        </small>
      )}
    </button>
  )
}

export function BookingSummary() {
  const { go, b, busy, send } = useApp()
  const [confirm, show] = useState(false)
  const { data, error } = useLoad<{ items: Brief[]; total: number; draft: CartSnapshot; board?: number }>(
    '/rental',
    b.revision,
  )
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const d = data?.draft.data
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
              onClick={() => show(true)}
            >
              <Trash2 size={19} />
            </button>
          </div>
          <h2>{d.title || 'Комплект для съёмки'}</h2>
          <p>
            {period(d)} · {qty(d.items)} шт.
          </p>
          <small>Изменён {date(data.draft.updated)}</small>
          <Button onClick={() => go('gear-cart')} arrow>
            Продолжить
          </Button>
          {confirm && (
            <Modal title="Удалить черновик?" close={() => !busy && show(false)}>
              <p>Состав, время и детали будут удалены на всех устройствах.</p>
              <Button kind="secondary" disabled={busy} onClick={() => show(false)}>
                Оставить
              </Button>
              <Button
                kind="danger"
                disabled={busy}
                onClick={async () => {
                  if (
                    await send(
                      '/rental/draft',
                      { version: data.draft.version, data: null },
                      { method: 'PUT', message: 'Черновик удалён' },
                    )
                  )
                    show(false)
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
  const { data } = useLoad<{ items: Pick<Brief, 'number' | 'kind' | 'title'>[] }>(
    '/rental/returns',
    b.revision,
  )
  return (
    <>
      {data?.items?.map((r) => (
        <Button key={r.number} onClick={() => go('work/' + r.number)}>
          Сдать · {kinds[r.kind]} №{r.number} · {r.title}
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
          <small>Собрать комплект</small>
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
