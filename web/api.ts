import { selectStorage, tabStorage } from './tabStorage'
import type { Boot, Receipt } from './types'

type Bridge = {
  initData: string
  isActive?: boolean
  ready?(): void
  expand?(): void
  close?(): void
  colorScheme?: string
  onEvent?(name: string, handler: () => void): void
  offEvent?(name: string, handler: () => void): void
  setHeaderColor?(value: string): void
  openTelegramLink?(url: string): void
  safeAreaInset?: Record<string, number>
  contentSafeAreaInset?: Record<string, number>
  viewportStableHeight?: number
  BackButton?: { show(): void; hide(): void; onClick(h: () => void): void; offClick(h: () => void): void }
}
declare global {
  interface Window {
    Telegram?: { WebApp: Bridge }
  }
}
export const tg = window.Telegram?.WebApp
// The foreground Mini App on macOS can report document.hidden.
export const appVisible = () => tg?.isActive ?? !document.hidden
export function watchActivity(update: () => void) {
  document.addEventListener('visibilitychange', update)
  window.addEventListener('ob3-activity', update)
  window.addEventListener('pageshow', update)
  return () => {
    document.removeEventListener('visibilitychange', update)
    window.removeEventListener('ob3-activity', update)
    window.removeEventListener('pageshow', update)
  }
}
// Only controls the label shown before bootstrap. Permissions come from the server.
export const connectedClient = document.documentElement.dataset.connected === 'true'
export const reviewer = document.documentElement.dataset.mode === 'reviewer'
export const localClient = reviewer || document.documentElement.dataset.mode === 'local'
export let demo = localClient
export let actor = reviewer ? 'senior' : demo ? new URLSearchParams(location.search).get('as') || '' : ''
// Telegram can append launch parameters to the fragment after a Mini App destination.
export const currentRoute = () =>
  location.hash
    .replace(/^#\/?/, '')
    .split(/[?&]/, 1)[0]
    .replace(/^tgWebApp.*$/, '')

export function questionDraft(linked: number) {
  // Personal previews share a database and numeric ID with the author. A preview
  // must never pick up the author's text or consent to private Telegram replies.
  return 'ask.' + linked + (actor.startsWith('me-') ? '.' + actor : '')
}
function questionAt(route: string) {
  const ask = /^ask(?:\/(\d{1,16}))?$/.exec(route)
  return ask ? questionDraft(Number(ask[1] || 0)) : ''
}
export const prefix = '/api/v3'
// Generate a fresh deep link from an allow-listed object only. Do not copy launch
// arguments, an actor, cookies, initData, client filters or the private tunnel origin.
export function objectLink(route: string): string {
  if (
    !/^(?:(?:booking|model|chat|talk|work|review|people|problems|amend)\/[1-9]\d{0,15}|studio\/(626|628))$/.test(
      route,
    )
  )
    return ''
  if (auth.training) return ''
  if (demo) return location.origin + '/#' + route
  const bot = document.documentElement.dataset.bot || ''
  return /^[a-zA-Z0-9_]{5,32}$/.test(bot) ? 'https://t.me/' + bot + '?start=' + route.replace('/', '_') : ''
}
let auth: { csrf: string; token?: string; account?: number; training?: string } = { csrf: '' }
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields: Record<string, string> = {},
    public requestId = '',
  ) {
    super(message)
  }
}

export const network = () =>
  new ApiError(0, 'NETWORK', 'Связь прервалась. Проверь подключение и повтори попытку.')
export const asError = (e: unknown) => (e instanceof ApiError ? e : network())

// A missing portrait or room photo must not mark the entire app offline.
const optionalPhoto = new RegExp(`^${prefix}/(?:people/[0-9]+|rental/studios/(?:626|628))/photo/[0-9]+$`)

