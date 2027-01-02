import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Box, Check, ChevronDown, ChevronLeft, ChevronRight, Clock3 } from 'lucide-react'
import { Button, Loading, Modal, Notice, PageTitle, useApp, useLoad, focusField } from './ui'
import { TextField } from './fields'
import {
  type Booking,
  type Day,
  type Plan,
  type Period,
  type PolicyResponse,
  type Room,
  type StudioDraft,
  addDay,
  bookingOrganizations,
  caption,
  day,
  iso,
  periodLength,
  time,
} from './bookingTypes'
import {
  EventFields,
  MonthGrid,
  PauseNotice,
  PlanNotices,
  ReviewChange,
  ReviewPeriod,
  When,
  firstOfMonth,
  retrieve,
  stash,
  usePlanning,
} from './planning'

import { Durations, minute, type ClockWindow } from './clockInput'
import { RoomNumber } from './roomNumber'
import { StudioPhoto, type StudioPhotos } from './studioPhoto'
import { CalendarViewport, rentalEffect } from './rentalMotion227'
import './studios227.css'

declare const __LOCAL_ART__: boolean
function RoomPoster({ poster, room, loading = false }: { poster: string; room: Room; loading?: boolean }) {
  return (
    <div className="studio-viewer">
      <div className="studio-stage">
        <img src={poster} alt={'Планировка студии ' + room} />
      </div>
      <small role="status">
        {loading
          ? 'Загружаем просмотр студии…'
          : 'Не удалось открыть 3D-просмотр. Можно посмотреть изображение студии.'}
      </small>
    </div>
  )
}
const RoomViewer = __LOCAL_ART__
  ? lazy(() => import('./roomViewer').catch(() => ({ default: RoomPoster })))
  : null

const rooms: Room[] = ['626', '628']
// The details step has no clock inputs to highlight.
const reviewHint = (fields: Record<string, string>) => fields.start || fields.end || fields.needs
const mins = minute
const monday = (date: string) => addDay(date, -((new Date(date).getUTCDay() + 6) % 7))
const pad = (value: number) => String(value).padStart(2, '0')
const clock = (value: number) => pad(Math.floor(value / 60)) + ':' + pad(value % 60)
const interval = (start: number, end: number) => clock(start) + '–' + clock(end)
const periodOn = (date: string, a: number, z: number) => ({
  start: iso(date, clock(a)),
  end: iso(date, clock(z)),
})
type Selection = StudioDraft & { date: string }
type Drag = { id: number; y: number; scale: number; origin: number }
type WeekMove = 'prev' | 'next' | 'day'
type Band = { start: number; end: number; kind: 'free' | 'busy' | 'off' | 'gap' | 'past' | 'short' }

// Use the server's free intervals, including breaks, exceptions and the current minute.
// The same segments feed the miniature week and the interactive day.
function schedule(date: string, value: Day, now: string) {
  const starts = value.hours.map(([a]) => minute(a))
  const ends = value.hours.map(([, z]) => minute(z))
  const start = Math.min(...starts),
    end = Math.max(...ends)
  const rows: Band[] = []
  if (!(end > start)) return { start: 0, end: 0, rows }
  const offset = (v: string) => (Date.parse(v) - Date.parse(iso(date, '00:00'))) / 60000
  const busy = value.busy.map((v) => ({
    a: offset(v.start),
    z: offset(v.end),
    gap: v.gap,
    blocked: v.blocked,
  }))
  const free = value.free.map((v) => ({ a: minute(v.start), z: minute(v.end) }))
  const current = Math.ceil(offset(now))
  const cuts = [
    ...new Set([
      current,
      ...starts,
      ...ends,
      ...busy.flatMap(({ a, z, gap }) => [a - gap, a, z, z + gap]),
      ...free.flatMap(({ a, z }) => [a, z]),
    ]),
  ]
    .filter((n) => n >= start && n <= end)
    .sort((a, b) => a - b)
  for (let i = 1; i < cuts.length; i++) {
    const a = cuts[i - 1],
      z = cuts[i]
    const taken = busy.find((v) => v.a <= a && v.z >= z)
    const kind = free.some((v) => v.a <= a && v.z >= z)
      ? 'free'
      : taken?.blocked || !starts.some((s, j) => s <= a && ends[j] >= z)
        ? 'off'
        : taken
          ? 'busy'
          : busy.some((v) => v.a - v.gap <= a && v.z + v.gap >= z)
            ? 'gap'
            : z <= current
              ? 'past'
              : 'short'
    const previous = rows.at(-1)
    if (previous?.kind === kind) previous.end = z
    else rows.push({ start: a, end: z, kind })
  }
  return { start, end, rows }
}

