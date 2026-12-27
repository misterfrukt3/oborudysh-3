import { useState } from 'react'

export function ClockInput({
  label,
  value,
  change,
  id,
  required,
  disabled,
  className = '',
}: {
  label: string
  value: string
  change: (v: string) => void
  id?: string
  required?: boolean
  disabled?: boolean
  className?: string
}) {
  const valid = /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)
  const [blur, set] = useState(false)
  return (
    <label className={'field ' + className}>
      {label}
      <input
        id={id}
        disabled={disabled}
        required={required}
        pattern="([01][0-9]|2[0-3]):[0-5][0-9]"
        inputMode="numeric"
        autoComplete="off"
        maxLength={5}
        aria-label={label}
        placeholder="чч:мм"
        value={value}
        aria-invalid={Boolean(value && !valid && blur)}
        onBlur={() => set(true)}
        onFocus={() => set(false)}
        onChange={(e) => {
          const digits = e.currentTarget.value.replace(/\D/g, '').slice(0, 4)
          if (digits.length === 2 && value.endsWith(':') && e.currentTarget.value.length === 2) {
            change(digits)
            return
          }
          change(digits.length < 2 ? digits : digits.slice(0, 2) + ':' + digits.slice(2))
        }}
      />
      {value && !valid && blur && <small className="error">Введи время от 00:00 до 23:59.</small>}
    </label>
  )
}
