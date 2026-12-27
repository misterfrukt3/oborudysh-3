import { useId, useLayoutEffect, useRef, useState } from 'react'

const display = (iso: string) => iso.split('-').reverse().join('.')

// Work with civil dates, never midnight in the browser's own time zone.
function parseDay(raw: string, minimum: string) {
  const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(raw)
  if (!match) return { iso: '', error: raw ? 'Введи дату в формате ДД.ММ.ГГГГ.' : '' }
  const [, d, m, y] = match
  const iso = [y, m, d].join('-')
  const date = new Date(Date.UTC(+y, +m - 1, +d))
  if (date.getUTCDate() !== +d || date.getUTCMonth() !== +m - 1 || date.getUTCFullYear() !== +y)
    return { iso: '', error: 'Такой даты нет. Проверь день и месяц.' }
  if (iso < minimum) return { iso: '', error: 'Эта дата уже прошла по Москве.' }
  if (+y > 2099) return { iso: '', error: 'Выбери дату не позднее 31.12.2099.' }
  return { iso, error: '' }
}

export function DateInput({
  value,
  label,
  minimum,
  change,
}: {
  value: string
  label: string
  minimum: string
  change: (iso: string) => void
}) {
  const hint = useId()
  const [text, show] = useState(display(value))
  const [touched, check] = useState(false)
  const [rejected, reject] = useState('')
  const reported = useRef<string | undefined>(undefined)
  useLayoutEffect(() => {
    if (reported.current !== value) {
      show(display(value))
      check(false)
      reject('')
    }
    reported.current = undefined
  }, [value])
  const parsed = parseDay(text, minimum)
  const error = rejected || ((touched || text.length === 10) && parsed.error)
  function edit(raw: string) {
    if (raw.length > 10 || raw.replace(/\D/g, '').length > 8) {
      reject('Для даты нужно восемь цифр. Значение сохранено.')
      return
    }
    const iso = /^\d{4}-\d{2}-\d{2}$/.test(raw)
    if (!iso && !/^[\d.]*$/.test(raw)) {
      reject('Используй ДД.ММ.ГГГГ, восемь цифр или ГГГГ-ММ-ДД.')
      return
    }
    const numbers = raw.replace(/\D/g, '')
    const formatted = iso
      ? display(raw)
      : [numbers.slice(0, 2), numbers.slice(2, 4), numbers.slice(4)].filter(Boolean).join('.')
    const next = parseDay(formatted, minimum)
    show(formatted)
    check(false)
    reject('')
    if (next.iso !== value) {
      reported.current = next.iso
      change(next.iso)
    }
  }
  return (
    <div className="date-input">
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        maxLength={10}
        placeholder="ДД.ММ.ГГГГ"
        aria-label={'Дата · ' + label}
        value={text}
        aria-invalid={!!error}
        aria-describedby={error ? hint : undefined}
        onFocus={(e) => e.currentTarget.select()}
        onChange={(e) => edit(e.target.value)}
        onPaste={(e) => {
          e.preventDefault()
          const { value, selectionStart, selectionEnd } = e.currentTarget
          const data = e.clipboardData.getData('text')
          const whole = /^\d{4}-\d{2}-\d{2}$|^\d{8}$|^\d{2}\.\d{2}\.\d{4}$/.test(data)
          edit(
            whole
              ? data
              : value.slice(0, selectionStart ?? 0) + data + value.slice(selectionEnd ?? value.length),
          )
        }}
        onBlur={() => check(true)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            e.currentTarget.blur()
          }
        }}
      />
      {error && (
        <small className="error" role="alert" id={hint}>
          {error}
        </small>
      )}
    </div>
  )
}
