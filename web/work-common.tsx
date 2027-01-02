import { tabStorage } from './tabStorage'
import { useEffect, useState } from 'react'
import { Package } from 'lucide-react'
import type { Kind } from './bookingTypes'
import { cameraMarks } from './own'
import { useApp } from './ui'

export type Entry = { id: number; name: string }
export type Piece = {
  unit: number
  model: number
  number: number | null
  name: string
  issued: string
  guide: string
  guideUrl: string
  contents: string
  pinned: string
  left: string
  condition: string
  pinnedPhoto: string
  photos: number[]
}
export type Unit = {
  id: number
  model_id: number
  number: number
  place: string
  contents: string
  pinned: string
  pinnedPhoto: string
}
type Gear = {
  id: number
  name: string
  kind: string
  mount: string
  battery: string
  lensIncluded: boolean
  batteryIncluded: boolean
}
export type Model = Entry &
  Gear & {
    photo: string
    category: string
    numbered: boolean
    available: number
    allowed: boolean
    reason: string
    units: Unit[]
  }
export type Case = {
  id: number
  kind: string
  title: string
  item: string
  booking: number
  bookingKind: Kind
  displayNo: number
  resolved: string | null
  at: string
  status: string
  result: string
  effect: string | null
  feature: string | null
  complete?: boolean
}
export type CaseDetail = Case & {
  version: number
  revision: number
  owner: string
  reporter: string
  curator: string
  description: string
  location?: string
  related?: number
  otherNumber?: number
  unit?: number
  model?: number
  photos: { id: number; booking: number }[]
  decisions: { reason: string; at: string; actor: string; verdict: string }[]
  visits: { id: number; kind: Kind; displayNo: number; issued: string; received?: string }[]
  affected: { id: number; kind: Kind; displayNo: number; title: string; start: string }[]
}
export type Blocker = {
  booking: number
  displayNo: number
  model: number
  name: string
  number: number
  owner: string
  end: string
  eta?: string
  submitted?: string
  estimated: boolean
  ready: string
}
export type Place = { place: string; instruction: string }
export type Config = { places: Place[]; maximum: number; version: number; retentionMonths: number }
export type Log = {
  id: number
  event: string
  at: string
  actor: string
  photos: number[]
  tag: string
  photosExpired: boolean
  note?: string
  summary: string
}
type Proposal = (Gear & { photo: string; quantity: number })[]
export type Card = {
  number: number
  displayNo: number
  version: number
  kind: Kind
  title: string
  start: string
  end: string
  now: string
  status: string
  holder: string
  openerName: string
  responsible: string
  owner: boolean
  admin: boolean
  senior: boolean
  actions: string[]
  hints: Record<string, string>
  originalStudioClosed: boolean
  previousStudio?: { number: number; displayNo: number }
  items?: Record<string, number>
  held: Piece[]
  limit: number
  staged: Record<string, number[]>
  permit?: (Place & { until: string; at: string }) | null
  places?: Place[]
  submitted?: string
  submittedPhotos?: number[]
  submissionNote?: string
  received?: string
  needs: string[]
  own: string[]
  ownReview?: string[]
  features?: string[]
  team?: Entry[]
  opener?: number
  models?: Model[]
  assembly?: {
    place: string
    lines: { model: number; name: string; quantity: number; missing: number }[]
  }[]
  blockers?: Blocker[]
  mismatches: { name: string; expected: number; presented: number }[]
  toReturn: { items: string; reason: string }[]
  reviewPending: boolean
  reviews: Log[]
  issues: Case[]
  handovers: (Entry & { number: number })[]
  proposal?: { before: Proposal; after: Proposal }
  log: Log[]
}
export type Send = (action: string, data?: Record<string, unknown>, message?: string) => Promise<boolean>
export type Props = { card: Card; save: Send }
export const label = (p: Piece) => p.name + (p.number ? ' №' + p.number : '')
export function PieceImage({ src }: { src?: string }) {
  const [unavailable, setUnavailable] = useState('')
  return (
    <span className="wk-piece-image" aria-hidden="true">
      {src && src !== unavailable ? (
        <img src={src} alt="" onError={() => setUnavailable(src)} />
      ) : (
        <Package size={20} />
      )}
    </span>
  )
}
export const moment = (time: string) => new Date(Date.parse(time) + 10800000).toISOString().slice(0, 16)
export const serverTime = (time: string) => time + ':00+03:00'

