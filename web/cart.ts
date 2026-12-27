import { useEffect, useRef, useState } from 'react'
import { asError, command, read } from './api'
import { type Booking, type Cart, type CartSnapshot } from './bookingTypes'
import { useApp } from './ui'
import { initialCart, retrieve, stash } from './planning'

type LocalCopy = { version: number; data: Cart }
export type CartState = ReturnType<typeof useCart>
export function useCart(server: CartSnapshot, original?: Booking) {
  const { b, go } = useApp()
  const id = original
    ? 'booking-edit-' + original.number + '-' + b.me.id + '-' + original.version
    : 'gear-draft-' + b.me.id
  const fallback = useRef(retrieve<LocalCopy>(id))
  const defaults = initialCart(b.me.profile?.org.length === 1 ? b.me.profile.org[0] : '', original)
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
  const [value, setValue] = useState<Cart>(() => ({
    ...defaults,
    ...(fallback.current?.data || server.data),
  }))
  const [state, show] = useState<'ready' | 'saved' | 'saving' | 'offline' | 'conflict' | 'invalid'>('ready')
  const [message, setMessage] = useState('')
  const live = useRef(true)
  const version = useRef(server.version)
  const latest = useRef(value)
  const dirty = useRef(!!fallback.current && !equal(fallback.current.data, server.data))
  const blocked = useRef(dirty.current && fallback.current?.version !== server.version)
  const saving = useRef<Promise<boolean> | null>(null)
  const submitted = useRef(false)
  const store = () => stash(id, { data: latest.current, version: version.current })
  const status = (next: typeof state) => {
    if (live.current) show(next)
  }
  function change(changes: Partial<Cart>) {
    const next = { ...latest.current, ...changes }
    if (equal(next, latest.current)) return
    setValue(next)
    latest.current = next
    dirty.current = true
    store()
    if (!blocked.current) status(original ? 'saved' : 'saving')
  }
  async function flush(keep = false): Promise<boolean> {
    if (blocked.current) return false
    if (original || !dirty.current || submitted.current) return true
    if (saving.current) return saving.current
    const job = async () => {
      while (dirty.current && !submitted.current) {
        const data = latest.current
        status('saving')
        try {
          const r = await command('/rental/draft', { version: version.current, data }, 'PUT', keep)
          if (submitted.current) return false
          version.current = r.version!
          if (data === latest.current) {
            dirty.current = false
            stash(id, null)
            status('saved')
          } else store()
        } catch (e) {
          const x = asError(e)
          if (x.status === 409) {
            const saved = await read<CartSnapshot>('/rental/draft').catch(() => undefined)
            if (saved && saved.data && equal(saved.data, data)) {
              version.current = saved.version
              if (data === latest.current) {
                dirty.current = false
                stash(id, null)
                status('saved')
              }
              continue
            }
            blocked.current = true
            status('conflict')
          } else {
            status(x.status && x.status < 500 ? 'invalid' : 'offline')
            if (live.current) setMessage(Object.values(x.fields)[0] || x.message)
          }
          return false
        }
      }
      return !blocked.current
    }
    saving.current = job()
    try {
      return await saving.current
    } finally {
      saving.current = null
    }
  }
  useEffect(() => {
    live.current = true
    if (blocked.current) status('conflict')
    function hide() {
      void flush(true)
    }
    function online() {
      void flush()
    }
    window.addEventListener('pagehide', hide)
    window.addEventListener('online', online)
    window.addEventListener('ob3-reconnected', online)
    return () => {
      live.current = false
      window.removeEventListener('pagehide', hide)
      window.removeEventListener('online', online)
      window.removeEventListener('ob3-reconnected', online)
      hide()
    }
  }, [])
  useEffect(() => {
    if (
      original ||
      submitted.current ||
      saving.current ||
      blocked.current ||
      server.version <= version.current
    )
      return
    if (dirty.current && !equal(server.data, latest.current)) {
      blocked.current = true
      status('conflict')
      return
    }
    version.current = server.version
    const next = { ...defaults, ...server.data }
    latest.current = next
    dirty.current = false
    setValue(next)
    stash(id, null)
    status('saved')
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
    else window.location.reload()
  }
  return { value, change, state, version, flush, clear, reset, message, original }
}
