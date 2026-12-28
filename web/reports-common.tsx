import { tabStorage } from './tabStorage'
import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Download } from 'lucide-react'
import { Button, Notice, PageTitle, useApp } from './ui'
import { asError, read } from './api'

export type Config<T> = { version: number; data: T; defaults: T }
export const sections = {
  issue: 'Выдача техники',
  return: 'Возврат техники',
  check: 'Проверка сдачи',
  open: 'Открытие студии',
  receive: 'Приём студии',
  other: 'Другие назначения',
  decide: 'Требуют решения',
}
export const events = {
  assign: 'Назначение или передача',
  change: 'Изменения',
  cancel: 'Отмена',
  review: 'Повторное согласование',
  photo: 'Получены фотографии',
  delay: 'Задержка',
}
export type Scheduled = {
  morning: boolean
  morningTime: string
  evening: boolean
  eveningTime: string
  empty: boolean
}
export const day = (t: string) => new Date(new Date(t).valueOf() + 10800000).toISOString().slice(0, 10)
export const dayText = (d: string) => d.split('-').reverse().join('.')
export const toggle = <T,>(set: T[], v: T) => (set.includes(v) ? set.filter((x) => x !== v) : [...set, v])

export function useSelection<T>(field: string, initial: T) {
  const { b } = useApp()
  const id = 'ob3.rp.' + b.me.id + '.' + field
  const [value, setValue] = useState<T>(() => {
    try {
      return JSON.parse(tabStorage.getItem(id) || 'null') ?? initial
    } catch {
      return initial
    }
  })
  const set = (v: T) => {
    setValue(v)
    try {
      tabStorage.setItem(id, JSON.stringify(v))
    } catch {
      /* Optional in restricted WebViews. */
    }
  }
  return [value, set] as const
}
export function Screen({
  title,
  children,
  wide = false,
  actions,
}: {
  title: string
  children: ReactNode
  wide?: boolean
  actions?: ReactNode
}) {
  return (
    <div className={'rp stack ' + (wide ? 'wide' : 'narrow')}>
      <PageTitle title={title} back>
        {actions}
      </PageTitle>
      {children}
    </div>
  )
}
export function Restore({ name, children }: { name: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const { b } = useApp()
  useLayoutEffect(() => {
    const work = ref.current?.closest('.work')
    if (!work) return
    const key = 'ob3.rp.position.' + b.me.id + '.' + name
    const remember = () => {
      try {
        tabStorage.setItem(key, String(work.scrollTop))
      } catch {
        /* Optional */
      }
    }
    try {
      work.scrollTop = Number(tabStorage.getItem(key)) || 0
    } catch {
      /* Optional */
    }
    work.addEventListener('scroll', remember)
    return () => work.removeEventListener('scroll', remember)
  }, [name, b.me.id])
  return (
    <div ref={ref} className="stack">
      {children}
    </div>
  )
}
export function Choices({
  label,
  options,
  value,
  change,
}: {
  label: string
  options: Record<string, string>
  value: string
  change: (k: string) => void
}) {
  return (
    <div className="chips" role="group" aria-label={label}>
      {Object.entries(options).map(([k, v]) => (
        <button type="button" key={k} aria-pressed={k === value} onClick={() => change(k)}>
          {v}
        </button>
      ))}
    </div>
  )
}
export function Check({
  label,
  value,
  change,
}: {
  label: string
  value: boolean
  change: (v: boolean) => void
}) {
  return (
    <label className="check">
      <input type="checkbox" checked={value} onChange={(e) => change(e.target.checked)} />
      {label}
    </label>
  )
}
export function Select({
  label,
  options,
  value,
  change,
}: {
  label: string
  options: Record<string, string>
  value: string
  change: (k: string) => void
}) {
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => change(e.target.value)}>
        {Object.entries(options).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </select>
    </label>
  )
}
export function Time({
  label,
  value,
  change,
}: {
  label: string
  value: string
  change: (k: string) => void
}) {
  return (
    <label className="field">
      {label}
      <input type="time" required step={60} value={value} onChange={(e) => change(e.target.value)} />
    </label>
  )
}
export function Schedule({
  config: x,
  edit,
  channel = false,
}: {
  config: Scheduled
  edit: (v: Partial<Scheduled>) => void
  channel?: boolean
}) {
  return (
    <>
      <div className="rp-grid">
        {(['morning', 'evening'] as const).map((slot) => (
          <div key={slot} className="subcard stack compact">
            <Check
              label={slot === 'morning' ? 'Утром на сегодня' : 'Вечером на завтра'}
              value={x[slot]}
              change={(v) => edit({ [slot]: v })}
            />
            <Time
              label={slot === 'morning' ? 'Утро, мск' : 'Вечер, мск'}
              value={x[(slot + 'Time') as 'eveningTime' | 'morningTime']}
              change={(v) => edit({ [slot + 'Time']: v })}
            />
          </div>
        ))}
      </div>
      <Check
        value={x.empty}
        change={(empty) => edit({ empty })}
        label={
          channel
            ? 'Публиковать сообщение и в дни без задач'
            : 'Писать, если в выбранных разделах нет задач'
        }
      />
    </>
  )
}
export function DownloadBook({ path, label = 'Скачать Excel' }: { path: string; label?: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const load = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const { file } = await read<{ file: string }>(path)
      const url = URL.createObjectURL(
        new Blob([Uint8Array.from(atob(file), (x) => x.charCodeAt(0))], {
          type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        }),
      )
      const a = document.createElement('a')
      a.href = url
      a.download = 'Оборудыш-' + (path.includes('scores') ? 'баллы' : 'отчёт') + '.xlsx'
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 2000)
    } catch (e) {
      setError(asError(e).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button kind="secondary" disabled={busy} onClick={load}>
        <Download size={18} />
        {busy ? 'Готовим файл…' : label}
      </Button>
      {error && <Notice tone="error">{error}</Notice>}
    </>
  )
}
export function openTeamDigest(uid: number) {
  try {
    tabStorage.setItem('ob3.rp.' + uid + '.tab', JSON.stringify('team'))
  } catch {
    /* Optional */
  }
}
export const hex = (value: string) =>
  Array.from(new TextEncoder().encode(value), (x) => x.toString(16).padStart(2, '0')).join('') || '-'
