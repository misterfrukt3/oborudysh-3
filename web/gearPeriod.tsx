import { useState } from 'react'
import { addDay, caption, day, time, iso, period, type Period, type Plan } from './bookingTypes'
import { MonthGrid, PauseNotice, PeriodInputs, PlanNotices } from './planning'
import { Notice, useApp } from './ui'
import { Check, ChevronRight } from 'lucide-react'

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

// Stock changes and staffed pickup hours are independent. Never turn a gap in
// either data set into a proposed time, or infer a return time from stock alone.
function pickupStock(date: string, plan: Plan | undefined) {
  const hours = plan?.days?.[date]?.issue
  if (!plan?.timeline?.length || !hours) return
  const first = Math.max(Date.parse(iso(date, '00:00')), Date.parse(plan.now))
  const last = Date.parse(iso(addDay(date, 1), '00:00'))
  const slots: { start: number; end: number; count: number }[] = []
  for (const [a, z] of hours) {
    let cursor = Math.max(first, Date.parse(a))
    const until = Math.min(last, Date.parse(z))
    if (!Number.isFinite(cursor) || !Number.isFinite(until)) return
    if (cursor >= until) continue
    for (const row of plan.timeline) {
      const start = Date.parse(row.start)
      const end = Math.min(until, Date.parse(row.end))
      if (end <= cursor) continue
      if (
        !Number.isFinite(start) ||
        !Number.isFinite(end) ||
        start > cursor ||
        !Number.isSafeInteger(row.available) ||
        row.available < 0
      )
        return
      const previous = slots.at(-1)
      if (previous?.end === cursor && previous.count === row.available) previous.end = end
      else slots.push({ start: cursor, end, count: row.available })
      cursor = end
      if (cursor === until) break
    }
    if (cursor !== until) return
  }
  return slots.flatMap((row) => {
    const start = Math.ceil(row.start / 60000) * 60000
    const end = Math.floor(row.end / 60000) * 60000
    if (end <= start) return []
    const label =
      time(new Date(start).toISOString()) +
      '–' +
      (end === last ? '24:00' : time(new Date(end).toISOString()))
    return [{ label, count: row.count }]
  })
}

export function ModelHours({
  date,
  plan,
  needed,
  total,
  choose,
}: {
  date: string
  plan?: Plan
  needed: number
  total: number
  choose: () => void
}) {
  const [picked, select] = useState('')
  const slots = pickupStock(date, plan)
  const ready = slots?.some(({ label, count }) => label === picked && count >= needed)
  return (
    <section className="gear-hours stack tight" aria-live="polite">
      <div className="row">
        <b>Выдача · {caption(date)}</b>
        <small>МСК</small>
      </div>
      {!slots || slots.some((row) => row.count > total) ? (
        <small>Проверим наличие по выбранному сроку.</small>
      ) : !slots.length ? (
        <small>На этот день больше нет часов выдачи по графику.</small>
      ) : (
        <>
          {slots.map(({ label, count }) => {
            const canPick = count >= needed
            const selected = canPick && picked === label
            return (
              <button
                type="button"
                className="gear-window"
                key={label}
                disabled={!canPick}
                aria-pressed={selected}
                onClick={() => select(selected ? '' : label)}
              >
                <b>{label}</b>
                <span>
                  {!count ? 'Занято' : (canPick ? 'Свободно ' : 'Есть ') + count + ' из ' + total}
                </span>
                <Check size={18} aria-hidden="true" />
              </button>
            )
          })}
          <small>
            {needed > 1 ? 'Нужно ' + needed + ' шт. ' : ''}Наличие на весь срок проверим с учётом возврата.
          </small>
          {ready && (
            <button type="button" className="gear-confirm-window" onClick={choose}>
              Указать срок
              <ChevronRight size={17} />
            </button>
          )}
        </>
      )}
    </section>
  )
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
  weekFirst = false,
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
  weekFirst?: boolean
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
        <MonthGrid {...grid} days={plan?.days} allowWeek weekFirst={weekFirst} paused={!!pause} />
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