function StudioWeek({
  draft,
  plan,
  gap,
  pick,
}: {
  draft: Selection
  plan: Plan
  gap: number
  pick: (date: string, move: WeekMove) => void
}) {
  const today = day(plan.now),
    first = monday(draft.date)
  const drag = useRef<{ id: number; x: number; y: number } | undefined>(undefined)
  const swipe = useRef(false)
  const date = draft.date
  const info = plan.rooms?.[draft.kind]
  const paused = !!plan.pauses?.[draft.kind]
  const step = (direction: number) => {
    const candidate = addDay(date, 7 * direction)
    if ((direction < 0 && first <= monday(today)) || (direction > 0 && addDay(first, 7) > '2099-12-31'))
      return
    pick(
      candidate < today ? today : candidate > '2099-12-31' ? '2099-12-31' : candidate,
      direction < 0 ? 'prev' : 'next',
    )
  }
  return (
    <>
      <div className="studio-month">
        <button
          type="button"
          aria-label="Предыдущая неделя"
          data-week="prev"
          disabled={first <= monday(today)}
          onClick={() => step(-1)}
        >
          <ChevronLeft />
        </button>
        <b aria-live="polite">{caption(date)}</b>
        <button
          type="button"
          aria-label="Следующая неделя"
          data-week="next"
          disabled={addDay(first, 7) > '2099-12-31'}
          onClick={() => step(1)}
        >
          <ChevronRight />
        </button>
      </div>
      <CalendarViewport first={first} mode="studio" selected={date}>
        <div
          className="studio-week"
          role="group"
          aria-label={'Неделя с ' + caption(first)}
          onPointerDown={(e) => {
            swipe.current = false
            if (e.isPrimary && e.button === 0)
              drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY }
          }}
          onPointerCancel={() => {
            drag.current = undefined
          }}
          onPointerUp={(e) => {
            const from = drag.current
            drag.current = undefined
            if (!from || from.id !== e.pointerId) return
            const dx = e.clientX - from.x
            if (Math.abs(dx) >= 32 && Math.abs(dx) > Math.abs(e.clientY - from.y) * 1.3) {
              swipe.current = true
              step(dx < 0 ? 1 : -1)
            }
          }}
        >
          {['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map((name, i) => {
            const d = addDay(first, i)
            const entry = d === date ? info : plan.week?.[d]?.[draft.kind]
            const disabled = d < today || d > '2099-12-31'
            const rows = !disabled && entry ? schedule(d, entry, plan.now).rows : []
            const ranges = entry?.free.map((v) => time(v.start) + '–' + time(v.end)).join(', ')
            const status = disabled
              ? 'вне срока записи'
              : paused
                ? 'приём заявок приостановлен'
                : !entry
                  ? 'уточнить расписание'
                  : ranges
                    ? 'свободно ' + ranges
                    : entry.hours.length
                      ? 'нет свободного времени'
                      : 'закрыто'
            return (
              <button
                type="button"
                key={i}
                data-studio-day={d}
                disabled={disabled}
                aria-pressed={d === date}
                aria-current={d === today ? 'date' : undefined}
                aria-label={name + ' ' + caption(d) + ', ' + status}
                title={caption(d) + ' · ' + status}
                onClick={(event) => {
                  if (!event.detail || !swipe.current) pick(d, 'day')
                }}
              >
                {name}
                <b>{Number(d.slice(8))}</b>
                <span className="studio-meter" aria-hidden="true">
                  {rows.map(({ start, end, kind }) => (
                    <i key={start} data-band={kind} style={{ flex: end - start }} />
                  ))}
                </span>
              </button>
            )
          })}
        </div>
      </CalendarViewport>
      <div className="studio-key" aria-hidden="true">
        {!paused && <span data-band="free">Свободно</span>}
        <span data-band="busy">Занято</span>
        <span>Недоступно</span>
      </div>
      {info ? (
        <small className="studio-hours">
          {info.hours.length
            ? info.hours.map(([a, z]) => time(a) + '–' + time(z)).join(', ') +
              ' мск' +
              (gap ? ' · Перерыв ' + gap + ' мин' : '')
            : 'Студия закрыта'}
        </small>
      ) : (
        <small className="studio-hours" aria-hidden="true">
          &nbsp;
        </small>
      )}
    </>
  )
}

