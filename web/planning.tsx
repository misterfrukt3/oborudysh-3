import { tabStorage } from './tabStorage'
import { CalendarViewport } from './rentalMotion227'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { CalendarDays, ChevronLeft, ChevronRight, Clock3 } from 'lucide-react'
import { asError, preview } from './api'
import {
  type Booking,
  type Cart,
  type GearDay,
  type IntakePause,
  type Period,
  type PolicyResponse,
  type Plan,
  addDay,
  bookingOrganizations,
  caption,
  day,
  iso,
  local,
  period,
  periodLength,
  time,
} from './bookingTypes'
import { Button, Notice, Tag, date, useApp, useLoad } from './ui'
import { type ClockWindow, ClockInput, Durations, QuickTime, minute, parseClock } from './clockInput'
import { DateInput } from './dateInput'
import { TextField } from './fields'

function sameWeek(selected: string, today: string) {
  const offset = (new Date(selected).getUTCDay() + 6) % 7
  return today >= addDay(selected, -offset) && today <= addDay(selected, 6 - offset)
}

export function usePlanning<T = Plan>(body: object | null, refresh = 0) {
  const { b } = useApp()
  const request = body ? JSON.stringify(body) : ''
  // An old preview belongs to this user and object. In particular, never
  // show the schedule of another booking after a failed request.
  const source = body as {
    view?: string
    q?: string
    kind?: string
    start?: string
    end?: string
    model?: number
    exclude?: number
    day?: string
    week?: boolean
    month?: string
    responsible?: boolean
  } | null
  const scope = JSON.stringify([
    b.me.id,
    b.me.profileVersion,
    b.stage,
    b.training?.generation,
    b.rights,
    source?.view === 'mine'
      ? body
      : [
          source?.view,
          source?.kind,
          source?.model,
          source?.exclude,
          source?.day,
          // An equipment month is a window on the same draft. Keep its fields
          // mounted while the next window loads, including manual date input.
          source?.kind === 'equipment' ? null : source?.month,
          source?.responsible,
        ],
  ])
  // Keep the date fields mounted while loading, but never quote a stock count
  // from a previous interval, even if the request for the new dates fails.
  const range = source?.kind === 'equipment' ? JSON.stringify([source.start, source.end]) : undefined
  const [result, set] = useState<{
    data?: T
    error?: string
    key: string
    scope: string
    range?: string
    offline?: boolean
  }>({ key: '', scope: '' })
  const [turn, retry] = useState(0)
  const inputKey = request + '!'
  // A free start time can expire without a revision change. Recheck a visible
  // studio week on the server minute, including when a suspended tab wakes.
  const room = source?.kind === '626' || source?.kind === '628'
  const today = day(b.now)
  const usesToday =
    room && (source.day === today || (source.week && source.day && sameWeek(source.day, today)))
  // Timed pauses also change without a revision, even when viewing a future week.
  const newBooking = source?.kind && !source.exclude && source.view !== 'mine'
  const clock = usesToday || newBooking ? local(b.now) : today
  const key = inputKey + b.revision + ':' + turn + ':' + refresh + ':' + clock
  useEffect(() => {
    let active = true
    if (!request) return
    const timeout = setTimeout(
      () =>
        void preview<T>(JSON.parse(request))
          .then((data) => {
            if (active) set({ data, key, scope, range })
          })
          .catch((e) => {
            if (!active) return
            const failure = asError(e)
            const offline = failure.status === 0
            set((old) => {
              const data = offline && old.scope === scope ? old.data : undefined
              return {
                error: failure.message + (data ? ' Показаны данные последней проверки.' : ''),
                data,
                key,
                scope,
                range: old.range,
                offline,
              }
            })
          }),
      source?.view === 'mine' && !source.q ? 0 : 70,
    )
    return () => {
      active = false
      clearTimeout(timeout)
    }
  }, [key, scope, range])
  useEffect(() => {
    if (!result.offline || !request) return
    const reload = () => retry((v) => v + 1)
    window.addEventListener('ob3-reconnected', reload)
    return () => window.removeEventListener('ob3-reconnected', reload)
  }, [result.offline, request])
  // A reserved interval can start or finish while the catalog stays open,
  // even without a new mutation. Refresh only undated equipment previews.
  const currentStock = source?.kind === 'equipment' && !(source.start && source.end)
  useEffect(() => {
    if (!currentStock || !result.data || result.key !== key || result.offline) return
    const checkedAt = Date.now()
    const refreshVisible = () => {
      if (!document.hidden && Date.now() - checkedAt >= 60000) retry((v) => v + 1)
    }
    const timer = window.setInterval(refreshVisible, 60000)
    document.addEventListener('visibilitychange', refreshVisible)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refreshVisible)
    }
  }, [key, currentStock, result])
  const same = !!request && result.scope === scope
  return {
    data: same ? result.data : undefined,
    changedRange: same && !!result.data && result.range !== range,
    error: same ? result.error : undefined,
    pending: !!request && (!same || key !== result.key || !!(result.offline && result.data)),
    // Distinguish a background revision check from validation of a new selection.
    rechecking:
      same && !!result.data && !result.offline && result.key.startsWith(inputKey) && key !== result.key,
    retry: () => retry((v) => v + 1),
  }
}
export function stash(key: string, value: unknown) {
  try {
    if (value === null) tabStorage.removeItem(key)
    else tabStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* Disabled in some Telegram clients. The server still owns saved drafts. */
  }
}
export function retrieve<T>(key: string): T | undefined {
  try {
    return JSON.parse(tabStorage.getItem(key) || 'null') ?? undefined
  } catch {
    return undefined
  }
}

