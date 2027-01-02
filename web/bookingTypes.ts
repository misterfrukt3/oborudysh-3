import type { PersonData } from './types'
export const bookingOrganizations = (profile?: PersonData | null) =>
  Array.from(new Set((profile?.org || []).map((key) => (key === 'Другая' ? profile?.other || key : key))))

export type Room = '626' | '628'
export type Kind = 'equipment' | Room
export const kinds: Record<Kind, string> = {
  equipment: 'Техника',
  '626': 'Студия 626',
  '628': 'Студия 628',
}
export type Items = Record<string, number>
export type Period = { start: string; end: string }
export type Cart = Period & {
  title: string
  org: string
  note: string
  items: Items
  responsible: boolean
  purpose: string
  own: string[]
  linked?: number | null
  kit?: number | null
}
// A time range or a catalog permission filter alone isn't an application.
// Never discard entered event details or an explicit link to a studio.
export const cartDraft = (cart?: Cart | null): Cart | null =>
  cart &&
  (Object.keys(cart.items || {}).length ||
    cart.linked ||
    cart.title?.trim() ||
    cart.note?.trim() ||
    cart.purpose)
    ? cart
    : null
export type CartSnapshot = {
  version: number
  data: Cart | null
  updated: string | null
  expires?: string | null
  ownReview?: string[]
}
export type PackagePart = { name: string; quantity: number }
export const packageText = (parts: PackagePart[], count = 1) =>
  parts.map(({ name, quantity }) => name + '\u00a0×\u00a0' + quantity * count).join(', ')

export type Model = {
  id: number
  name: string
  full: string
  brand?: string
  category: string
  kind: string
  level: string
  description?: string
  photo: string
  contents?: string
  packageParts?: PackagePart[]
  specs?: Record<string, string>
  mount?: string
  battery?: string
  lensIncluded?: boolean
  batteryIncluded?: boolean
  guide?: string
  guideUrl?: string
  total: number
  available: number
  availableNow?: number
  allowed: boolean
  reason: string
}
export type Kit = {
  id: number
  name: string
  description: string
  items: Items
  published: boolean
  shared: boolean
  version: number
}
export type StudioDraft = Period & {
  title: string
  org: string
  note: string
  needs: string[]
  assistance: string
  kind: Room
}
export type Brief = Period & {
  displayNo: number
  linkedDisplayNo: number | null
  linkedKind: Kind | null
  number: number
  kind: Kind
  version: number
  title: string
  org: string
  due: string | null
  label: string
  status: string
  closed: string | null
  created: string
  next: string
  when: string
  amount: number
  urgent: boolean
  originalStudioClosed: boolean
  action: boolean
  linked: number | null
  mine: boolean
  opener: string | null
  receiver: string | null
  reconfirm: string[]
}
export type StaffName = { id: number; name: string }
export type Visit = 'opener' | 'receiver'
export type Contact = { name: string; username: string }
export type Booking = Brief &
  Cart & {
    models: Record<string, string>
    modelInfo?: Record<string, { photo: string; category: string }>
    accessConflicts?: Record<string, string>
    ownReview?: string[]
    needs: string[]
    assistance: string
    reason: string
    approved: string | null
    issued: string | null
    submitted: string | null
    offer: null | { reason: string; options: (Period & { kind: Kind })[] }
    canEdit: boolean
    canCancel: boolean
    canReturn: boolean
    links: (Brief & { canCancel: boolean })[]
    opening: Contact | null
    receiving: Contact | null
    actualOpener?: string
    actualReceiver?: string
    actualReceived?: string | null
    movements: {
      model: string
      number: number | null
      exchanged: boolean
      issued: string
      issuer: string
      received: string | null
      receiver: string | null
    }[]
    staff?: {
      owner: { id: number; label: string; profile: PersonData; username: string }
      team: StaffName[]
      opener: number | null
      receiver: number | null
      curator: number | null
      canDecide: boolean
      canPropose: boolean
      canKeepTime: boolean
      canDecline: boolean
      canCancel: boolean
      saturday: boolean
      shortNotice: boolean
      invitations: { id: number; sender: string; recipient: number; slot: string }[]
      history: {
        at: string
        version: number
        actor: string | null
        event: string
        detail: Record<string, unknown>
      }[]
    }
  }
