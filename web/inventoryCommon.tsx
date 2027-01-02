import { useState } from 'react'
import { offerAudience } from './talk-shared'
import type { ReactNode } from 'react'
import { ChevronRight, Paperclip } from 'lucide-react'
import { Button, date, display, Notice, Tag, useApp } from './ui'
import type { PackagePart } from './bookingTypes'

export type Category = {
  id: number
  name: string
  level: string
  position: number
  icon: string
  visible: boolean
  version: number
  fields: string[]
}
export type Model = {
  id: number
  name: string
  full: string
  brand: string
  category: string
  categoryId: number
  kind: string
  level: string
  description: string
  photo: string
  contents: string
  packageParts: PackagePart[]
  tags: string[]
  search: string
  specs: Record<string, string>
  mount: string
  battery: string
  lensIncluded: boolean
  batteryIncluded: boolean
  numbered: boolean
  guide: string
  guideUrl: string
  total: number
  available: number
  limit: number
  accounted: number
  issued: number
  ready: number
  version: number
  visible: boolean
  published: boolean
  archived: boolean
  closed: boolean
  hidden: boolean
  identifiers: string
  attention: number
}
export type Block = {
  id: number
  model: number | null
  category: number | null
  starts: string
  until: string | null
  hidden: boolean
  reason: string
  name: string
}
export type Unit = {
  id: number
  number: number
  state: string
  inventory: string
  serial: string
  place: string
  booking: number | null
  displayNo: number | null
  due: string | null
  readyAt: string | null
  missing: boolean
}
export type EventItem = {
  event: string
  actor: string
  at: string
  number?: number
  booking?: number | null
  displayNo?: number | null
  previousDisplayNo?: number | null
  note: string
  photo?: string
  detail: {
    diff?: Record<string, [unknown, unknown]>
    pinned?: string
    contents?: string
    pinnedPhoto?: string
    previous?: number
    condition?: string
    left?: string
  }
}
export type Booking = {
  id: number
  displayNo: number
  title: string
  name: string
  starts: string
  ends: string
  author: number
  shortage?: boolean
}
export type Base = { categories: Category[]; blocks: Block[] }
export type ListData = Base & { models: Model[]; maintenance: string }
export type ModelData = Base & { model: Model; units: Unit[]; bookings: Booking[]; history: EventItem[] }
export type Close = { close: () => void }
export const levels: Record<string, string> = {
  'СО/ССФ': 'ССФ',
  Стажёр: 'Стажёр',
  Активист: 'Активист',
  special: 'Главы и администраторы',
  senior: 'Администраторы',
}
export const states: Record<string, string> = {
  ready: 'Готов',
  fault: 'Неисправен',
  repair: 'На ремонте',
  retired: 'Списан',
}
export const icons: Record<string, string> = {
  camera: 'Камера',
  lens: 'Объектив',
  battery: 'Аккумулятор',
  audio: 'Звук',
  light: 'Свет',
  stand: 'Стойка',
  other: 'Принадлежности',
}
export function art(icon: string) {
  return '/art/equipment-' + icon + '.svg'
}
export function matches(source: string, q: string) {
  const clean = (s: string) =>
    s
      .toLowerCase()
      .replace(/ё/g, 'е')
      .replace(/[^\p{L}\p{N}]+/gu, '')
  const hay = clean(source)
  return q
    .trim()
    .split(/\s+/)
    .every((t) => hay.includes(clean(t)))
}
export function flag(m: Model) {
  return m.archived
    ? 'В архиве'
    : !m.published
      ? 'Черновик'
      : !m.visible || m.hidden
        ? 'Скрыта'
        : m.closed
          ? 'Выдача закрыта'
          : !m.ready
            ? 'Нет исправных'
            : !m.available
              ? 'Всё занято'
              : 'В рентале'
}
export function Pick({
  label,
  options,
  value,
  onChange,
}: {
  label: ReactNode
  options: Record<string, string>
  value: string | number
  onChange: (s: string) => void
}) {
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {Object.entries(options).map(([v, s]) => (
          <option key={v} value={v}>
            {s}
          </option>
        ))}
      </select>
    </label>
  )
}
export function Num({
  label,
  value,
  onChange,
  max = 6,
  required = false,
}: {
  label: string
  value: string
  onChange: (s: string) => void
  max?: number
  required?: boolean
}) {
  return (
    <label className="field">
      {label}
      <input
        required={required}
        inputMode="numeric"
        pattern="[0-9]+"
        type="text"
        maxLength={max}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}
export function Toggle({
  label,
  checked,
  onChange,
}: {
  label: ReactNode
  checked: boolean
  onChange: (v: boolean) => void
}) {
  return (
    <label className="inv-toggle">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  )
}
export function Moscow({
  label,
  value,
  onChange,
  required = false,
}: {
  label: string
  value: string
  onChange: (s: string) => void
  required?: boolean
}) {
  return (
    <label className="field">
      {label} по Москве
      <input
        type="datetime-local"
        value={value}
        required={required}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}
export const at = (s: string) => (s ? s + ':00+03:00' : null)
export const list = (s: string) =>
  s
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
export function useSave(close: () => void) {
  const { send, busy } = useApp()
  const [error, setError] = useState('')
  const save = async (path: string, data: object, message: string, method: 'POST' | 'PUT' = 'POST') => {
    setError('')
    const result = await send('/stock/' + path, data, {
      method,
      message,
      onError: (e) => setError(e.message),
    })
    if (result) close()
    return result
  }
  return { save, busy, error, setError }
}
export function Actions({
  error,
  label,
  disabled = false,
}: {
  error?: string
  label: string
  disabled?: boolean
}) {
  const { busy } = useApp()
  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      <Button type="submit" disabled={busy || disabled}>
        {busy ? 'Сохраняем…' : label}
      </Button>
    </>
  )
}
export async function fileData(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('Не удалось прочитать файл.'))
    reader.onload = () => resolve(String(reader.result))
    reader.readAsDataURL(file)
  })
}
export function Picture({
  value,
  onChange,
  label = 'Фото',
}: {
  value: string
  onChange: (s: string) => void
  label?: string
}) {
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  const select = async (f?: File) => {
    if (!f) return
    setErr('')
    setLoading(true)
    try {
      if (!['image/jpeg', 'image/webp', 'image/png'].includes(f.type) || f.size > 16 * 1024 * 1024)
        throw new Error('Выбери JPEG, PNG или WebP до 16 МБ.')
      const image = await createImageBitmap(f)
      try {
        for (const size of [960, 720, 540, 360, 240]) {
          const canvas = document.createElement('canvas'),
            k = Math.min(1, size / Math.max(image.width, image.height))
          canvas.width = Math.max(1, Math.round(image.width * k))
          canvas.height = Math.max(1, Math.round(image.height * k))
          const context = canvas.getContext('2d')
          if (!context) throw new Error('Не удалось открыть фото.')
          context.drawImage(image, 0, 0, canvas.width, canvas.height)
          const encoded = canvas.toDataURL('image/jpeg', 0.78)
          if (encoded.length < 108000) {
            onChange(encoded)
            return
          }
        }
        throw new Error('Выбери фото меньшего размера.')
      } finally {
        image.close()
      }
    } catch (e) {
      setErr(e instanceof Error && !(e instanceof DOMException) ? e.message : 'Не удалось открыть фото.')
    } finally {
      setLoading(false)
    }
  }
  return (
    <div className="inv-picture">
      {value && <img src={value} alt={label} />}
      <label className="inv-file">
        <Paperclip size={17} />
        {loading ? 'Готовим фото…' : label}
        <input
          type="file"
          accept="image/png,image/jpeg,image/webp"
          disabled={loading}
          onChange={(e) => {
            void select(e.target.files?.[0])
            e.target.value = ''
          }}
        />
      </label>
      {value && (
        <Button kind="plain" onClick={() => onChange('')}>
          Убрать
        </Button>
      )}
      {err && <Notice tone="error">{err}</Notice>}
    </div>
  )
}
export function Impact({ rows }: { rows: Booking[] }) {
  const { go, b } = useApp()
  return (
    <section className="inv-stack">
      <h3>Затронутые брони · {rows.length}</h3>
      {b.rights.senior &&
        rows.length > 0 &&
        Array.from({ length: Math.ceil(rows.length / 500) }, (_, i) => (
          <Button
            key={i}
            kind="secondary"
            onClick={() => {
              offerAudience(
                rows.slice(i * 500, (i + 1) * 500).map((r) => r.id),
                b.me.id,
              )
              go('broadcasts')
            }}
          >
            Подготовить рассылку авторам{rows.length > 500 ? ' · часть ' + (i + 1) : ''}
          </Button>
        ))}
      {!rows.length && <p className="muted">Действующих броней на этот срок нет.</p>}
      {rows.map((x) => (
        <button type="button" className="inv-link" key={x.id} onClick={() => go('booking/' + x.id)}>
          <span>
            <b>
              Техника №{x.displayNo} · {x.title}
            </b>
            <small>
              {x.name} · {date(x.starts)} — {date(x.ends)}
            </small>
            {x.shortage !== undefined && (
              <Tag tone={x.shortage ? 'negative' : 'good'}>
                {x.shortage ? 'Не хватит техники' : 'Без дефицита'}
              </Tag>
            )}
          </span>
          <ChevronRight size={18} />
        </button>
      ))}
    </section>
  )
}
const fields: Record<string, string> = {
  model_id: 'Модель',
  place: 'Место',
  number: 'Наклейка',
  serial: 'Серийный номер',
  inventory: 'Инвентарный номер',
  state: 'Состояние',
  cost: 'Стоимость',
  contents: 'Комплект',
  packageParts: 'Неделимый комплект',
  purchased: 'Покупка',
  warranty: 'Гарантия',
  missing: 'Отсутствует',
  pinned: 'Закреплено',
  name: 'Название',
  full: 'Полное название',
  category_id: 'Категория',
  brand: 'Производитель',
  description: 'Описание',
  level: 'Доступ',
  rental_limit: 'Лимит',
  published: 'Опубликовано',
  photo: 'Фото',
  tags: 'Синонимы',
  kind: 'Тип',
  specs: 'Характеристики',
  guide: 'Памятка',
  guide_url: 'Ссылка',
  mount: 'Байонет',
  battery: 'Аккумулятор',
  numbered: 'Наклейки',
  lens_included: 'Объектив в комплекте',
  battery_included: 'Аккумулятор в комплекте',
}
export function Delta({ diff }: { diff?: Record<string, [unknown, unknown]> }) {
  if (!diff) return null
  const show = (v: unknown) =>
    typeof v === 'string' && Object.hasOwn(states, v) ? states[v] : v === 0 ? '0' : display(v)
  return (
    <>
      {Object.entries(diff).map(([k, [a, b]]) => (
        <small key={k}>
          {fields[k] || k} · {show(a)} → {show(b)}
        </small>
      ))}
    </>
  )
}
export function History({ events }: { events: EventItem[] }) {
  const { go } = useApp()
  return (
    <div className="inv-history">
      {events.map((item, i) => (
        <article key={i}>
          <small>
            {date(item.at, true)} · {item.actor}
          </small>
          <b>
            {item.event}
            {item.number ? ' · №' + item.number : ''}
          </b>
          {item.note && <p>{item.note}</p>}
          <Delta diff={item.detail.diff} />
          {item.detail.contents && <p>В комплекте · {item.detail.contents}</p>}
          {item.detail.pinned && <p>{item.detail.pinned}</p>}
          {item.detail.left && <p>Оставили в рубке · {item.detail.left}</p>}
          {item.detail.condition && <p>Состояние при выдаче · {item.detail.condition}</p>}
          {(item.photo || item.detail.pinnedPhoto) && (
            <img className="inv-shot" alt="Фото состояния" src={item.photo || item.detail.pinnedPhoto} />
          )}
          {item.booking && (
            <Button kind="plain" onClick={() => go('booking/' + item.booking)}>
              Техника №{item.displayNo}
            </Button>
          )}
          {item.detail.previous && (
            <Button kind="plain" onClick={() => go('booking/' + item.detail.previous)}>
              Прежняя бронь · Техника №{item.previousDisplayNo}
            </Button>
          )}
        </article>
      ))}
    </div>
  )
}
