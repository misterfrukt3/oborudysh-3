import type { DraftPhoto } from './talk-photos'
import { tabStorage } from './tabStorage'
import { demo, reviewer } from './api'
import samples from '../fixtures/talk_samples.json'
import { useEffect, useRef, useState } from 'react'
import { Camera, Cable, BatteryCharging, Lightbulb, Image, Mic2, Clapperboard, Check } from 'lucide-react'
import { Loading, Modal, Notice, useApp, useLoad } from './ui'

export type Person = { id: number; name: string; username: string; role: string }
export type Topic = { key: string; title: string }

// Only a standalone demo or a fictional training participant uses the simulator.
// In the invitation-only bot, real replies have a separate, per-question opt-in.
export const simulatedChat = (connected?: boolean) => demo && !reviewer && !connected
export type Sample = { id: number; slot: number; status: string; available: boolean }
export type Message = {
  id: number
  text: string
  at: string
  name: string
  role: string
  self: boolean
  private: boolean
  source: string
  unread: boolean
  photos: Sample[]
  delivery?: string
  reply?: { id: number; name: string; text: string }
}
export type Booking = {
  number: number
  displayNo: number
  title: string
  kind: string
  starts: string
  ends: string
  status: string
  opener: Person | null
  receiver: Person | null
  linked: number | null
  linkedLabel: string | null
}
export type Card = {
  number: number
  route: string
  title: string
  event?: string
  status: string
  source: string
  anonymous: boolean
  confidential?: boolean
  topic: string
  booking?: number
  displayNo?: number
  mine: boolean
  closed?: string
  author: Person | null
  handler: Person | null
  last: string
  created: string
  preview: string
  unread: number
  waitingAt?: string
  priority?: number
  minutes?: number
  lastPrivate?: boolean
  match?: string
}
export type Conversation = Card & {
  photosEnabled: boolean
  version: number
  messages: Message[]
  earlier: boolean
  later: boolean
  about: Booking | null
  related?: Booking
  team?: Person[]
  topics?: Topic[]
  templates?: string[]
  subject?: Person
  rating?: { solved: number; comment: string } | null
}
export type TalkList = { items: Card[]; topics: Topic[]; team: Person[] }
export type BotView = {
  items: {
    title: string
    at: string
    route?: string
    photos?: DraftPhoto[]
    photosExpired?: boolean
    canReply?: boolean
    number?: number
  }[]
}
export const topicLabel: Record<string, string> = {
  sent: 'Отправлено',
  processing: 'В работе',
  received: 'Получен ответ',
  closed: 'Закрыто',
  waiting: 'Ждёт ответа',
  working: 'В работе',
  answered: 'Отвечено',
  none: 'Ответ не требуется',
}
export const bookLabel = (kind: string) => (kind === 'equipment' ? 'Техника' : 'Студия ' + kind)
export const delivery: Record<string, string> = {
  sent: 'Доставлено на стенде',
  sending: 'Доставка в очереди',
  retry: 'Повторим доставку',
  expired: 'Срок хранения истёк',
  lost: 'Загрузка не удалась. Отправь фото заново',
  review: 'Доставку нужно проверить',
}
export function readLocal<T>(key: string, fallback: T): T {
  try {
    return JSON.parse(tabStorage.getItem('ob3.talk.' + key) || 'null') ?? fallback
  } catch {
    return fallback
  }
}
export function local(key: string, v: unknown) {
  try {
    if (v === null) tabStorage.removeItem('ob3.talk.' + key)
    else tabStorage.setItem('ob3.talk.' + key, JSON.stringify(v))
  } catch {
    /* optional in restricted WebViews */
  }
}
// Only the author's unsent input and filter selection live in this tab, never server responses.
export function usePen<T>(name: string, seed: T) {
  const { b } = useApp()
  const id = b.me.id + '.' + name
  const [v, set] = useState<T>(() => readLocal(id, seed))
  return [
    v,
    (value: T) => {
      set(value)
      local(id, value)
    },
    () => {
      set(seed)
      local(id, null)
    },
  ] as const
}
export function TextBox({
  title,
  value,
  set,
  limit,
  disabled = false,
  placeholder,
  error,
  rows = 4,
}: {
  title: string
  value: string
  set: (s: string) => void
  limit: number
  disabled?: boolean
  placeholder?: string
  error?: string
  rows?: number
}) {
  const warning = error || (value.length > limit ? `Сократи текст до ${limit} символов.` : '')
  return (
    <label className="field tk-text">
      <span className="row wrap">
        <b>{title}</b>
        <small aria-live="off">
          {value.length} / {limit}
        </small>
      </span>
      <textarea
        rows={rows}
        value={value}
        disabled={disabled}
        onChange={(e) => set(e.target.value)}
        aria-label={title}
        aria-invalid={!!warning}
        placeholder={placeholder}
        maxLength={limit}
      />
      {warning && (
        <span className="error" role="alert">
          {warning}
        </span>
      )}
    </label>
  )
}
const glyphs = [Cable, Camera, BatteryCharging, Lightbulb, Mic2, Clapperboard]
export function SampleTile({ sample }: { sample: number }) {
  const Glyph = glyphs[sample - 1] || Image
  return (
    <span
      className={'tk-photo tk-sample-' + sample}
      role="img"
      aria-label={'Тестовый снимок · ' + samples[sample - 1]}
    >
      <Glyph aria-hidden />
      <span>{samples[sample - 1]}</span>
    </span>
  )
}
export function Picker({
  value,
  set,
  disabled = false,
}: {
  value: number[]
  set: (v: number[]) => void
  disabled?: boolean
}) {
  return (
    <details className="tk-picker">
      <summary>
        <Image size={18} />
        Тестовые фото · {value.length} из 5
      </summary>
      <div className="stack tight">
        <small>Выбери до пяти учебных снимков. Личные файлы не загружаются.</small>
        <div className="tk-pics">
          {samples.map((s, i) => {
            const id = i + 1,
              on = value.includes(id)
            return (
              <button
                type="button"
                className="tk-sample"
                key={s}
                aria-label={s}
                aria-pressed={on}
                disabled={disabled || (!on && value.length === 5)}
                onClick={() => set(on ? value.filter((k) => k !== id) : [...value, id])}
              >
                <SampleTile sample={id} />
                {on && <Check size={18} />}
              </button>
            )
          })}
        </div>
      </div>
    </details>
  )
}
type Picture = { sample?: number; image?: string }
export function Photo({ item }: { item: Sample }) {
  const [open, show] = useState(false)
  const [visible, setVisible] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!root.current || !item.available) return
    if (!('IntersectionObserver' in window)) {
      setVisible(true)
      return
    }
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), {
      rootMargin: '150px',
    })
    observer.observe(root.current)
    return () => observer.disconnect()
  }, [item.available])
  return (
    <div className="tk-attachment" ref={root}>
      {visible && item.available ? (
        <Preview item={item} open={() => show(true)} />
      ) : (
        <span className="tk-placeholder">
          <Image size={22} />
        </span>
      )}
      <small>
        {item.slot} · {item.status === 'sent' ? 'Фото доступно' : delivery[item.status]}
      </small>
      {open && item.available && (
        <Modal title={'Снимок ' + item.slot} close={() => show(false)}>
          <FullPhoto key={item.id} id={item.id} />
        </Modal>
      )}
    </div>
  )
}
function Preview({ item, open }: { item: Sample; open: () => void }) {
  const snap = useLoad<Picture>('/talk/photo/' + item.id + '/preview', item.status)
  if (snap.error)
    return (
      <button type="button" className="simple" onClick={snap.retry}>
        Загрузить снова
      </button>
    )
  return (
    <button
      type="button"
      className="tk-sample"
      disabled={!snap.data}
      onClick={open}
      aria-label={'Открыть фото ' + item.slot}
    >
      {snap.data?.image ? (
        <img className="tk-thumbnail" src={snap.data.image} alt="" />
      ) : snap.data?.sample ? (
        <SampleTile sample={snap.data.sample} />
      ) : (
        <span className="tk-placeholder">
          <Image size={22} />
        </span>
      )}
    </button>
  )
}
function FullPhoto({ id }: { id: number }) {
  const { b } = useApp()
  const [zoom, setZoom] = useState(false)
  const snap = useLoad<Picture>('/talk/photo/' + id, b.revision)
  if (!snap.data) return <Loading error={snap.error} retry={snap.retry} />
  return (
    <div className="tk-expanded stack tight">
      {snap.data.image ? (
        <>
          <div className="tk-viewport" data-zoomed={zoom}>
            <img src={snap.data.image} alt="Фото из переписки" />
          </div>
          <button type="button" className="simple" aria-pressed={zoom} onClick={() => setZoom(!zoom)}>
            {zoom ? 'Показать целиком' : 'Увеличить'}
          </button>
        </>
      ) : snap.data.sample ? (
        <SampleTile sample={snap.data.sample} />
      ) : null}
      <Notice>Для сдачи техники или студии нужен отдельный снимок.</Notice>
    </div>
  )
}

// Один переход из реестра. Данные не сохраняются в URL или общем хранилище.
let pendingAudience: { ids: number[]; uid?: number } | undefined
export function offerAudience(ids: number[], uid?: number) {
  const valid = [...new Set(ids.filter((id) => Number.isSafeInteger(id) && id > 0))]
  pendingAudience = valid.length ? { ids: valid, uid } : undefined
}
export function proposedAudience(uid: number) {
  return pendingAudience && (!pendingAudience.uid || pendingAudience.uid === uid) ? pendingAudience.ids : []
}