export type Policy = {
  mode: string
  reason: string
  from: string | null
  until: string | null
  days: number
  quickStep: number
  hours: string[]
  exceptions: Record<string, Record<string, string>>
}
export type RoomPolicy = Policy & {
  minimum: number
  gap: number
  levels: string[]
  needs: string[]
  approval: 'senior' | 'admin'
  location: string
  equipment: string
  instructions: string
}
export type PlanRules = {
  equipment: Policy & { duration: number }
  '626': RoomPolicy
  '628': RoomPolicy
  priority: { waiting: number; late: number; soon: number }
  refusals: string[]
}
export type Schedule = {
  version: number
  data: PlanRules
  blocks: (Period & { id: number; room: Room; reason: string; actor: string })[]
  active: (Period & { number: number; displayNo: number; title: string; kind: Kind })[]
}
export type PolicyResponse = { data: PlanRules; blocked: Record<Room, string[]> }
export type Day = {
  busy: (Period & {
    gap: number
    mine: boolean
    blocked: boolean
    number?: number
    displayNo?: number
    title?: string
    reason?: string
    actor?: string
  })[]
  free: Period[]
  hours: string[][]
}
export type GearDay = {
  state: 'closed' | 'schedule' | 'free' | 'some' | 'busy'
  byAgreement: boolean
  issue: string[][]
  receive: string[][]
}
export type IntakePause = Pick<Policy, 'reason' | 'until'>
export type Plan = {
  now: string
  opensAt?: string
  pauses?: Partial<Record<Kind, IntakePause>>
  error: string
  fields: Record<string, string>
  code?: string
  warnings: string[]
  models?: Model[]
  rooms?: Record<Room, Day>
  week?: Record<string, Record<Room, Day>>
  suggestions?: Period[]
  days?: Record<string, GearDay>
  timeline?: (Period & { available: number })[]
}
export type GearPlan = Omit<Plan, 'models'> & {
  kitVersion?: number
  models: Array<Omit<Model, 'available'> & { available?: number }>
  catalog?: {
    ids: number[]
    categories: string[]
    onlyFree?: boolean
    compatibility?: Record<string, { matched: number; cameras: number }>
    query: string
    category: string
    page: number
    size: number
    total: number
  }
}
export type Counters = {
  personal: number
  unread: number
  waiting: number
  staffUnread: number
  bookings: Record<string, number>
}
export const local = (s: string) => (s ? new Date(Date.parse(s) + 10800000).toISOString().slice(0, 16) : '')
export const day = (s: string) => local(s).slice(0, 10)
export const time = (s: string) => local(s).slice(11, 16)
export const iso = (d: string, t: string) => (d && t ? d + 'T' + t + ':00+03:00' : '')
export const addDay = (d: string, n: number) =>
  new Date(Date.parse(d + 'T00:00:00Z') + n * 86400000).toISOString().slice(0, 10)
export const caption = (d: string, opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'long' }) =>
  new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', ...opts }).format(new Date(d))
export function periodLength({ start, end }: Period) {
  const minutes = Math.round((Date.parse(end) - Date.parse(start)) / 60000)
  if (!Number.isFinite(minutes) || minutes <= 0) return ''
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return [hours && hours + ' ч', rest && rest + ' мин'].filter(Boolean).join(' ')
}

export const period = (d: Period) =>
  d.start && d.end
    ? caption(d.start) +
      ' · ' +
      time(d.start) +
      ' – ' +
      (day(d.start) !== day(d.end) ? caption(d.end) + ' · ' : '') +
      time(d.end)
    : 'Срок не выбран'
export const qty = (d: Items) => Object.values(d).reduce((a, v) => a + v, 0)
export const titleSlot = (kind: Kind, slot: Visit) =>
  slot === 'receiver' ? 'Приём' : kind === 'equipment' ? 'Выдача' : 'Открытие'