export const initialCart = (org = '', source?: Booking): Cart => ({
  title: source?.title || '',
  org: source?.org || org,
  note: source?.note || '',
  items: source?.items || {},
  responsible: source?.responsible || false,
  start: source?.start || '',
  end: source?.end || '',
  purpose: source?.purpose || '',
  own: source?.own || [],
})
export const firstOfMonth = (d: string) => d.slice(0, 7) + '-01'
const monday = (d: string) => addDay(d, -((new Date(d).getUTCDay() + 6) % 7))
export const firstCell = (d: string) => monday(firstOfMonth(d))
const shortDate = (d: string) => d.slice(8) + '.' + d.slice(5, 7)
export function PauseNotice({ pause }: { pause?: IntakePause }) {
  if (!pause) return null
  return (
    <Notice>
      <strong data-booking-pause="">Приём новых заявок приостановлен</strong>
      {pause.reason && <div>{pause.reason}</div>}
      {pause.until && <small>Предполагаемое открытие · {date(pause.until, true)}</small>}
    </Notice>
  )
}
export function MonthGrid({
  month,
  move,
  from: start,
  to: end,
  onPick: pick,
  weekPreview,
  days,
  paused = false,
  room = false,
  allowWeek = false,
  weekFirst = false,
  operation,
}: {
  month: string
  move: (d: string) => void
  from: string
  to?: string
  onPick: (d: string) => void
  weekPreview?: (date: string) => React.ReactNode
  days?: Record<string, GearDay>
  paused?: boolean
  room?: boolean
  allowWeek?: boolean
  weekFirst?: boolean
  operation?: 'issue' | 'receive'
}) {
  const { b } = useApp()
  const now = day(b.now)
  const [week, setWeek] = useState(weekFirst)
  const drag = useRef<{ id: number; x: number; y: number } | undefined>(undefined)
  const swiped = useRef(false)
  const weekly = allowWeek && week
  // The model's week only browses stock. The month retains the original date picker.
  const browse = weekly && !!weekPreview
  const focus = month >= now ? month : now
  const from = browse ? focus : start
  const to = browse ? undefined : end
  const onPick = browse ? move : pick
  const first = weekly ? monday(focus) : firstCell(month)
  const last = weekly ? addDay(first, 6) : ''
  const names = {
    closed: 'Передача закрыта',
    free: 'Всё доступно',
    busy: 'Ничего не доступно',
    some: 'Доступна часть',
    schedule: paused ? 'По графику, приём заявок приостановлен' : 'Открыто по графику',
  }
  const weekdays = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
  const visible = Array.from({ length: weekly ? 7 : 42 }, (_, i) => addDay(first, i))
  const stock = !browse && visible.some((d) => ['free', 'busy', 'some'].includes(days?.[d]?.state || ''))
  const agreement = !browse && visible.some((d) => days?.[d]?.byAgreement)
  const atStart = weekly ? first <= monday(now) : firstOfMonth(month) <= firstOfMonth(now)
  const atEnd = weekly ? last >= '2099-12-31' : month >= '2099-12-01'
  const step = (delta: number) => {
    if (delta < 0 ? atStart : atEnd) return
    if (weekly) {
      move(addDay(first, delta * 7))
      return
    }
    const date = new Date(firstOfMonth(month))
    date.setUTCMonth(date.getUTCMonth() + delta)
    move(date.toISOString().slice(0, 10))
  }
  return (
    <div className="rent-month stack tight" data-scale={weekly ? 'week' : 'month'}>
      <div className="chips">
        {[now, addDay(now, 1)].map((d, i) => (
          <button
            type="button"
            key={d}
            disabled={!!operation && days?.[d]?.[operation]?.length === 0}
            aria-pressed={from === d || to === d}
            onClick={() => {
              move(weekly ? d : firstOfMonth(d))
              onPick(d)
            }}
          >
            {i ? 'Завтра' : 'Сегодня'}
          </button>
        ))}
        {allowWeek && (
          <button
            type="button"
            aria-label={weekly ? 'Показать месяц' : 'Показать неделю'}
            onClick={() => setWeek(!week)}
          >
            {weekly ? 'Месяц' : 'Неделя'}
          </button>
        )}
      </div>
      <div className="row">
        <button
          type="button"
          className="round"
          disabled={atStart}
          aria-label={weekly ? 'Предыдущая неделя' : 'Предыдущий месяц'}
          onClick={() => step(-1)}
        >
          <ChevronLeft />
        </button>
        <h3>
          {weekly
            ? shortDate(first) +
              (first.slice(0, 4) === last.slice(0, 4) ? '' : '.' + first.slice(0, 4)) +
              ' – ' +
              shortDate(last) +
              '.' +
              last.slice(0, 4)
            : caption(month, { month: 'long', year: 'numeric' })}
        </h3>
        <button
          type="button"
          className="round"
          disabled={atEnd}
          aria-label={weekly ? 'Следующая неделя' : 'Следующий месяц'}
          onClick={() => step(1)}
        >
          <ChevronRight />
        </button>
      </div>
      <CalendarViewport
        first={first}
        mode={weekly ? 'week' : 'month'}
        selected={operation === 'issue' && to ? to : from}
      >
        <div
          className="calendar-grid"
          onPointerDown={(e) => {
            swiped.current = false
            if (e.isPrimary && e.button === 0)
              drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY }
          }}
          onPointerCancel={() => {
            drag.current = undefined
          }}
          onPointerUp={(e) => {
            const start = drag.current
            drag.current = undefined
            if (!start || start.id !== e.pointerId) return
            const dx = e.clientX - start.x
            if (Math.abs(dx) >= 32 && Math.abs(dx) > Math.abs(e.clientY - start.y) * 1.3) {
              swiped.current = true
              step(dx < 0 ? 1 : -1)
            }
          }}
        >
          {!weekly && weekdays.map((d) => <small key={d}>{d}</small>)}
          {visible.map((d, index) => {
            const endpoint = d === from || d === to,
              inside = from && to && d >= from && d <= to
            const closed = operation && days?.[d]?.[operation]?.length === 0
            const code =
              browse && days?.[d]
                ? days[d].issue.length
                  ? 'schedule'
                  : 'closed'
                : closed
                  ? 'closed'
                  : days?.[d]?.state
            const confirm = !browse && !closed && !!days?.[d]?.byAgreement
            const description =
              confirm && code === 'schedule'
                ? 'Передача по согласованию'
                : code
                  ? names[code] + (confirm ? ', передача по согласованию' : '')
                  : ''
            return (
              <button
                type="button"
                key={d}
                disabled={d < now || d > '2099-12-31' || closed || (weekly && !days?.[d])}
                aria-label={caption(d) + (description ? ', ' + description : '')}
                title={description || undefined}
                aria-pressed={endpoint}
                data-day={d}
                data-mark={code}
                data-agreement={confirm || undefined}
                className={[
                  !weekly && d.slice(5, 7) !== month.slice(5, 7) ? 'other' : '',
                  endpoint ? 'edge' : '',
                  inside ? 'inside' : '',
                  d === from ? 'from' : '',
                  d === to ? 'to' : '',
                  d === now ? 'today' : '',
                ].join(' ')}
                onClick={(event) => {
                  if (!event.detail || !swiped.current) onPick(d)
                }}
              >
                {weekly && <small aria-hidden="true">{weekdays[index]}</small>}
                <span>{Number(d.slice(8))}</span>
              </button>
            )
          })}
        </div>
      </CalendarViewport>
      {!room && !paused && (
        <div className="legend-dots">
          {stock && (
            <>
              <small data-mark="free">Всё свободно</small>
              <small data-mark="some">Часть</small>
              <small data-mark="busy">Занято</small>
            </>
          )}
          <small data-mark="closed">Закрыто</small>
          {agreement && <small data-agreement>По согласованию</small>}
        </div>
      )}
      {browse && weekPreview(focus)}
    </div>
  )
}

