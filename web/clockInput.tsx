import { useId, useState } from 'react'
import { day, iso, period, time, type Period } from './bookingTypes'
import './clockInput.css'

const digits = (n: number) => String(n).padStart(2, '0')
const clock = (minutes: number) => digits(Math.floor(minutes / 60)) + ':' + digits(minutes % 60)

// Colon is optional on paste and on the number pad. An explicit "14:7"
// remains incomplete rather than becoming 14:07 or silently rounding.
export function parseClock(text: string): { value: string; error: string } {
  const match = /^(\d{1,2}):?(\d{2})$/.exec(text)
  if (!match) {
    const hint = /^\d{1,2}:\d?$/.test(text)
      ? 'Допиши минуты двумя цифрами.'
      : 'Введи время, например 09:30 или 1435.'
    return { value: '', error: text ? hint : '' }
  }
  const h = Number(match[1]),
    m = Number(match[2])
  if (h > 23 || m > 59)
    return {
      value: '',
      error: h > 23 ? 'Часы должны быть от 00 до 23.' : 'Минуты должны быть от 00 до 59.',
    }
  return { value: clock(h * 60 + m), error: '' }
}

type InputProps = {
  value: string
  change: (s: string) => void
  label: string
  id?: string
  required?: boolean
  error?: string
}

export function ClockInput({ value, change, label, id, error, required = false }: InputProps) {
  const unique = useId()
  const [checked, check] = useState(false)
  const parsed = parseClock(value)
  const message = (checked && (required && !value ? 'Укажи время.' : parsed.error)) || error
  const hintId = 'clock-error-' + (id || unique)
  return (
    <div className={id ? 'clock-input' : 'clock-input field'}>
      {!id && <label htmlFor={unique}>{label}</label>}
      <input
        id={unique}
        required={required}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        maxLength={5}
        placeholder="ЧЧ:ММ"
        aria-label={id ? 'Время · ' + label : label}
        aria-invalid={!!message}
        aria-describedby={message ? hintId : undefined}
        value={value}
        onFocus={(e) => e.currentTarget.select()}
        onChange={(e) => {
          check(false)
          const action = (e.nativeEvent as InputEvent).inputType || ''
          let next = e.target.value
          if (/^\d{2}::$/.test(next)) next = next.slice(0, -1)
          if (
            !action.startsWith('delete') &&
            /^\d{2}$/.test(next) &&
            Number(next) <= 23 &&
            value.length < 3
          )
            next += ':'
          if (/^\d{4}$/.test(next)) next = next.slice(0, 2) + ':' + next.slice(2)
          change(next)
        }}
        onBlur={() => {
          check(true)
          if (parsed.value && parsed.value !== value) change(parsed.value)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            if (!e.repeat) e.currentTarget.blur()
          }
        }}
      />
      {message && (
        <small id={hintId} role="alert" className="error">
          {message}
        </small>
      )}
    </div>
  )
}

export type ClockWindow = [number, number]
export function minute(s: string) {
  const [h, m] = time(s).split(':').map(Number)
  return h * 60 + m
}

// Windows are inclusive and already account for staff permissions or studio breaks.
export function QuickTime({
  windows,
  step,
  label,
  choose,
}: {
  windows?: ClockWindow[]
  step: number
  label: string
  choose: (clock: string) => void
}) {
  const [expanded, set] = useState(false)
  const times = new Set<number>()
  const stride = Number.isInteger(step) && step > 0 ? step : 30
  if (expanded) {
    for (const [a, z] of windows ?? [[0, 1439]]) {
      if (a > z || !Number.isInteger(a) || !Number.isInteger(z)) continue
      times.add(a)
      for (let t = Math.ceil(a / stride) * stride; t <= z; t += stride) times.add(t)
      if (windows) times.add(z)
    }
  }
  return (
    <details className="quick-time" open={expanded} onToggle={(e) => set(e.currentTarget.open)}>
      <summary>Выбрать время</summary>
      {expanded &&
        (!times.size ? (
          <small>Подходящих вариантов нет. Проверь дату и время.</small>
        ) : (
          <select
            aria-label={'Варианты · ' + label}
            value=""
            onChange={(e) => {
              if (!e.target.value) return
              const summary = e.currentTarget.closest('details')?.querySelector('summary')
              choose(e.target.value)
              set(false)
              summary?.focus()
            }}
          >
            <option value="">Время</option>
            {[...times]
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={clock(n)}>
                  {clock(n)}
                </option>
              ))}
          </select>
        ))}
    </details>
  )
}

export function Durations({
  value,
  set,
  free,
  minimum = 1,
  sameDay = false,
}: {
  value: Period
  set: (end: string) => void
  free?: Period[]
  minimum?: number
  sameDay?: boolean
}) {
  const start = Date.parse(value.start)
  if (!Number.isFinite(start)) return null
  const selected = (Date.parse(value.end) - start) / 60000
  const range = free?.find((r) => Date.parse(r.start) <= start && Date.parse(r.end) > start)
  const minutes = [
    ...new Set([...(sameDay ? [minimum] : []), 30, 60, 120, ...(sameDay ? [] : [240, 1440])]),
  ].sort((a, b) => a - b)
  return (
    <div className="clock-duration stack tight">
      <b>Длительность от начала</b>
      <div className="chips">
        {minutes
          .filter((v) => v >= minimum)
          .map((v) => {
            const target = new Date(start + v * 60000).toISOString()
            const disabled =
              (sameDay && day(target) !== day(value.start)) ||
              (!!free && (!range || Date.parse(range.end) < Date.parse(target)))
            return (
              <button
                type="button"
                key={v}
                disabled={disabled}
                aria-pressed={selected === v}
                onClick={() => set(iso(day(target), time(target)))}
              >
                {v === 1440 ? 'Сутки' : v % 60 === 0 ? v / 60 + ' ч' : v + ' мин'}
              </button>
            )
          })}
      </div>
      {selected > 0 && (
        <small>
          {period(value)} · мск · {Math.floor(selected / 60) > 0 && Math.floor(selected / 60) + ' ч '}
          {selected % 60 > 0 && (selected % 60) + ' мин'}
        </small>
      )}
    </div>
  )
}
