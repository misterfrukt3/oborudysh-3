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
export const reviewer = document.documentElement.dataset.mode === 'reviewer'
export const demo = reviewer || document.documentElement.dataset.mode === 'local'
export const actor = reviewer ? 'senior' : demo ? new URLSearchParams(location.search).get('as') || '' : ''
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
  if (demo) return location.origin + '/#' + route
  const bot = document.documentElement.dataset.bot || ''
  return /^[a-zA-Z0-9_]{5,32}$/.test(bot) ? 'https://t.me/' + bot + '?start=' + route.replace('/', '_') : ''
}
let auth: { csrf: string; token?: string; account?: number } = { csrf: '' }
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

async function request<T>(
  url: string,
  method = 'GET',
  body?: unknown,
  key?: string,
  keepalive = false,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  if (auth.csrf) headers['X-CSRF-Token'] = auth.csrf
  if (auth.token) headers.Authorization = 'Bearer ' + auth.token
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), 12000)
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
    if (!res.ok) {
      const err = new ApiError(
        res.status,
        payload.code,
        payload.message,
        payload.fields,
        payload.request_id,
      )
      if ((err.status === 401 && err.code === 'SESSION') || err.code === 'CSRF')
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
  if (path.startsWith('/operations/')) return request<T>(prefix + path)
  return query<T>(prefix + path)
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

export async function connect(found = false, retry = false): Promise<Boot> {
  let initData = tg?.initData
  if (demo && !initData && actor) {
    if (found) sessionStorage.setItem('test.username', '1')
    const launch = await request<{ initData: string }>('/local/launch', 'POST', {
      actor: actor === 'expired' ? 'anna' : actor,
      expired: actor === 'expired' && !retry,
      found: actor === 'missing' && sessionStorage.getItem('test.username') === '1',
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
        const previous = sessionStorage.getItem('ob3.generation')
        if (previous && previous !== boot.training.generation) {
          for (const k of Object.keys(sessionStorage)) {
            if (/^(ob3\.|test\.username|work[.-]|draft-|studio-draft-|booking-edit-|gear-draft-)/.test(k))
              sessionStorage.removeItem(k)
          }
          pending.clear()
        }
        sessionStorage.setItem('ob3.generation', boot.training.generation)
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
export async function command(
  path: string,
  body: object,
  method = 'POST',
  keepalive = false,
): Promise<Receipt> {
  const raw = JSON.stringify([auth.account, method, path, body])
  // A failed photo upload must not retain a second full copy of the picture in the receipt map.
  const signature =
    raw.length < 32768 || keepalive || !crypto.subtle
      ? raw
      : Array.from(
          new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw))),
          (x) => x.toString(16).padStart(2, '0'),
        ).join('')
  const key = pending.get(signature) || uid()
  pending.set(signature, key)
  const write = () => request<Receipt>(prefix + path, method, body, key, keepalive)
  try {
    let result
    try {
      result = await write()
    } catch (e) {
      if (asError(e).status > 0 && asError(e).status < 500) throw e
      try {
        result = await read<Receipt>('/operations/' + key)
      } catch (check) {
        if (asError(check).status !== 404) throw check
        result = await write()
      }
    }
    pending.delete(signature)
    return result
  } catch (e) {
    const err = asError(e)
    if (err.status >= 400 && err.status < 500 && err.status !== 401) pending.delete(signature)
    throw err
  }
}
