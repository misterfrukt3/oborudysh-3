import { useEffect, useId, useState } from 'react'
import type { Dispatch, SetStateAction } from 'react'

// All workspaces are per tab. Service filters should disappear when access does.
const transient = new Map<string, unknown>()
export const clearFilters = () => transient.clear()
export function forgetRouteFilters(route: string) {
  transient.delete('tasks.anchor.' + route)
  for (const key of transient.keys()) if (key.startsWith(route + '.')) transient.delete(key)
}

// A counter starts a fresh queue. Back from a booking keeps the previous filters.
export function openOrderCounter(route: string, go: (route: string) => void) {
  if (route.startsWith('orders/')) forgetRouteFilters(route)
  go(route)
}

export function useFilter<T>(key: string, initial: T): [T, Dispatch<SetStateAction<T>>] {
  const [value, set] = useState<T>(() => (transient.has(key) ? (transient.get(key) as T) : initial))
  useEffect(() => {
    transient.set(key, value)
  }, [value, key])
  return [value, set]
}

export function useInputLimits(report: (message: string) => void) {
  useEffect(() => {
    function reject(event: Event, text: string | null | undefined) {
      const field = event.target
      if (
        !(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) ||
        field.maxLength < 0 ||
        !text ||
        event.defaultPrevented
      )
        return
      const insert =
        field instanceof HTMLTextAreaElement ? text.replace(/\r\n?/g, '\n') : text.replace(/[\r\n]/g, '')
      const length =
        field.value.length - (field.selectionEnd ?? 0) + (field.selectionStart ?? 0) + insert.length
      if (length > field.maxLength && length > field.value.length) {
        event.preventDefault()
        event.stopPropagation()
        const msg =
          'Слишком длинный текст. Максимум ' + field.maxLength + ' символов. Содержимое поля сохранено.'
        report(msg)
        const dialog = field.closest('dialog')
        if (dialog) {
          let alert = dialog.querySelector<HTMLDivElement>('[data-input-alert]')
          if (!alert) {
            alert = document.createElement('div')
            alert.className = 'error'
            alert.dataset.inputAlert = ''
            alert.setAttribute('role', 'alert')
            field.after(alert)
            field.addEventListener('input', () => alert?.remove(), { once: true })
          }
          alert.textContent = msg
        }
      }
    }
    function paste(e: ClipboardEvent) {
      reject(e, e.clipboardData?.getData('text/plain'))
    }
    function input(e: InputEvent) {
      if (e.inputType.startsWith('insert') && !e.isComposing) reject(e, e.data)
    }
    function drop(e: DragEvent) {
      reject(e, e.dataTransfer?.getData('text/plain'))
    }
    document.addEventListener('paste', paste, true)
    document.addEventListener('beforeinput', input, true)
    document.addEventListener('drop', drop, true)
    return () => {
      document.removeEventListener('paste', paste, true)
      document.removeEventListener('beforeinput', input, true)
      document.removeEventListener('drop', drop, true)
    }
  }, [report])
}

export function TextField({
  label,
  value,
  onChange,
  limit = 100,
  rows,
  error,
  placeholder,
  id,
  disabled = false,
  required = false,
  search = false,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  limit?: number
  rows?: number
  error?: string
  placeholder?: string
  id?: string
  disabled?: boolean
  required?: boolean
  search?: boolean
}) {
  const unique = useId()
  const name = id ? 'field-' + id : unique
  const input = {
    id: name,
    disabled,
    maxLength: limit,
    value,
    required,
    placeholder,
    'aria-invalid': !!error || value.length > limit,
    'aria-describedby': name + '-count',
    onChange: (e: { target: { value: string } }) => onChange(e.target.value),
  }
  return (
    <div className="field bounded">
      <div className="row">
        <label htmlFor={name}>{label}</label>
        {!search && (
          <small id={name + '-count'} className={value.length >= limit ? 'near-limit' : ''}>
            {value.length} / {limit}
          </small>
        )}
      </div>
      {rows ? <textarea rows={rows} {...input} /> : <input type={search ? 'search' : 'text'} {...input} />}
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </div>
  )
}

export function ReadMore({ text }: { text: string }) {
  const [expanded, set] = useState(false)
  const [more, setMore] = useState(false)
  const [node, ref] = useState<HTMLParagraphElement | null>(null)
  useEffect(() => {
    if (!node || expanded) return
    const measure = () => setMore(node.scrollHeight > node.clientHeight + 1)
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    measure()
    return () => observer.disconnect()
  }, [node, text, expanded])
  return (
    <div className="text-full">
      <p className={expanded ? '' : 'text-four'} ref={ref}>
        {text}
      </p>
      {(expanded || more) && (
        <button className="textlink" type="button" aria-expanded={expanded} onClick={() => set(!expanded)}>
          {expanded ? 'Свернуть' : 'Показать полностью'}
        </button>
      )}
    </div>
  )
}