export function When({
  value,
  set,
  label,
  id,
  onlyTime = false,
  manualDate,
  date: knownDate,
  error,
  windows,
  step = 30,
}: {
  value: string
  set: (v: string) => void
  label: string
  id: string
  onlyTime?: boolean
  manualDate?: { minimum: string; clock: string }
  date?: string
  error?: string
  windows?: ClockWindow[]
  step?: number
}) {
  const [date, setDate] = useState(knownDate || day(value)),
    [clock, setClock] = useState(time(value))
  // Only complete times are exposed to the booking. Keep the date and raw
  // input visible through an incomplete or invalid edit.
  const sent = useRef<string | undefined>(undefined)
  // Sync a slider or calendar selection before painting its new preview.
  useLayoutEffect(() => {
    if (knownDate !== undefined) setDate(knownDate)
    if (sent.current !== value) {
      setDate(knownDate || day(value))
      setClock(time(value))
    }
    sent.current = undefined
  }, [value, knownDate])
  const update = (d: string, t: string) => {
    setDate(d)
    setClock(t)
    const next = iso(d, parseClock(t).value)
    if (next !== value) {
      sent.current = next
      set(next)
    }
  }
  return (
    <fieldset className="field exact-time" id={'field-' + id}>
      <legend>{label}</legend>
      <div>
        {manualDate ? (
          <DateInput
            label={label}
            value={date}
            minimum={manualDate.minimum}
            change={(v) => update(v, clock || (v ? manualDate.clock : ''))}
          />
        ) : (
          !onlyTime && (
            <input
              type="date"
              aria-label={'Дата · ' + label}
              value={date}
              onChange={(e) => update(e.target.value, clock)}
            />
          )
        )}
        <ClockInput
          label={label}
          value={clock}
          id={id}
          change={(v) => update(knownDate || date, v)}
          error={error}
        />
      </div>
      <QuickTime windows={windows} step={step} label={label} choose={(v) => update(knownDate || date, v)} />
    </fieldset>
  )
}