async function request<T>(
  url: string,
  method = 'GET',
  body?: unknown,
  key?: string,
  keepalive = false,
  personal = false,
): Promise<T> {
  const issued = auth
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  if (auth.csrf) headers['X-CSRF-Token'] = auth.csrf
  if (auth.training && !personal) headers['X-Training-Session'] = auth.training
  if (auth.token) headers.Authorization = 'Bearer ' + auth.token
  const ctl = new AbortController()
  // The server allows four seconds for a Telegram portrait.
  const timer = setTimeout(() => ctl.abort(), method === 'GET' && optionalPhoto.test(url) ? 5000 : 12000)
  try {
    const res = await fetch(url, {
      headers,
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      cache: 'no-store',
      signal: ctl.signal,
      keepalive,
      redirect: 'error',
    })
    const payload = await res.json()
    if (issued !== auth) throw new ApiError(409, 'REPLACED', 'Сеанс изменился.')
    if (!res.ok) {
      const err = new ApiError(
        res.status,
        payload.code,
        payload.message,
        payload.fields,
        payload.request_id,
      )
      if ((err.status === 401 && ['SESSION', 'ROLE_SESSION'].includes(err.code)) || err.code === 'CSRF')
        window.dispatchEvent(new CustomEvent('expired'))
      throw err
    }
    return payload
  } catch (e) {
    throw asError(e)
  } finally {
    clearTimeout(timer)
  }
}
// Only reads are retried implicitly. Writes recover through the operation receipt below.
let evaluating = 0
function slow(delta: number) {
  evaluating += delta
  window.dispatchEvent(new CustomEvent('ob3-unstable', { detail: evaluating > 0 }))
}
async function query<T>(url: string, method = 'GET', body?: object): Promise<T> {
  const account = auth
  let delayed = false
  const mark = () => {
    if (!delayed) {
      delayed = true
      slow(1)
    }
  }
  const timer = window.setTimeout(mark, 1600)
  try {
    try {
      return await request<T>(url, method, body)
    } catch (e) {
      const first = asError(e)
      if (first.status && ![502, 503, 504].includes(first.status)) throw e
      if (!navigator.onLine || (document.hidden && tg?.isActive !== true) || auth !== account) throw e
      mark()
      await new Promise((resolve) => window.setTimeout(resolve, 380))
      if (auth !== account || !navigator.onLine) throw e
      return await request<T>(url, method, body)
    }
  } catch (e) {
    if (auth === account && !asError(e).status) window.dispatchEvent(new Event('ob3-disconnected'))
    throw e
  } finally {
    clearTimeout(timer)
    if (delayed) slow(-1)
  }
}
export function taskQuery<T>(body: object) {
  return query<T>(prefix + '/tasks/query', 'POST', body)
}
export function preview<T>(body: object) {
  return query<T>(prefix + '/planning', 'POST', body)
}
export function read<T>(path: string): Promise<T> {
  const url = prefix + path
  if (path.startsWith('/operations/') || optionalPhoto.test(url)) return request<T>(url)
  return query<T>(url)
}

// All windows on the origin share the HttpOnly cookie. Only one document may
// replace it. Other windows use the existing per-tab session transport.
let cookieSlot: Promise<boolean> | undefined
function canUseCookie() {
  return (cookieSlot ??= new Promise<boolean>((decide) => {
    if (!navigator.locks) return decide(false)
    void navigator.locks
      .request('ob3.session-cookie', { ifAvailable: true }, async (lock) => {
        decide(!!lock)
        if (lock) {
          await new Promise<void>((release) => {
            window.addEventListener('pagehide', (event) => {
              if (!event.persisted) release()
            })
          })
        }
      })
      .catch(() => decide(false))
  }).catch(() => false))
}

export type RoleSession = { boot: Boot; session: string }