const bandTitle = {
  busy: 'Занято',
  gap: 'Перерыв',
  past: 'Прошло',
  off: 'Закрыто',
  short: 'Мало времени',
  free: 'Свободно',
}
function StudioTime({
  draft,
  info,
  now,
  minimum,
  change,
}: {
  draft: Selection
  info: Day
  now: string
  minimum: number
  change: (v: Period) => void
}) {
  const { start, end, rows } = schedule(draft.date, info, now)
  const span = end - start
  const position = (t: number) => (100 * (t - start)) / span + '%'
  const area = (a: number, z: number) => ({ top: position(a), height: (100 * (z - a)) / span + '%' })
  const a = minute(draft.start),
    z = minute(draft.end)
  const selected = rows.find((v) => v.kind === 'free' && v.start <= a && z <= v.end && z - a >= minimum)
  const track = useRef<HTMLDivElement>(null)
  const drag = useRef<Drag | undefined>(undefined)
  const [preview, setPreview] = useState<Period>()
  const previous = useRef(draft.date)
  useLayoutEffect(() => {
    const old = previous.current
    previous.current = draft.date
    if (old === draft.date || !track.current) return
    rentalEffect(
      track.current,
      'interval',
      [
        { opacity: 0.42, transform: 'translateY(4px)' },
        { opacity: 1, transform: 'none' },
      ],
      185,
    )
  }, [draft.date])
  if (span <= 0)
    return (
      <div className="studio-closed">
        <b>Студия закрыта</b>
        <small>Выбери другой день или студию.</small>
      </div>
    )
  const step = Math.max(60, Math.ceil(span / 840) * 60)
  const marks = [start]
  for (let t = Math.ceil(start / step) * step; t < end; t += step)
    if (t - start >= span * 0.06 && end - t >= span * 0.06) marks.push(t)
  marks.push(end)
  const from = preview ? minute(preview.start) : a,
    to = preview ? minute(preview.end) : z
  const handle = (last: boolean) => {
    if (!selected) return null
    const min = last ? a + minimum : selected.start,
      max = last ? selected.end : z - minimum
    const value = last ? to : from
    const update = (n: number) => {
      const m = Math.max(min, Math.min(max, n))
      return periodOn(draft.date, last ? a : m, last ? m : z)
    }
    const dragged = (p: Drag, y: number, fine: boolean) => {
      const delta = y - p.y
      if (Math.abs(delta) < 2) return
      const step = fine ? 1 : 5
      return update(Math.round((p.origin + delta * p.scale) / step) * step)
    }
    return (
      <span
        tabIndex={0}
        role="slider"
        aria-orientation="vertical"
        aria-label={(last ? 'Конец' : 'Начало') + ' брони'}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={clock(value)}
        className={'studio-handle ' + (last ? 'end' : 'start')}
        onKeyDown={(e) => {
          const step = e.shiftKey ? 15 : 1
          const targets: Record<string, number> = {
            ArrowUp: value - step,
            ArrowLeft: value - step,
            ArrowDown: value + step,
            ArrowRight: value + step,
            PageUp: value - 15,
            PageDown: value + 15,
            Home: min,
            End: max,
          }
          if (Object.hasOwn(targets, e.key)) {
            e.preventDefault()
            change(update(targets[e.key]))
          }
        }}
        onPointerDown={(e) => {
          if (e.button !== 0 || !e.isPrimary || !track.current) return
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = {
            id: e.pointerId,
            y: e.clientY,
            scale: span / track.current.clientHeight,
            origin: value,
          }
        }}
        onPointerMove={(e) => {
          const p = drag.current
          if (p && e.pointerId === p.id) setPreview(dragged(p, e.clientY, e.shiftKey))
        }}
        onPointerUp={(e) => {
          const p = drag.current
          if (!p || e.pointerId !== p.id) return
          drag.current = undefined
          setPreview(undefined)
          const final = dragged(p, e.clientY, e.shiftKey)
          if (final) change(final)
        }}
        onLostPointerCapture={(e) => {
          if (e.pointerId !== drag.current?.id) return
          drag.current = undefined
          setPreview(undefined)
        }}
      />
    )
  }
  return (
    <div className="studio-timeline" role="group" aria-label={'Расписание студии ' + draft.kind}>
      <div className="studio-axis" aria-hidden="true">
        {marks.map((m) => (
          <span key={m} style={{ top: position(m) }}>
            {clock(m)}
          </span>
        ))}
      </div>
      <div className="studio-track" ref={track}>
        {marks.slice(1, -1).map((m) => (
          <i key={m} style={{ top: position(m) }} />
        ))}
        {rows.map(({ start: x, end: y, kind }) => {
          const label = bandTitle[kind] + ' · ' + interval(x, y)
          if (kind !== 'free')
            return (
              <div
                key={x}
                className="studio-band"
                data-band={kind}
                role="img"
                aria-label={label}
                title={label}
                style={area(x, y)}
              >
                {(y - x >= span * 0.06 ||
                  ((kind === 'busy' || kind === 'off') && y - x >= span * 0.04)) && <span>{label}</span>}
              </div>
            )
          const choices = []
          const bucket = Math.ceil(span / 12.5)
          for (let m = x; m <= y - minimum;) {
            let next = Math.floor(m / 60) * 60 + 60
            while (next - m < bucket) next += 60
            const until = next <= y - minimum && y - next >= bucket ? next : y
            const target = periodOn(
              draft.date,
              m,
              Math.min(y, m + (z - a >= minimum ? z - a : Math.max(minimum, 180))),
            )
            choices.push(
              <button
                type="button"
                key={m}
                title={label}
                aria-label={'Выбрать ' + time(target.start) + '–' + time(target.end)}
                style={area(m, until)}
                onClick={() => change(target)}
              />,
            )
            m = until
          }
          return choices
        })}
        {selected && (
          <div className="studio-highlight" data-dragging={!!preview || undefined} style={area(from, to)}>
            <b>{interval(from, to)}</b>
            {handle(false)}
            {handle(true)}
          </div>
        )}
      </div>
    </div>
  )
}
const point = (p: Period, start: number) => {
  const minute = mins(p.start)
  return { top: (minute - start) * 1.5 + 'px', height: Math.max(1, mins(p.end) - minute) * 1.5 + 'px' }
}
function Lines({
  value,
  chosen,
  select,
  pauses,
}: {
  value: Record<Room, Day>
  chosen: StudioDraft
  select: (room: Room, v: Period) => void
  pauses?: Plan['pauses']
}) {
  const { go } = useApp()
  const hours = rooms.flatMap((r) => value[r].hours)
  const start = Math.floor(Math.min(9 * 60, ...hours.map((v) => mins(v[0]))) / 60) * 60
  const end = Math.ceil(Math.max(19 * 60, ...hours.map((v) => mins(v[1]))) / 60) * 60
  const selected = (room: Room, slot: Period) =>
    room === chosen.kind &&
    chosen.start &&
    chosen.end &&
    Date.parse(chosen.start) >= Date.parse(slot.start) &&
    Date.parse(chosen.end) <= Date.parse(slot.end) &&
    Date.parse(chosen.end) > Date.parse(chosen.start)
  const free = rooms.some((r) => value[r].free.length)
  return (
    <section className="panel stack">
      <div className="row">
        <h2>Окна на день</h2>
        <small>Москва</small>
      </div>
      {!free && !pauses?.[chosen.kind] && (
        <Notice>Свободных окон на этот день нет. Попробуй другую дату.</Notice>
      )}
      <div className="topline">
        <small>Часы</small>
        {rooms.map((id) => (
          <b className={chosen.kind === id ? 'active' : ''} key={id}>
            {id}
            {pauses?.[id] && <small> · Пауза</small>}
          </b>
        ))}
      </div>
      <div className="time-scroll" tabIndex={0} role="region" aria-label="Расписание обеих студий">
        <div className="hour-stack" style={{ height: (end - start) * 1.5 + 22 }}>
          <div className="axis">
            {Array.from({ length: 1 + (end - start) / 60 }, (_, i) => (
              <small key={i} style={{ top: i * 90 }}>
                {String(start / 60 + i).padStart(2, '0')}:00
              </small>
            ))}
          </div>
          {rooms.map((room) => (
            <div key={room} className="studio-column" aria-label={'Студия ' + room}>
              {value[room].free.map((slot) => (
                <button
                  type="button"
                  className="studio-slot free"
                  key={slot.start}
                  aria-pressed={!!selected(room, slot)}
                  aria-label={'Студия ' + room + ' · свободно ' + time(slot.start) + ' – ' + time(slot.end)}
                  style={point(slot, start)}
                  onClick={() => select(room, slot)}
                >
                  <span>
                    <b>
                      {time(slot.start)}–{time(slot.end)}
                    </b>
                    <small>{selected(room, slot) ? '✓ Выбрано' : 'Свободно'}</small>
                  </span>
                </button>
              ))}
              {value[room].busy.map((x, i) => (
                <div key={i}>
                  <button
                    type="button"
                    className={'studio-slot ' + (x.mine ? 'mine' : 'busy')}
                    disabled={!x.number}
                    style={point(x, start)}
                    onClick={() => x.number && go('booking/' + x.number)}
                    aria-label={
                      time(x.start) + ' – ' + time(x.end) + (x.mine ? ' · моя бронь' : ' · недоступно')
                    }
                  >
                    <span>
                      <b>
                        {time(x.start)}–{time(x.end)}
                      </b>
                      <small>{x.mine ? 'Моя бронь' : x.blocked ? 'Закрыто' : 'Занято'}</small>
                      {x.title && <small>{x.title}</small>}
                    </span>
                  </button>
                  {x.gap > 0 && (
                    <span
                      className="preparation"
                      style={{ top: (mins(x.end) - start) * 1.5, height: x.gap * 1.5 }}
                    >
                      Перерыв
                    </span>
                  )}
                </div>
              ))}
              {value[room].free.some((x) => selected(room, x)) && (
                <span className="selected-period" style={point(chosen, start)}>
                  <Check size={15} />
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
      <div className="legend-dots">
        {free && <small data-mark="free">Свободно</small>}
        <small data-mark="busy">Занято</small>
        <small data-mark="some">Подготовка</small>
      </div>
      {free && (
        <small>
          Нажми на свободное окно и уточни время до минуты. Полосы в обеих колонках соответствуют одним
          часам.
        </small>
      )}
    </section>
  )
}

function StudioArt({ room }: { room: Room }) {
  const [zoom, set] = useState(false),
    [turn, rotate] = useState(false)
  const picture = __LOCAL_ART__ ? '/art/studio-' + room + '.png' : ''
  const description = room === '626' ? 'Съёмочная зона, рубка и склад' : 'Синий фон, свет и рабочие места'
  const visual = (
    <span className={'studio-drawing room-' + room + (turn ? ' turn' : '')}>
      <span className="floor-plan">
        <i className="room-back" />
        <i className="room-side" />
        <i className="room-cloth" />
        <i className="room-table" />
        <i className="room-chair" />
        <i className="room-chair right" />
        <i className="room-lamp" />
        <i className="room-lamp right" />
        {room === '626' && <i className="room-screen" />}
      </span>
    </span>
  )
  return (
    <>
      <button
        type="button"
        className="room-art"
        aria-label="Рассмотреть план студии"
        aria-haspopup="dialog"
        onClick={() => set(true)}
      >
        <span className="studio-preview">{picture ? <img src={picture} alt="" /> : visual}</span>
        <span className="studio-caption">
          {picture ? <b>{description}</b> : <RoomNumber room={room} />}
          <span>
            <Box size={16} />
            {picture ? 'Рассмотреть в 3D' : 'Рассмотреть план'}
          </span>
        </span>
      </button>
      {zoom && (
        <Modal title={'Студия ' + room} close={() => set(false)}>
          {RoomViewer ? (
            <Suspense fallback={<RoomPoster room={room} poster={picture} loading />}>
              <RoomViewer room={room} poster={picture} />
            </Suspense>
          ) : (
            <>
              {visual}
              <p>Условная схема помещения. Расположение мебели можно обсудить с командой.</p>
              <Button onClick={() => rotate(!turn)}>Повернуть</Button>
            </>
          )}
        </Modal>
      )}
    </>
  )
}
export default function Studios({ original, stale }: { original?: Booking; stale?: boolean }) {
  const { route, go, b, send, busy } = useApp()
  const room: Room = route.includes('628') ? '628' : '626'
  const id = 'studio-draft-' + b.me.id + '-' + (original?.number || 0) + '-' + (original?.version || 0)
  const prior = useRef(retrieve<StudioDraft & { date: string }>(id))
  const [d, set] = useState<StudioDraft & { date: string }>(() => {
    const p = prior.current
    const orgs = bookingOrganizations(b.me.profile)
    const target = (original?.kind as Room) || room
    return {
      date: day(original?.start || b.now),
      title: original?.title || '',
      org: original?.org || (orgs.length === 1 ? orgs[0] : ''),
      note: original?.note || '',
      needs: original?.needs || [],
      assistance: original?.assistance || '',
      start: original?.start || '',
      end: original?.end || '',
      ...p,
      kind: p && original ? p.kind : target,
    }
  })
  const [requested, requestDetails] = useState<typeof d>()
  const next = original ? !route.endsWith('/time') : route.endsWith('/details')
  const [month, move] = useState(firstOfMonth(d.date))
  const savedHours = useRef(new Map<string, Period>())
  const savedWeek = useRef(new Map<string, string>())
  const calendar = useRef<HTMLDivElement>(null)
  const calendarFocus = useRef<WeekMove | undefined>(undefined)
  const cfg = useLoad<PolicyResponse & StudioPhotos>('/rental/policy', b.revision)
  const [error, warn] = useState(''),
    [errors, setErrors] = useState<Record<string, string>>({})
  const selecting = useRef(false)
  const [lost, keep] = useState<string[]>([])
  const valid = !!d.start && !!d.end && Date.parse(d.end) > Date.parse(d.start)
  const query = usePlanning({
    kind: d.kind,
    week: !next,
    ...(valid ? { start: d.start, end: d.end } : {}),
    day: d.date,
    exclude: original?.number,
    needs: d.needs,
  })
  // Keep the rejection through a failed refresh. Only a fresh server check
  // can replace it when the staff restore the original hours or equipment.
  useEffect(() => {
    if (query.pending || query.error || !query.data || !reviewHint(errors)) return
    const { start, end, needs, ...other } = errors
    setErrors(other)
    warn('')
  }, [query.pending, query.error, query.data, errors])
  const rule = cfg.data?.data[d.kind]
  // Keep the calendar mounted during a date switch. A preview uses only the target day's
  // schedule from this exact week and viewer. Continuing still requires the fresh query.
  const scope = JSON.stringify([
    b.me.id,
    b.me.profileVersion,
    b.stage,
    b.training?.generation,
    b.rights,
    b.revision,
    d.kind,
    original?.number,
  ])
  const priorWeek = useRef<{ scope: string; data: Pick<Plan, 'now' | 'week' | 'pauses'> }>(undefined)
  useLayoutEffect(() => {
    if (next || query.error || priorWeek.current?.scope !== scope) priorWeek.current = undefined
    if (next || query.error || !query.data?.week) return
    const { now, week, pauses } = query.data
    priorWeek.current = { scope, data: { now, week, pauses } }
  }, [scope, query.data, query.error, next])
  const cached =
    !next && query.pending && !query.error && priorWeek.current?.scope === scope
      ? priorWeek.current.data
      : undefined
  const plan: Plan | undefined =
    query.data ||
    (cached && {
      ...cached,
      rooms: cached.week?.[d.date],
      error: '',
      warnings: [],
      fields: {},
    })
  const pause = plan?.pauses?.[d.kind]
  useLayoutEffect(() => {
    const target = calendarFocus.current
    // A cached week is already interactive. Don't move focus away from the
    // next control when the server later confirms the selected day or hours.
    if (!target || !calendar.current) return
    const arrow = calendar.current.querySelector<HTMLButtonElement>('[data-week="' + target + '"]:enabled')
    const date = calendar.current.querySelector<HTMLButtonElement>('[data-studio-day][aria-pressed=true]')
    ;(arrow || date)?.focus({ preventScroll: true })
    calendarFocus.current = undefined
  }, [d.date, query.data])
  // Only prefill a new, empty form once. Refreshes never replace manual input.
  const suggest = useRef(!original && !prior.current && !next)
  useEffect(() => {
    if (!suggest.current || !rule || !query.data?.rooms || query.pending || pause) return
    suggest.current = false
    if (d.start || d.end || next) return
    const free = query.data.rooms[d.kind].free
    const length = Math.max(180, rule.minimum)
    const first = free.find((v) => minute(v.end) - minute(v.start) >= length) || free[0]
    if (first)
      set({
        ...d,
        ...periodOn(d.date, minute(first.start), Math.min(minute(first.end), minute(first.start) + length)),
      })
  }, [rule, query.data, query.pending, d, next, pause])
  const selection = useRef<HTMLDivElement>(null)
  const patch = (v: Partial<StudioDraft & { date: string }>) => {
    suggest.current = false
    const value = { ...d, ...v }
    if (v.kind && v.kind !== d.kind && cfg.data) {
      const retained = d.needs.filter((k) => cfg.data!.data[v.kind!].needs.includes(k))
      keep(d.needs.filter((k) => !retained.includes(k)))
      value.needs = retained
      if (!original) go('studio/' + v.kind, true)
    }
    set(value)
    stash(id, value)
    warn('')
    setErrors({})
  }
  useEffect(() => {
    if (!original && room !== d.kind && cfg.data) patch({ kind: room })
  }, [room, cfg.data])
  const select = (kind: Room, v: Period) => {
    patch({ kind, start: v.start, end: v.end, date: day(v.start) })
    selection.current?.scrollIntoView({ block: 'center', behavior: 'instant' })
  }
  const when = (details: boolean) => {
    if (original) {
      go('amend/' + original.number + (details ? '' : '/time'), details)
    } else go('studio/' + d.kind + (details ? '/details' : ''), !details)
  }
  const canContinue =
    valid &&
    !pause &&
    !query.error &&
    !!query.data &&
    (!query.data.error || query.data.code === 'TOO_EARLY' || !!query.data.fields?.needs)
  // A staff change may start a refresh between pointerdown and click. Keep
  // that intent for this selection only. This never queues a reservation.
  useEffect(() => {
    if (!requested) return
    if (requested === d && !next && canContinue) {
      if (query.rechecking) return
      if (!query.pending) when(true)
    }
    requestDetails(undefined)
  }, [requested, d, next, canContinue, query.pending, query.rechecking])
  const submit = async () => {
    if (busy || selecting.current) return
    if (stale) {
      warn('Сначала сравни изменения. Твоя правка ещё не отправлена.')
      return
    }
    const invalid = !d.title.trim()
      ? 'title'
      : !original && !bookingOrganizations(b.me.profile).includes(d.org)
        ? 'org'
        : d.needs.some((x) => ['Другое', 'Помощь Media Tech'].includes(x)) && !d.assistance.trim()
          ? 'assistance'
          : ''
    if (invalid) {
      setErrors({ [invalid]: 'Заполни поле' })
      focusField(invalid)
      return
    }
    if (!valid || pause || query.data?.error || query.pending || query.error) {
      warn('Уточни время и проверь доступность помещения.')
      return
    }
    const { kind, start, end, title, org, note, assistance, needs } = d
    const common = {
      kind,
      start,
      end,
      note,
      needs,
      assistance: needs.some((n) => ['Помощь Media Tech', 'Другое'].includes(n)) ? assistance : '',
    }
    selecting.current = true
    try {
      const result = await send(
        original ? '/rental/booking/' + original.number : '/rental/bookings',
        original ? { ...common, action: 'edit', version: original.version } : { ...common, title, org },
        {
          onError: (e) => {
            warn(e.code === 'FIELDS' && reviewHint(e.fields) ? '' : e.message)
            setErrors(e.fields)
            query.retry()
            focusField(e.fields.start || e.fields.end ? 'period' : Object.keys(e.fields)[0] || 'form')
          },
        },
      )
      if (result) {
        stash(id, null)
        go('booking/' + result.number, true)
      }
    } finally {
      selecting.current = false
    }
  }
  if (!cfg.data || !rule || !plan)
    return (
      <div className="wide stack">
        <PageTitle title={'Студия ' + d.kind} back share={!original && !next ? null : undefined} />
        <Loading
          error={cfg.error || query.error}
          retry={() => {
            cfg.retry()
            query.retry()
          }}
        />
      </div>
    )
  const startError = plan.fields.start || errors.start
  const endError = plan.fields.end || errors.end
  const photo = cfg.data.photos?.[d.kind]
  const editTime = () => {
    when(false)
    if (startError || endError) focusField(startError ? 'start' : 'end')
  }
  const hint =
    error || reviewHint(errors) || (plan.code === 'FIELDS' ? reviewHint(plan.fields) : plan.error)
  const unavailable = cfg.data.blocked[d.kind]
  const changed =
    !!original &&
    (d.kind !== original.kind ||
      d.needs.some((x) => !original.needs.includes(x)) ||
      (!!d.assistance && d.assistance !== original.assistance))
  const slots = plan.rooms?.[d.kind].free
  const pickDate = (date: string, action?: WeekMove) => {
    const key = (value: string) => d.kind + '-' + value
    if (action && action !== 'day') {
      const last = savedWeek.current.get(key(monday(date)))
      if (last && last >= day(plan.now)) date = last
    }
    move(firstOfMonth(date))
    if (date === d.date) return
    calendarFocus.current = action
    savedWeek.current.set(key(monday(d.date)), d.date)
    if (valid && slots?.some((v) => minute(v.start) <= minute(d.start) && minute(d.end) <= minute(v.end))) {
      savedHours.current.set(key(d.date), { start: d.start, end: d.end })
    }
    const target = plan.week?.[date]?.[d.kind]
    const remembered = savedHours.current.get(key(date))
    if (
      remembered &&
      (!target ||
        target.free.some(
          (v) => minute(v.start) <= minute(remembered.start) && minute(remembered.end) <= minute(v.end),
        ))
    ) {
      patch({ date, ...remembered })
      return
    }
    const start = minute(d.start),
      end = minute(d.end)
    const fits = target?.free.some((v) => minute(v.start) <= start && end <= minute(v.end))
    if (!original && target && !fits && ((!d.start && !d.end) || valid)) {
      const length = valid ? Math.max(rule.minimum, end - start) : Math.max(rule.minimum, 180)
      const slot = target.free.find((v) => minute(v.end) - minute(v.start) >= length) || target.free[0]
      if (slot) {
        const a = minute(slot.start)
        patch({ date, ...periodOn(date, a, Math.min(minute(slot.end), a + length)) })
        return
      }
    }
    patch({ date, start: iso(date, time(d.start)), end: iso(date, time(d.end)) })
  }
  const durationButtons = [180, 300].map((length) => {
    const fits = slots?.filter((v) => minute(v.end) - minute(v.start) >= length) || []
    const slot = fits.find(
      (v) => minute(v.start) <= minute(d.start) && minute(d.start) + length <= minute(v.end),
    )
    const start = slot ? minute(d.start) : fits.length ? minute(fits[0].start) : 0
    return (
      <button
        key={length}
        type="button"
        disabled={!fits.length || length < rule.minimum}
        aria-pressed={!!slot && minute(d.end) - start === length}
        onClick={() => patch(periodOn(d.date, start, start + length))}
      >
        {length === 180 ? '3 часа' : '5 часов'}
      </button>
    )
  })
  const windows = (end: boolean): ClockWindow[] | undefined =>
    slots?.map((slot) => {
      const a = minute(slot.start),
        z = minute(slot.end)
      if (!end) return [a, z - rule.minimum]
      const start = d.start ? minute(d.start) : a
      return [start < a ? z + 1 : start + rule.minimum, z]
    })
  const otherRoom = d.kind === '626' ? '628' : '626'
  const fields = pause ? (
    <div className="studio-time stack">
      <h2>Расписание для просмотра</h2>
      {valid && (
        <small>
          Выбранное время · {caption(d.date)}, {time(d.start)}–{time(d.end)}
        </small>
      )}
      {!plan.pauses?.[otherRoom] && (
        <Button kind="secondary" onClick={() => patch({ kind: otherRoom })}>
          Открыть студию {otherRoom}
        </Button>
      )}
      {query.error && <Notice tone="error">{query.error}</Notice>}
      <Button kind="plain" disabled={query.pending} onClick={query.retry}>
        Проверить ещё раз
      </Button>
    </div>
  ) : (
    <div className="studio-time stack">
      <div className="row">
        <h2>Время</h2>
        <small>от {rule.minimum} мин</small>
      </div>
      <small className="studio-hint">Нажми на свободное время и потяни за края.</small>
      {plan.rooms ? (
        <StudioTime
          draft={d}
          info={plan.rooms[d.kind]}
          now={plan.now}
          minimum={rule.minimum}
          change={patch}
        />
      ) : (
        <div className="studio-timeline studio-loading-day" role="status">
          Уточняем расписание…
        </div>
      )}
      <div className="studio-controls" ref={selection}>
        <div className="time-pair">
          <When
            onlyTime
            label="Начало"
            value={d.start}
            date={d.date}
            set={(start) => patch({ start })}
            windows={windows(false)}
            step={rule.quickStep}
            error={startError}
            id="start"
          />
          <When
            onlyTime
            label="Конец"
            value={d.end}
            date={d.date}
            set={(end) => patch({ end })}
            id="end"
            windows={windows(true)}
            step={rule.quickStep}
            error={d.start && d.end && !valid ? 'Конец должен быть позже начала.' : endError}
          />
        </div>
        <div className="studio-quick" data-motion-local="">
          <b>Быстрый выбор</b>
          <div role="group" aria-label="Быстрый выбор длительности">
            {durationButtons}
          </div>
        </div>
      </div>
      {valid && !plan.error && (
        <div className="studio-summary" role="status">
          {caption(d.date)} · {time(d.start)}–{time(d.end)} · {periodLength(d)}
        </div>
      )}
      {!valid && !d.start && !d.end && (
        <small>
          {slots?.length
            ? 'Выбери время на шкале или введи его вручную.'
            : 'Выбери другую дату или студию.'}
        </small>
      )}
      <PlanNotices
        plan={plan}
        error={query.error || error}
        pick={!query.error ? (v) => select(d.kind, v) : undefined}
      />
      {query.error && (
        <Button kind="secondary" onClick={query.retry}>
          Проверить ещё раз
        </Button>
      )}
      <Button
        disabled={!canContinue || !!requested || (query.pending && !query.rechecking)}
        aria-busy={!!requested}
        onClick={() => (query.pending ? requestDetails(d) : when(true))}
      >
        {requested ? 'Проверяем время…' : 'Далее'}
        <ChevronRight size={19} />
      </Button>
      <small>Время резервируется при отправке заявки.</small>
    </div>
  )
  return (
    <div className={'stack rent-page studios-227 ' + (next ? 'narrow' : 'wide')}>
      <PageTitle
        title={next ? 'Бронь студии ' + d.kind : 'Студия ' + d.kind}
        back
        share={!original && !next ? 'studio/' + d.kind : undefined}
      />
      <PauseNotice pause={pause} />
      {original?.reason && original.status === 'correction' && <Notice>{original.reason}</Notice>}
      {lost.length > 0 && (
        <Notice>В этой студии нет выбранных опций · {lost.join(', ')}. Уточни пожелания.</Notice>
      )}
      <div className={next ? 'panel stack studio-review' : 'studio-layout'} inert={busy}>
        {next ? (
          <>
            <section className="stack">
              <h2>Студия {d.kind}</h2>
              <ReviewPeriod value={d} />
              <EventFields data={d} patch={patch} errors={errors} locked={!!original} />
              <div className="field studio-needs">
                <b>Подготовка студии</b>
                <div className="chips">
                  {[...new Set([...rule.needs, ...d.needs])].map((k) => {
                    const checked = d.needs.includes(k),
                      disabled = unavailable.includes(k) || !rule.needs.includes(k)
                    return (
                      <button
                        key={k}
                        type="button"
                        disabled={disabled && !checked}
                        aria-pressed={checked}
                        onClick={() =>
                          patch({ needs: checked ? d.needs.filter((v) => v !== k) : [...d.needs, k] })
                        }
                      >
                        {checked && <Check size={16} />}
                        {k}
                        {disabled ? ' · недоступно' : ''}
                      </button>
                    )
                  })}
                </div>
              </div>
              {d.needs.some((n) => ['Помощь Media Tech', 'Другое'].includes(n)) && (
                <TextField
                  label="Что подготовить"
                  id="assistance"
                  required
                  rows={3}
                  limit={400}
                  value={d.assistance}
                  onChange={(assistance) => patch({ assistance })}
                  error={errors.assistance}
                />
              )}
              <small>
                Для техники нужна отдельная заявка. Выбор фона в студии не резервирует переносной фон.
              </small>
            </section>
            <div className="stack" id="field-period">
              {original && <ReviewChange original={original} value={d} added={!!changed} />}
              {query.error && hint && hint !== query.error && <Notice tone="error">{hint}</Notice>}
              {!pause && (
                <PlanNotices
                  plan={plan}
                  error={query.error || hint}
                  pick={!query.error ? (v) => select(d.kind, v) : undefined}
                />
              )}
              {query.error && (
                <Button kind="secondary" onClick={query.retry}>
                  Проверить ещё раз
                </Button>
              )}
              {!pause && (
                <small>
                  После отправки время будет занято за тобой. Согласование и назначение придут отдельно.
                </small>
              )}
              <Button
                disabled={!valid || !!pause || !!query.error || query.pending || !!plan.error || busy}
                onClick={() => void submit()}
              >
                {busy ? 'Отправляем…' : original ? 'Сохранить изменения' : 'Отправить заявку'}
                <ChevronRight size={19} />
              </Button>
              <Button kind="plain" onClick={editTime}>
                <Clock3 size={18} />
                Изменить время
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="studio-day stack" ref={calendar}>
              <StudioWeek draft={d} plan={plan} gap={rule.gap} pick={pickDate} />
            </div>
            {fields}
            <section className="studio-info panel stack">
              {(!pause || rule.location || rule.equipment || rule.instructions || photo?.available) && (
                <>
                  <div className="row">
                    <h2>О студии</h2>
                    <small>6-й этаж · ауд. {d.kind}</small>
                  </div>
                  <StudioPhoto room={d.kind} info={photo} />
                  <StudioArt room={d.kind} key={d.kind} />
                </>
              )}
              {(rule.location || rule.equipment) && (
                <details>
                  <summary>
                    Как пройти и что есть в студии
                    <ChevronDown />
                  </summary>
                  {rule.location && <p>{rule.location}</p>}
                  {rule.equipment && <p>{rule.equipment}</p>}
                </details>
              )}
              {rule.instructions ? (
                <details>
                  <summary>
                    Правила студии
                    <ChevronDown />
                  </summary>
                  <h3>Как завершить съёмку</h3>
                  <p>{rule.instructions}</p>
                  <Button kind="plain" onClick={() => go('rules')}>
                    Все правила
                  </Button>
                </details>
              ) : (
                <Button kind="plain" onClick={() => go('rules')}>
                  Правила студии
                </Button>
              )}
            </section>
            <div className="panel stack studio-calendar">
              <h2>Календарь на месяц</h2>
              <MonthGrid room from={d.date} month={month} move={move} onPick={pickDate} />
            </div>
            <div className="stack studio-comparison">
              <div className="panel stack">
                <div className="tab-strip">
                  {rooms.map((k) => (
                    <button key={k} aria-pressed={d.kind === k} onClick={() => patch({ kind: k })}>
                      Студия {k}
                    </button>
                  ))}
                </div>
                {!pause && (
                  <Durations
                    value={d}
                    free={slots}
                    minimum={rule.minimum}
                    set={(end) => patch({ end })}
                    sameDay
                  />
                )}
              </div>
              {plan.rooms && <Lines value={plan.rooms} chosen={d} select={select} pauses={plan.pauses} />}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