export function PeriodInputs({
  d,
  patch,
  errors = {},
  days,
}: {
  d: Period
  patch: (v: Partial<Period>) => void
  errors?: Record<string, string>
  days?: Record<string, GearDay>
}) {
  const { b } = useApp()
  const rule = useLoad<PolicyResponse>('/rental/policy', b.revision)
  const step = rule.data?.data.equipment.quickStep
  const windows = (value: string, field: 'issue' | 'receive'): ClockWindow[] | undefined =>
    days?.[day(value)]?.[field].map(([a, z]) => [minute(a), minute(z)])
  return (
    <div className="stack tight">
      <When
        label="Выдача"
        manualDate={{ minimum: day(b.now), clock: '10:00' }}
        id="start"
        value={d.start}
        set={(v) => patch({ start: v })}
        error={errors.start}
        windows={windows(d.start, 'issue')}
        step={step}
      />
      <When
        label="Возврат"
        manualDate={{ minimum: day(b.now), clock: '18:00' }}
        id="end"
        value={d.end}
        set={(v) => patch({ end: v })}
        error={errors.end}
        windows={windows(d.end, 'receive')}
        step={step}
      />
      <Durations value={d} set={(end) => patch({ end })} />
      <small>Точное время по Москве. Подготовка после приёма занимает 30 минут.</small>
    </div>
  )
}

