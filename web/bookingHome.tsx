import { useEffect, useState } from 'react'
import {
  CalendarRange,
  Check,
  ChevronRight,
  CircleAlert,
  Clock3,
  Pencil,
  ShoppingBag,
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
  addDay,
  day,
  kinds,
  period,
  qty,
  time,
  titleSlot,
} from './bookingTypes'
import './bookings227.css'

export function visitText(row: Brief, slot: Visit, name: string | null) {
  if (name) return name + (row.reconfirm.includes(slot) ? ' · ждём подтверждения нового времени' : '')
  if (slot === 'opener' && row.kind !== 'equipment' && ['returned', 'problem'].includes(row.status))
    return 'Автор отправил фото'
  if (slot === 'opener' && ['issued', 'returned', 'problem'].includes(row.status))
    return row.kind === 'equipment' ? 'Комплект выдан' : 'Студия открыта'
  return 'Ожидается назначение'
}

function shownVisits(row: Brief) {
  const slots: Visit[] = ['opener', 'receiver']
  if (!row.closed) return row.mine || row.opener || row.receiver ? slots : []
  // The archive has actual employees only. A cancelled booking has no completed visit.
  return row.mine && row.status === 'closed' ? slots.filter((slot) => row[slot]) : []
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
      {shownVisits(r).map((slot) => (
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

function visitDay(at: string, now: string) {
  const date = day(at)
  const today = day(now)
  if (date === today) return 'Сегодня'
  if (date === addDay(today, 1)) return 'Завтра'
  if (date === addDay(today, -1)) return 'Вчера'
  return (
    date.slice(8) +
    '.' +
    date.slice(5, 7) +
    (date.slice(0, 4) === today.slice(0, 4) ? '' : '.' + date.slice(2, 4))
  )
}

function visitHeading(r: Brief) {
  if (r.closed) return kinds[r.kind]
  if (r.status === 'correction' && r.kind === 'equipment') return 'Исправить заявку'
  if (r.kind !== 'equipment') return kinds[r.kind]
  if (r.status === 'issued') return 'Вернуть технику'
  if (r.status === 'approved') return 'Получить технику'
  return kinds[r.kind]
}

function VisitStatus({ row: r }: { row: Brief }) {
  const issue = r.originalStudioClosed || r.urgent || r.status === 'problem'
  const change = !r.closed && (r.action || r.status === 'correction' || r.reconfirm.length > 0)
  const agreed = r.status === 'approved' || r.status === 'closed'
  const Icon = issue ? CircleAlert : change ? Pencil : agreed ? Check : Clock3
  let label = r.label
  if (r.originalStudioClosed && r.status !== 'correction') label = 'Студия закрыта'
  else if (r.urgent && r.status === 'issued')
    label = r.kind === 'equipment' ? 'Возврат просрочен' : 'Сдача просрочена'
  else if (r.urgent && r.status === 'approved')
    label = r.kind === 'equipment' ? 'Время выдачи прошло' : 'Время брони прошло'
  else if (r.status === 'correction' && r.due)
    label = r.urgent
      ? r.kind !== 'equipment' && r.when === r.start
        ? 'Правки закрыты'
        : 'Срок доработки истёк'
      : 'До ' + time(r.when) + ' мск'
  else if (r.label === 'Ожидает согласования') label = 'На проверке'
  const tone = issue ? 'issue' : change ? 'change' : agreed ? 'agreed' : 'normal'
  return (
    <span className={'bk-status bk-status-' + tone} title={r.label}>
      <Icon aria-hidden="true" size={14} />
      <span>{label}</span>
    </span>
  )
}

/** Personal lists share a compact view. The team register keeps its full operational summary. */
export function CompactBooking({
  row: r,
  unread = 0,
  overview = false,
}: {
  row: Brief
  unread?: number
  overview?: boolean
}) {
  const { go, b } = useApp()
  const at = r.closed ? r.start : r.when
  const chat = r.mine && !r.closed
  // The home tile already shows the correction deadline as its main time and badge.
  // Keep actual appointments together, including any slot still awaiting assignment.
  const deadline =
    overview &&
    r.status === 'correction' &&
    !!r.due &&
    at === r.due &&
    (r.kind === 'equipment' || at !== r.start)
  const visits = r.opener || r.receiver || (!overview && r.status === 'approved') ? shownVisits(r) : []
  const warning =
    !r.closed &&
    (r.originalStudioClosed || (!deadline && r.action) || r.reconfirm.length > 0 || r.status === 'problem')
  const range = period(r) + ' · мск'
  const showRange = !deadline && (day(r.start) !== day(r.end) || (at !== r.start && at !== r.end))
  const title = kinds[r.kind] + ' №' + r.displayNo
  return (
    <article className={'bk-entry' + (chat ? ' bk-chat-enabled' : '')}>
      <button
        type="button"
        className={'summary-card bk-card' + (r.urgent ? ' requires' : '')}
        onClick={() => go('booking/' + r.number)}
      >
        <span className="bk-time" title={range}>
          <time dateTime={at}>{time(at)}</time>
          <span>{visitDay(at, b.now)}</span>
          {!showRange && !deadline && (
            <span>{at === r.start ? 'до ' + time(r.end) : 'с ' + time(r.start)}</span>
          )}
        </span>
        <span className="bk-centre">
          <strong>{visitHeading(r)}</strong>
          <span>
            <small className="bk-event">
              <b title={r.title}>{r.title}</b>
              <span>
                ·{' '}
                {!overview && r.status === 'correction' && r.kind === 'equipment'
                  ? title
                  : '№' + r.displayNo}
              </span>
            </small>
          </span>
        </span>
        <VisitStatus row={r} />
        <ChevronRight className="bk-chevron" size={18} aria-hidden="true" />
        {(showRange || warning || visits.length > 0) && (
          <span className="bk-more">
            {showRange && <span>{range}</span>}
            {warning && <span className="bk-warning">{r.next}</span>}
            {visits.map((slot) => (
              <span key={slot}>
                {titleSlot(r.kind, slot)} · {visitText(r, slot, r[slot])}
              </span>
            ))}
          </span>
        )}
        <span className="sr-only-227">
          {title}. {r.label}. {!showRange && range} {!warning && r.next}
          {unread > 0 && ' Непрочитанных сообщений · ' + unread}
        </span>
      </button>
      {chat && (
        <button
          className="bk-chat"
          type="button"
          aria-label={'Чат · ' + title}
          title={unread ? 'Непрочитанных сообщений · ' + unread : 'Чат · ' + title}
          onClick={() => go('chat/' + r.number)}
        >
          <MessageCircle aria-hidden="true" size={17} />
          {unread > 0 && <span aria-hidden="true">{unread > 99 ? '99+' : unread}</span>}
        </button>
      )}
    </article>
  )
}

export function BookingSummary({
  data,
  counts,
  error,
}: {
  data?: { items: Brief[]; total: number; draft: CartSnapshot; board?: number }
  counts?: Counters
  error?: string
}) {
  const { go, busy, send, toast } = useApp()
  const [confirm, show] = useState<number | null>(null)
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
    <div className="bk-overview">
      <div className="bk-heading">
        <h2>Ближайшие брони</h2>
        {!!data?.total && (
          <button type="button" className="bk-all" onClick={() => go('mine')}>
            Все {data.total}
            <ChevronRight aria-hidden="true" size={16} />
          </button>
        )}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {!!data?.items.length && (
        <div className="bk-list">
          {data.items.map((r) => (
            <CompactBooking key={r.number} row={r} unread={counts?.bookings?.[r.number]} overview />
          ))}
        </div>
      )}
      {data && !data.items.length && (
        <div className="summary-placeholder bk-blank">
          <span className="glyph">
            <CalendarRange size={23} aria-hidden="true" />
          </span>
          <div>
            <h3>Пока нет броней</h3>
            <p>Здесь появятся твои заявки на технику и студии.</p>
          </div>
        </div>
      )}
      {d && data && (
        <div className="bk-draft">
          <span className="bk-bag">
            <ShoppingBag size={21} aria-hidden="true" />
          </span>
          <div className="bk-draft-body">
            <strong>
              <span>Черновик</span> · {d.title || 'Корзина'}
            </strong>
            <small>
              {period(d)} · {amount ? amount + ' шт.' : 'Осталось выбрать технику'}
              {data.draft.updated && <> · Изменён {date(data.draft.updated)}</>}
            </small>
          </div>
          <button type="button" className="bk-continue" onClick={() => go('gear-cart')}>
            Продолжить <ChevronRight size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="bk-delete"
            aria-label="Удалить черновик"
            onClick={() => show(data.draft.version)}
          >
            <Trash2 size={19} aria-hidden="true" />
          </button>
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
    </div>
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
