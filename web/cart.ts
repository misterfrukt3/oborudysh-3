import { beforeRoleSwitch, currentTab } from './tabStorage'
import { useEffect, useRef, useState } from 'react'
import { asError, command, read } from './api'
import { bookingOrganizations, cartDraft, type Booking, type Cart, type CartSnapshot } from './bookingTypes'
import { useApp } from './ui'
import type { Receipt } from './types'
import { initialCart, retrieve, stash } from './planning'

// A previous screen can still be waiting for its last request after the same
// account reopens the cart. Only the newest instance may update the local copy.
const writers = new Map<string, symbol>()

type LocalCopy = { version: number; data: Cart; preview?: boolean; pending?: string }
export type CartState = ReturnType<typeof useCart>
export function useCart(server: CartSnapshot, original?: Booking) {
  const { b, go, toast, route, switchRole } = useApp()
  const id = original
    ? 'booking-edit-' + original.number + '-' + b.me.id + '-' + original.version
    : 'gear-draft-' + b.me.id
  const writer = useRef(Symbol())
  const [sameTab] = useState(currentTab)
  const owns = () => sameTab() && writers.get(id) === writer.current
  const [fallback] = useState(() => {
    const local = retrieve<LocalCopy>(id)
    // Local dates never supersede a later cart, deletion or expiry from another tab.
    if (local?.preview && (local.version !== server.version || cartDraft(server.data))) return
    return local
  })
  const organizations = bookingOrganizations(b.me.profile)
  const defaults = initialCart(organizations.length === 1 ? organizations[0] : '', original)
  const equal = (a: Cart | null | undefined, b: Cart | null | undefined) =>
    JSON.stringify(
      a,
      Object.keys(a || {})
        .concat(Object.keys(a?.items || {}))
        .sort(),
    ) ===
    JSON.stringify(
      b,
      Object.keys(b || {})
        .concat(Object.keys(b?.items || {}))
        .sort(),
    )
  // Older clients sometimes saved catalog filters as an empty cart. A date is useful
  // on reopening; a detached responsibility flag must not carry over to another shoot.
  const restore = (data: Cart | null): Cart => ({
    ...defaults,
    ...(cartDraft(data) || (data && { start: data.start || '', end: data.end || '' })),
  })
  const [value, setValue] = useState<Cart>(() =>
    original && fallback ? { ...defaults, ...fallback.data } : restore(fallback?.data ?? server.data),
  )
  const [state, show] = useState<'ready' | 'saved' | 'saving' | 'offline' | 'conflict' | 'invalid'>('ready')
  const [message, setMessage] = useState('')
  const live = useRef(true)
  const pending = useRef(
    !original && /^[a-f0-9]{36}$/.test(fallback?.pending || '') ? fallback?.pending : undefined,
  )
  const observed = useRef(server)
  const latest = useRef(value)
  const committed = useRef(!!cartDraft(server.data))
  const dirty = useRef(
    !!pending.current || (!!fallback && !fallback.preview && !equal(cartDraft(fallback.data), server.data)),
  )
  const version = useRef(dirty.current && fallback ? fallback.version : server.version)
  const blocked = useRef(dirty.current && !pending.current && version.current !== server.version)
  const saving = useRef<Promise<boolean> | null>(null)
  const submitted = useRef(false)
  const store = () =>
    stash(id, { data: latest.current, version: version.current, pending: pending.current })
  const status = (next: typeof state) => {
    if (live.current) show(next)
  }
  function settle(data: Cart) {
    dirty.current = false
    const saved = !!cartDraft(data)
    // Keep only the selected period, not the permission flag, when the catalog is empty.
    const preview = !saved && (data.start || data.end)
    stash(
      id,
      preview
        ? {
            version: version.current,
            preview: true,
            data: { ...defaults, start: data.start, end: data.end },
          }
        : null,
    )
    status(saved ? 'saved' : 'ready')
  }
  function change(changes: Partial<Cart>) {
    const next = { ...latest.current, ...changes }
    if (equal(next, latest.current)) return
    setValue(next)
    latest.current = next
    if (
      !original &&
      !blocked.current &&
      !saving.current &&
      !pending.current &&
      !committed.current &&
      !cartDraft(next)
    ) {
      settle(next)
      return
    }
    dirty.current = true
    store()
    if (!blocked.current) status(original ? 'saved' : 'saving')
  }
  function conflict() {
    blocked.current = true
    status('conflict')
    return false
  }
  function reconcile() {
    const next = observed.current
    if (
      original ||
      submitted.current ||
      saving.current ||
      blocked.current ||
      pending.current ||
      next.version <= version.current
    )
      return false
    const differs = !equal(next.data, cartDraft(latest.current))
    if (dirty.current && differs) {
      conflict()
      return true
    }
    version.current = next.version
    committed.current = !!cartDraft(next.data)
    if (differs || !next.data) {
      latest.current = restore(next.data)
      setValue(latest.current)
    }
    settle(latest.current)
    return differs
  }
  function failed(e: unknown) {
    const x = asError(e)
    status(x.status && x.status < 500 ? 'invalid' : 'offline')
    if (live.current) setMessage(Object.values(x.fields)[0] || x.message)
    return false
  }
  async function recover(key: string) {
    // The local cart may already differ from the interrupted request. Only its
    // own receipt permits advancing the base version before writing those edits.
    const receipt = await read<Receipt>('/operations/' + key).catch((e) => {
      if (asError(e).status !== 404) throw e
    })
    if (!owns()) return false
    const saved = await read<CartSnapshot>('/rental/draft')
    if (submitted.current || !owns()) return false
    pending.current = undefined
    if (saved.version > version.current && equal(saved.data, cartDraft(latest.current))) {
      if (!saved.data && (!receipt || saved.version !== receipt.version)) {
        latest.current = restore(null)
        if (live.current) setValue(latest.current)
      }
      version.current = saved.version
      committed.current = !!cartDraft(saved.data)
      settle(latest.current)
      return true
    }
    const base = version.current + (receipt ? 1 : 0)
    if (saved.version !== base || (receipt && receipt.version !== base)) {
      store()
      return conflict()
    }
    version.current = saved.version
    // A missing receipt may mean the original PUT is still arriving. Even an
    // empty edit must use the old version to prevent the late PUT restoring it.
    committed.current = !receipt || !!cartDraft(saved.data)
    store()
    return true
  }
  async function flush(keep = false): Promise<boolean> {
    if (blocked.current || !sameTab()) return false
    if (original || !dirty.current || submitted.current) return true
    if (saving.current) return saving.current
    const job = async () => {
      if (pending.current) {
        try {
          if (!(await recover(pending.current))) return false
        } catch (e) {
          return failed(e)
        }
      }
      while (dirty.current && !submitted.current && sameTab()) {
        const local = latest.current
        const data = cartDraft(local)
        if (!data && !committed.current) {
          settle(local)
          break
        }
        const accepted = (rev: number) => {
          pending.current = undefined
          version.current = rev
          committed.current = !!data
          if (local === latest.current) settle(local)
          else store()
        }
        status('saving')
        try {
          const r = await command(
            '/rental/draft',
            { version: version.current, data },
            'PUT',
            keep,
            (key) => {
              pending.current = key
              store()
            },
          )
          if (submitted.current || !owns()) return false
          accepted(r.version!)
        } catch (e) {
          if (!owns() || asError(e).code === 'REPLACED') return false
          const x = asError(e)
          if (x.status >= 400 && x.status < 500 && x.status !== 401) {
            pending.current = undefined
            store()
          }
          if (x.status === 409) {
            const saved = await read<CartSnapshot>('/rental/draft').catch(() => undefined)
            if (!owns()) return false
            if (saved && equal(saved.data, data)) {
              accepted(saved.version)
              continue
            }
            return conflict()
          }
          return failed(e)
        }
      }
      return !blocked.current
    }
    saving.current = job().then((ok) => {
      saving.current = null
      if (!live.current && owns()) writers.delete(id)
      // An update can reach us before the response to our own, older PUT.
      // Never submit an old form using the newly observed revision.
      if (live.current && reconcile()) {
        if (!blocked.current) toast('Корзина обновилась в другом окне. Проверь состав.')
        return false
      }
      return ok
    })
    return saving.current
  }
  useEffect(() => {
    live.current = true
    writers.set(id, writer.current)
    if (blocked.current) status('conflict')
    function hide() {
      void flush(true)
    }
    function online() {
      void flush()
    }
    const stop = beforeRoleSwitch(async () => {
      if (
        !original &&
        dirty.current &&
        !blocked.current &&
        !(await flush()) &&
        dirty.current &&
        !blocked.current
      )
        throw new Error('Не удалось сохранить корзину. Проверь состав и связь.')
    })
    window.addEventListener('pagehide', hide)
    window.addEventListener('online', online)
    window.addEventListener('ob3-reconnected', online)
    return () => {
      stop()
      live.current = false
      window.removeEventListener('pagehide', hide)
      window.removeEventListener('online', online)
      window.removeEventListener('ob3-reconnected', online)
      hide()
      if (!saving.current && owns()) writers.delete(id)
    }
  }, [])
  useEffect(() => {
    if (server.version > observed.current.version) observed.current = server
    reconcile()
  }, [server.version])
  useEffect(() => {
    if (!original && dirty.current) {
      const t = setTimeout(() => void flush(), 260)
      return () => clearTimeout(t)
    }
  }, [value])
  function clear() {
    dirty.current = false
    submitted.current = true
    stash(id, null)
  }
  function reset() {
    clear()
    if (original) go('booking/' + original.number, true)
    else if (b.phoneRole) void switchRole(b.phoneRole, route)
    else window.location.reload()
  }
  return { value, change, state, version, flush, clear, reset, message, original }
}