export function DraftWindow({
  plan,
  expires,
  choosing = false,
}: {
  plan: Pick<Plan, 'now' | 'opensAt'>
  expires?: string | null
  choosing?: boolean
}) {
  if (!plan.opensAt) return null
  const expiresAt = expires ? Date.parse(expires) : Date.parse(plan.now) + 10 * 86400000
  return (
    <Notice>
      <div className="stack tight" data-draft-window="">
        <b>Подать заявку на технику можно с {date(plan.opensAt, true)}</b>
        {choosing ? (
          <span>
            На аккаунте один черновик. Он хранится 10 дней с последней правки. Бронь студии останется в
            силе. Пока заявка не отправлена, технику могут занять.
          </span>
        ) : (
          <span>
            {expires ? 'Черновик доступен до ' + date(expires, true) + '. ' : ''}
            Состав хранится 10 дней с последней правки без резерва.
          </span>
        )}
        {expiresAt <= Date.parse(plan.opensAt) && (
          <strong>Черновик истечёт до открытия подачи. Сохрани состав как личный набор.</strong>
        )}
      </div>
    </Notice>
  )
}

export function PlanNotices({
  plan,
  error,
  pick,
}: {
  plan?: Plan
  error?: string
  pick?: (v: Period) => void
}) {
  const message = error || plan?.error
  return (
    <>
      {message && <Notice tone="error">{message}</Notice>}
      {plan?.warnings?.length ? <Notice>{plan.warnings.join(' ')}</Notice> : null}
      {pick && message && !!plan?.suggestions?.length && (
        <div className="stack tight">
          <b>Другие окна той же длительности</b>
          {plan.suggestions.map((x) => (
            <Button kind="secondary" key={x.start} onClick={() => pick(x)}>
              <Clock3 size={18} />
              {period(x)}
            </Button>
          ))}
        </div>
      )}
    </>
  )
}

export function EventFields({
  data,
  patch,
  locked = false,
  errors = {},
}: {
  data: { title: string; org: string; note: string }
  patch: (changes: { title?: string; org?: string; note?: string }) => void
  locked?: boolean
  errors?: Record<string, string>
}) {
  const { b } = useApp()
  const orgs = bookingOrganizations(b.me.profile)
  const changed = !!data.org && !orgs.includes(data.org)
  return (
    <div className="stack">
      {locked ? (
        <div className="subcard">
          <strong>{data.title}</strong>
          <p>{data.org}</p>
          <small>После отправки название и организация зафиксированы.</small>
        </div>
      ) : (
        <>
          <TextField
            id="title"
            label="Мероприятие"
            required
            value={data.title}
            onChange={(title) => patch({ title })}
            placeholder="Например, интервью с командой"
            error={errors.title}
          />
          <label className="field">
            Организация мероприятия
            <select
              id="field-org"
              value={changed ? '' : data.org}
              onChange={(e) => patch({ org: e.target.value })}
            >
              <option value="">Выбери организацию</option>
              {orgs.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
            {changed ? (
              <span className="error">Организация в профиле изменилась. Выбери её заново.</span>
            ) : (
              errors.org && <span className="error">{errors.org}</span>
            )}
          </label>
        </>
      )}
      <TextField
        id="note"
        label="Комментарий для куратора"
        rows={3}
        limit={400}
        value={data.note}
        onChange={(note) => patch({ note })}
        placeholder="Необязательно"
        error={errors.note}
      />
    </div>
  )
}

export function ReviewPeriod({
  value,
  choose,
  label = 'Изменить время',
}: {
  value: Period
  choose?: () => void
  label?: string
}) {
  const length = periodLength(value)
  return (
    <div className="time-box">
      <CalendarDays size={23} />
      <div>
        <b>{period(value)}</b>
        {length && <small>Москва · {length}</small>}
      </div>
      {choose && (
        <button type="button" className="textlink" onClick={choose}>
          {label}
        </button>
      )}
    </div>
  )
}

export function ReviewChange({
  original,
  value,
  added,
}: {
  original: Booking
  value: Period
  added: boolean
}) {
  const need =
    local(original.start) !== local(value.start) ||
    local(original.end) !== local(value.end) ||
    added ||
    original.status === 'correction'
  return (
    <div className="subcard stack tight">
      <Tag>Заявка №{original.displayNo}</Tag>
      <small>Было · {period(original)}</small>
      <b>Стало · {period(value)}</b>
      <p>{need ? 'Потребуется новое согласование.' : 'Решение по заявке сохранится.'}</p>
    </div>
  )
}
