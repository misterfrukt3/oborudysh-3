import { useEffect, useRef, useState } from 'react'
import { Check, ChevronRight, Clock3, Maximize2 } from 'lucide-react'
import { Button, Loading, Modal, Notice, PageTitle, Tag, useApp, useLoad, focusField } from './ui'
import { TextField } from './fields'
import {
  type Booking,
  type Day,
  type Period,
  type PolicyResponse,
  type Room,
  type StudioDraft,
  caption,
  day,
  iso,
  time,
} from './bookingTypes'
import {
  EventFields,
  MonthGrid,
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

const rooms: Room[] = ['626', '628']
// The details step has no clock inputs to highlight.
const reviewHint = (fields: Record<string, string>) => fields.start || fields.end || fields.needs
const mins = (v: string) => {
  const [h, m] = time(v).split(':').map(Number)
  return h * 60 + m
}
const point = (p: Period, start: number) => {
  const minute = mins(p.start)
  return { top: (minute - start) * 1.5 + 'px', height: Math.max(1, mins(p.end) - minute) * 1.5 + 'px' }
}
function Lines({
  value,
  chosen,
  select,
}: {
  value: Record<Room, Day>
  chosen: StudioDraft
  select: (room: Room, v: Period) => void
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
      {!free && <Notice>Свободных окон на этот день нет. Попробуй другую дату.</Notice>}
      <div className="topline">
        <small>Часы</small>
        {rooms.map((id) => (
          <b className={chosen.kind === id ? 'active' : ''} key={id}>
            {id}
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
        <small data-mark="free">Свободно</small>
        <small data-mark="busy">Занято</small>
        <small data-mark="some">Подготовка</small>
      </div>
      <small>
        Нажми на свободное окно и уточни время до минуты. Полосы в обеих колонках соответствуют одним часам.
      </small>
    </section>
  )
}

function StudioArt({ room }: { room: Room }) {
  const [zoom, set] = useState(false),
    [turn, rotate] = useState(false)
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
        onClick={() => set(true)}
      >
        {visual}
        <Maximize2 size={17} />
      </button>
      {zoom && (
        <Modal title={'Студия ' + room} close={() => set(false)}>
          {visual}
          <p>Условная схема помещения. Расположение мебели можно обсудить с командой.</p>
          <Button onClick={() => rotate(!turn)}>Повернуть</Button>
        </Modal>
      )}
    </>
  )
}
export default function Studios({ original, stale }: { original?: Booking; stale?: boolean }) {
  const { route, go, b, send, busy, back } = useApp()
  const room: Room = route.includes('628') ? '628' : '626'
  const id = 'studio-draft-' + b.me.id + '-' + (original?.number || 0) + '-' + (original?.version || 0)
  const prior = useRef(retrieve<StudioDraft & { date: string }>(id))
  const [d, set] = useState<StudioDraft & { date: string }>(() => {
    const p = prior.current
    const orgs = b.me.profile?.org || []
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
  const [details, setDetails] = useState(!!original)
  const [requested, requestDetails] = useState<typeof d>()
  const next = original ? details : route.endsWith('/details')
  const [month, move] = useState(firstOfMonth(d.date))
  const cfg = useLoad<PolicyResponse>('/rental/policy', b.revision)
  const [error, warn] = useState(''),
    [errors, setErrors] = useState<Record<string, string>>({})
  const selecting = useRef(false)
  const [lost, keep] = useState<string[]>([])
  const valid = !!d.start && !!d.end && Date.parse(d.end) > Date.parse(d.start)
  const query = usePlanning({
    kind: d.kind,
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
  const selection = useRef<HTMLDivElement>(null)
  const patch = (v: Partial<StudioDraft & { date: string }>) => {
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
    requestAnimationFrame(() => selection.current?.scrollIntoView({ block: 'center', behavior: 'instant' }))
  }
  const when = (details: boolean) => {
    if (original) {
      setDetails(details)
      document.querySelector('.work')?.scrollTo(0, 0)
    } else go('studio/' + d.kind + (details ? '/details' : ''), !details)
  }
  const canContinue =
    valid &&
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
      : !d.org
        ? 'org'
        : d.needs.some((x) => ['Другое', 'Помощь Media Tech'].includes(x)) && !d.assistance.trim()
          ? 'assistance'
          : ''
    if (invalid) {
      setErrors({ [invalid]: 'Заполни поле' })
      focusField(invalid)
      return
    }
    if (!valid || query.data?.error || query.pending || query.error) {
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
  if (!cfg.data || !rule || !query.data)
    return (
      <div className="wide stack">
        <PageTitle title={'Студия ' + d.kind} back />
        <Loading
          error={cfg.error || query.error}
          retry={() => {
            cfg.retry()
            query.retry()
          }}
        />
      </div>
    )
  const plan = query.data
  const startError = plan.fields.start || errors.start
  const endError = plan.fields.end || errors.end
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
  const windows = (end: boolean): ClockWindow[] | undefined =>
    slots?.map((slot) => {
      const a = minute(slot.start),
        z = minute(slot.end)
      if (!end) return [a, z - rule.minimum]
      const start = d.start ? minute(d.start) : a
      return [start < a ? z + 1 : start + rule.minimum, z]
    })
  const fields = (
    <div className="panel stack" ref={selection}>
      <div className="row">
        <h2>{caption(d.date)}</h2>
        <Tag>{d.kind}</Tag>
      </div>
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
      <Durations value={d} free={slots} minimum={rule.minimum} set={(end) => patch({ end })} sameDay />
      <small>
        Минимум {rule.minimum} мин · перерыв {rule.gap} мин · Москва
      </small>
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
        arrow
        disabled={!canContinue || !!requested || (query.pending && !query.rechecking)}
        aria-busy={!!requested}
        onClick={() => (query.pending ? requestDetails(d) : when(true))}
      >
        {requested ? 'Проверяем время…' : 'Далее'}
      </Button>
      <small>Время резервируется при отправке заявки.</small>
    </div>
  )
  return (
    <div className="wide stack rent-page">
      <PageTitle
        title={next ? 'Бронь студии ' + d.kind : 'Студия ' + d.kind}
        back={!original}
        share={!original && !next ? 'studio/' + d.kind : undefined}
      >
        {original && (
          <button className="textlink" onClick={() => (next ? back() : when(true))}>
            Назад
          </button>
        )}
      </PageTitle>
      {original?.reason && original.status === 'correction' && <Notice>{original.reason}</Notice>}
      {lost.length > 0 && (
        <Notice>В этой студии нет выбранных опций · {lost.join(', ')}. Уточни пожелания.</Notice>
      )}
      <div className="cols" inert={busy}>
        {next ? (
          <>
            <section className="panel stack">
              <h2>Детали съёмки</h2>
              <EventFields data={d} patch={patch} errors={errors} locked={!!original} />
              <div className="field">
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
            <div className="panel stack" id="field-period">
              <h2>Проверь время</h2>
              <ReviewPeriod value={d} choose={editTime} />
              {original && <ReviewChange original={original} value={d} added={!!changed} />}
              {query.error && hint && hint !== query.error && <Notice tone="error">{hint}</Notice>}
              <PlanNotices
                plan={plan}
                error={query.error || hint}
                pick={!query.error ? (v) => select(d.kind, v) : undefined}
              />
              {query.error && (
                <Button kind="secondary" onClick={query.retry}>
                  Проверить ещё раз
                </Button>
              )}
              <p>После отправки время будет занято за тобой. Согласование и назначение придут отдельно.</p>
              <Button
                disabled={!valid || !!query.error || query.pending || !!plan.error || busy}
                onClick={() => void submit()}
              >
                {busy ? 'Отправляем…' : original ? 'Сохранить изменения' : 'Отправить заявку'}
                <ChevronRight size={19} />
              </Button>
              <Button kind="secondary" onClick={editTime}>
                <Clock3 size={18} />
                Изменить время
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="stack">
              <div className="panel stack">
                <div className="tab-strip">
                  {rooms.map((k) => (
                    <button key={k} aria-pressed={d.kind === k} onClick={() => patch({ kind: k })}>
                      Студия {k}
                    </button>
                  ))}
                </div>
                <StudioArt room={d.kind} />
                <details>
                  <summary>Как найти и что внутри</summary>
                  <p>{rule.location}</p>
                  <p>{rule.equipment}</p>
                  <h3>Как завершить съёмку</h3>
                  <p>{rule.instructions}</p>
                  <Button kind="plain" onClick={() => go('rules')}>
                    Правила студии
                  </Button>
                </details>
              </div>
              <div className="panel">
                <MonthGrid
                  room
                  from={d.date}
                  month={month}
                  move={move}
                  onPick={(date) =>
                    patch({
                      date,
                      start: d.start ? iso(date, time(d.start)) : '',
                      end: d.end ? iso(date, time(d.end)) : '',
                    })
                  }
                />
              </div>
            </div>
            <div className="stack">
              {plan.rooms && <Lines value={plan.rooms} chosen={d} select={select} />}
              {fields}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