// The parent Telegram session stays intact. A role handle never authenticates
// by itself, never reaches URL or storage, and is omitted on the control route.
// A shortcut only. The server returns the actual fictional account in boot.phoneRole.
export const availableSenior = 'available-senior'
export function choosePhoneRole(alias: string, found = false) {
  return request<RoleSession>(
    prefix + '/test-roles',
    'POST',
    { actor: alias, found },
    undefined,
    false,
    true,
  )
}
export async function personalSession(): Promise<RoleSession> {
  const boot = await request<Boot>(prefix + '/bootstrap', 'GET', undefined, undefined, false, true)
  return { boot, session: '' }
}
export function activatePhone({ boot, session }: RoleSession) {
  auth = { ...auth, account: boot.me.id, training: session || undefined }
  actor = session ? boot.phoneRole! : ''
  demo = localClient || !!(session && boot.training)
  selectStorage(session ? boot.training?.generation : undefined, actor)
  pending.clear()
}

export async function connect(found = false, retry = false): Promise<Boot> {
  if (auth.training) {
    const next = await choosePhoneRole(actor, found)
    activatePhone(next)
    return next.boot
  }
  let initData = tg?.initData
  if (localClient && !initData && actor) {
    if (found) tabStorage.setItem('test.username', '1')
    const launch = await request<{ initData: string }>('/local/launch', 'POST', {
      actor: actor === 'expired' ? 'anna' : actor,
      expired: actor === 'expired' && !retry,
      found: actor === 'missing' && tabStorage.getItem('test.username') === '1',
    })
    initData = launch.initData
  }
  if (!initData) throw new ApiError(401, 'TELEGRAM', 'Открой Оборудыш из личного чата с тестовым ботом.')
  const session = async (transport: string) => {
    auth = await request(prefix + '/session', 'POST', { initData, transport })
    const boot = await read<Boot>('/bootstrap')
    if (auth.account !== boot.me.id) throw new ApiError(401, 'SESSION', 'Сеанс изменился.')
    if (boot.training && demo && !reviewer) {
      try {
        const previous = tabStorage.getItem('ob3.generation')
        if (previous && previous !== boot.training.generation) {
          for (const k of tabStorage.keys()) {
            if (/^(ob3\.|test\.username|work[.-]|draft-|studio-draft-|booking-edit-|gear-draft-)/.test(k))
              tabStorage.removeItem(k)
          }
          pending.clear()
        }
        tabStorage.setItem('ob3.generation', boot.training.generation)
      } catch {
        /* Storage may be disabled in a private WebView. */
      }
    }
    return boot
  }
  if (demo || !(await canUseCookie())) return session('memory')
  try {
    return await session('cookie')
  } catch (e) {
    if (['SESSION', 'CSRF'].includes(asError(e).code)) return session('memory')
    throw e
  }
}

export function uid() {
  return Array.from(crypto.getRandomValues(new Uint8Array(18)), (v) =>
    v.toString(16).padStart(2, '0'),
  ).join('')
}
const pending = new Map<string, string>()
const fingerprint = async (raw: string) =>
  Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw))), (x) =>
    x.toString(16).padStart(2, '0'),
  ).join('')

