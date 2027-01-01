import { useState } from 'react'
import { day, time, iso, period, type Period, type Plan } from './bookingTypes'
import { MonthGrid, PauseNotice, PeriodInputs, PlanNotices } from './planning'
import { Notice, useApp } from './ui'

export function periodProblem(value: Period) {
  if (!value.start || !value.end) return ''
  const delta = Date.parse(value.end) - Date.parse(value.start)
  if (delta <= 0) return 'Выбери возврат позже выдачи.'
  // The configurable server limit can be lower, never higher.
  if (delta > 90 * 86400000) return 'Срок больше 90 суток. Выбери более короткий срок.'
  return ''
}

export function validGearPeriod(value: Period) {
  return !!(value.start && value.end && !periodProblem(value))
}

export function useGearCalendar(value: Period, change: (v: Partial<Period>) => void) {
  const { b } = useApp()
  const today = day(b.now)
  const [from, pickStart] = useState(!value.start || !!value.end)
  // Keep the focused day, not just its month, when switching calendar scales.
  const focusDay = (v: string) => (v && day(v) >= today ? day(v) : today)
  const [month, move] = useState(() => focusDay(value.start))
  const reset = (v = value) => {
    pickStart(!v.start || !!v.end)
    move(focusDay(v.start))
  }
  const patch = (update: Partial<Period>) => {
    const next = update.start || update.end
    if (
      next &&
      (day(update.start || value.start) !== day(value.start) ||
        day(update.end || value.end) !== day(value.end))
    ) {
      move(focusDay(next))
    }
    if (update.start && !value.end) pickStart(false)
    if (update.end) pickStart(true)
    change(update)
  }
  const pick = (date: string) => {
    move(date)
    if (from || !value.start) {
      change({
        start: iso(date, time(value.start) || '10:00'),
        end: date > day(value.end) ? '' : value.end,
      })
      pickStart(false)
    } else {
      change({ end: iso(date, time(value.end) || '18:00') })
      pickStart(true)
    }
  }
  const grid = {
    from: day(value.start),
    to: day(value.end),
    month,
    move,
    onPick: pick,
    operation: from || !value.start ? ('issue' as const) : ('receive' as const),
  }
  const focusEndpoint = (isStart: boolean) => {
    pickStart(isStart)
    const endpoint = isStart ? value.start : value.end
    if (endpoint) move(focusDay(endpoint))
  }
  return { grid, reset, from, pickStart: focusEndpoint, value, patch }
}

export function GearPeriod({
  calendar,
  plan,
  pending,
  error,
  errors,
  bad,
  empty,
  columns,
  showPause = true,
  children,
}: {
  calendar: ReturnType<typeof useGearCalendar>
  plan?: Plan
  pending: boolean
  error?: string
  errors?: Record<string, string>
  bad: boolean
  empty: boolean
  columns?: boolean
  showPause?: boolean
  children?: React.ReactNode
}) {
  const { grid, from, pickStart, value, patch } = calendar
  const stop = periodProblem(value)
  const complete = value.start && value.end && !stop
  const info = plan?.days?.[grid.from]
  const pause = plan?.pauses?.equipment
  return (
    <div className={columns ? 'cols' : 'stack'} data-range-editor="">
      <section className={columns ? 'panel stack' : 'stack tight'}>
        {showPause && <PauseNotice pause={pause} />}
        <div className="tab-strip">
          <button type="button" aria-pressed={from} onClick={() => pickStart(true)}>
            Выдача
          </button>
          <button
            type="button"
            aria-pressed={!from}
            disabled={!value.start}
            onClick={() => pickStart(false)}
          >
            Возврат
          </button>
        </div>
        <MonthGrid {...grid} days={plan?.days} allowWeek paused={!!pause} />
        <small>
          {pause
            ? 'Показан график выдачи и возврата. Срок можно оставить в корзине.'
            : !complete
              ? 'Выбери начало и конец срока. Без точного времени показываем только график.'
              : empty || info?.state === 'schedule'
                ? 'График выдачи и возврата'
                : 'Доступность для выбранной длительности'}
        </small>
      </section>
      <div className={columns ? 'panel stack' : 'stack'}>
        {complete && <b>{period(value)}</b>}
        <PeriodInputs d={value} days={plan?.days} patch={patch} errors={{ ...plan?.fields, ...errors }} />
        {info && (
          <small>
            Выдача · {info.issue.map(([a, z]) => time(a) + '–' + time(z)).join(', ') || 'закрыта'}
          </small>
        )}
        {stop && <Notice tone="error">{stop}</Notice>}
        {complete && !pending && !error && !pause && <PlanNotices plan={plan} pick={patch} />}
        {complete && pending && !error && !pause ? (
          <Notice>Проверяем доступность…</Notice>
        ) : (
          complete &&
          plan &&
          !pause &&
          !plan.error &&
          !bad &&
          !error && (
            <Notice tone="success">
              {info?.byAgreement
                ? empty
                  ? 'Выбери состав для проверки наличия.'
                  : 'На этот срок техника доступна.'
                : empty
                  ? 'Передача разрешена. Выбери состав.'
                  : 'На этот срок всё доступно'}
            </Notice>
          )
        )}
        {children}
      </div>
    </div>
  )
}