export function useDraft<T>(card: Card, slot: string, initial: T) {
  const { b } = useApp()
  const key = ['work', b.me.id, card.number, card.version, slot].join('.')
  const [value, setValue] = useState<T>(() => {
    try {
      const v = tabStorage.getItem(key)
      return v ? (JSON.parse(v) as T) : initial
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      tabStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* Ввод остаётся в памяти вкладки. */
    }
  }, [key, value])
  const discard = () => {
    try {
      tabStorage.removeItem(key)
    } catch {
      /* Если хранилище недоступно, ввод существует только до закрытия формы. */
    }
  }
  return [value, setValue, discard] as const
}
export function Note({
  value,
  onChange,
  label = 'Комментарий',
  limit = 500,
  placeholder = 'Необязательно',
}: {
  value: string
  onChange: (s: string) => void
  label?: string
  limit?: number
  placeholder?: string
}) {
  return (
    <label className="field">
      {label}
      <textarea
        rows={2}
        placeholder={placeholder}
        maxLength={limit}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <small className="wk-count">
        {value.length} / {limit}
      </small>
    </label>
  )
}
export function Surface({ src }: { src: string }) {
  const [open, set] = useState(false)
  if (!src) return null
  return (
    <>
      <button type="button" className="wk-thumb" onClick={() => set(true)} aria-label="Развернуть снимок">
        <img src={src} alt="Снимок" />
      </button>
      {open && <Viewer src={src} close={() => set(false)} />}
    </>
  )
}
function Viewer({ src, close }: { src: string; close: () => void }) {
  return (
    <dialog
      className="wk-viewer"
      ref={(el) => {
        if (el && !el.open) el.showModal()
      }}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      aria-label="Снимок"
    >
      <button type="button" className="button secondary" onClick={close} aria-label="Закрыть" autoFocus>
        Закрыть
      </button>
      <img src={src} alt="Материалы передачи" />
    </dialog>
  )
}

export function Compatibility({ models, own }: { models: Gear[]; own: string[] }) {
  const cameras = models.filter((m) => m.kind === 'camera')
  if (!cameras.length) return null
  const marks = cameraMarks(own, cameras)
  return (
    <div className="subcard stack tight">
      <strong>Совместимость</strong>
      {cameras.map((camera, i) => (
        <div key={i} className="stack tight">
          <p>{camera.name}</p>
          {(['lens', 'battery'] as const).map((type) => {
            const lens = type === 'lens',
              label = lens ? 'Объектив' : 'Аккумулятор',
              key = lens ? 'mount' : 'battery'
            const included = lens ? camera.lensIncluded : camera.batteryIncluded
            const accessories = models.filter((m) => m.kind === type)
            const status = included
              ? 'уже входит в комплект'
              : camera[key] && accessories.some((m) => m[key] === camera[key])
                ? 'подходит'
                : marks.has(type + ':' + camera.id)
                  ? 'есть своё'
                  : !camera[key] || accessories.some((m) => !m[key])
                    ? 'нет данных о совместимости'
                    : accessories.length
                      ? 'не подходит, нужен ' + camera[key]
                      : 'нужен ' + camera[key]
            return (
              <small key={type}>
                {label} · {status}
              </small>
            )
          })}
        </div>
      ))}
      <small>Подсказки не мешают согласовать замену.</small>
    </div>
  )
}