// We can match a retry after a WebView reload without persisting its request body,
// the signed launch data or a session secret. Only this tab and account are in scope.
type Attempt = { key: string; kind: string; draft?: string }
function lookup(slot: string): Attempt | undefined {
  try {
    const item = JSON.parse(tabStorage.getItem(slot) || 'null')
    if (
      item &&
      typeof item.key === 'string' &&
      /^[a-f0-9]{36}$/.test(item.key) &&
      typeof item.kind === 'string'
    )
      return item
  } catch {
    /* Safari may block storage. In-memory recovery still works. */
  }
}
function remember(slot: string, item?: Attempt) {
  if (!slot) return
  try {
    if (item) tabStorage.setItem(slot, JSON.stringify(item))
    else tabStorage.removeItem(slot)
  } catch {
    /* keep in-memory receipt */
  }
}
const retryPrefix = () => 'ob3.retry.' + auth.account + '.'
function draftName(kind: string) {
  if (kind.startsWith('ask.')) return 'ob3.talk.' + auth.account + '.' + kind
  return kind === 'equipment' ? 'gear-draft-' + auth.account : 'studio-draft-' + auth.account + '-0-0'
}
async function draftStamp(kind: string) {
  try {
    return await fingerprint(tabStorage.getItem(draftName(kind)) || '')
  } catch {
    return undefined
  }
}
export async function confirmedAfterReload(route: string) {
  let slots: string[]
  const account = auth
  try {
    slots = tabStorage.keys().filter((k) => k.startsWith(retryPrefix()))
  } catch {
    return ''
  }
  // A reload can only read a result. It never submits a command automatically.
  const question = questionAt(route)
  for (const slot of slots.reverse()) {
    const attempt = lookup(slot)
    if (!attempt || auth !== account) continue
    const relevant = question
      ? question === attempt.kind
      : attempt.kind === 'equipment'
        ? route === 'gear-details'
        : ['626', '628'].includes(attempt.kind) && route === 'studio/' + attempt.kind + '/details'
    if (!relevant) continue
    try {
      const result = await read<Receipt>('/operations/' + attempt.key)
      if (auth !== account || !result.ok || !result.number || !Number.isSafeInteger(result.number)) continue
      remember(slot)
      if (attempt.draft && attempt.draft === (await draftStamp(attempt.kind)) && auth === account) {
        try {
          tabStorage.removeItem(draftName(attempt.kind))
        } catch {
          /* draft unchanged */
        }
        return (question ? 'talk/' : 'booking/') + result.number
      }
    } catch (e) {
      if (asError(e).status === 401) throw e
      if (asError(e).status !== 404) break
    }
  }
  return ''
}

export async function command(
  path: string,
  body: object,
  method = 'POST',
  keepalive = false,
  track?: (key: string) => void,
): Promise<Receipt> {
  const account = auth
  const question =
    path === '/talk/ask' || (path === '/talk/bot' && (body as { action?: string }).action === 'ask')
      ? questionAt(currentRoute())
      : ''
  const raw = JSON.stringify([auth.account, method, path, body])
  // pagehide sends must reach fetch synchronously. A normal write waits for a stable
  // fingerprint first, so that a lost response and a reload preserve its operation key.
  // The cart journals the key with its mutable local copy. Its next edit can
  // have a different body, so recovery by a fingerprint would miss that write.
  const durable = !keepalive && !track && !!crypto.subtle
  const signature = durable ? await fingerprint(raw) : raw
  if (auth !== account) throw new ApiError(401, 'SESSION', 'Сеанс изменился.')
  const slot = durable ? retryPrefix() + signature : ''
  const previous = slot ? lookup(slot) : undefined
  const key = pending.get(signature) || previous?.key || uid()
  pending.set(signature, key)
  track?.(key)
  const kind = path === '/rental/bookings' ? String((body as { kind?: string }).kind) : question || 'action'
  if (slot) {
    const draft = kind === 'action' ? undefined : await draftStamp(kind)
    if (auth !== account) throw new ApiError(401, 'SESSION', 'Сеанс изменился.')
    remember(slot, { key, kind, draft })
  }
  const remove = () => {
    if (auth !== account) return
    pending.delete(signature)
    if (slot && lookup(slot)?.key === key) remember(slot)
  }
  const write = () => {
    if (auth !== account) throw new ApiError(401, 'SESSION', 'Сеанс изменился.')
    return request<Receipt>(prefix + path, method, body, key, keepalive)
  }
  const confirm = async () => {
    if (auth !== account) throw new ApiError(401, 'SESSION', 'Сеанс изменился.')
    try {
      return await read<Receipt>('/operations/' + key)
    } catch (e) {
      if (asError(e).status !== 404) throw e
    }
  }
  try {
    let result = previous ? await confirm() : undefined
    if (!result) {
      try {
        result = await write()
      } catch (e) {
        if (asError(e).status > 0 && asError(e).status < 500) throw e
        result = (await confirm()) || (await write())
      }
    }
    remove()
    return result
  } catch (e) {
    const err = asError(e)
    if (track || (err.status >= 400 && err.status < 500 && err.status !== 401)) remove()
    throw err
  }
}
