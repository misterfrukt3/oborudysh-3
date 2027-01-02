import { useLayoutEffect, useRef, useState } from 'react'
import { asError, preview } from './api'
import type { Cart, GearPlan, Items, Model } from './bookingTypes'
import { validGearPeriod } from './gearPeriod'
import { useApp } from './ui'

function fits(source: Model | undefined, target: Model, models: Model[], items: Items) {
  // A retired kit line can still be substituted explicitly by its owner.
  if (!source) return true
  if (source.category !== target.category || source.kind !== target.kind) return false
  if (source.kind === 'lens') return !!source.mount && source.mount === target.mount
  if (source.kind === 'battery') return !!source.battery && source.battery === target.battery
  if (source.kind !== 'camera') return true
  // Keep the selected accessories that fit this camera usable after the swap.
  return !models.some((m) => {
    if (!items[m.id]) return false
    const key = m.kind === 'lens' ? 'mount' : m.kind === 'battery' ? 'battery' : undefined
    return key && m[key] && m[key] === source[key] && target[key] !== m[key]
  })
}

function choices(models: Model[], items: Items, id: string, missing: number) {
  const source = models.find((m) => String(m.id) === id)
  return models.flatMap((m) => {
    const n = Math.min(missing, m.available - (items[m.id] || 0))
    return m.allowed && String(m.id) !== id && n > 0 && fits(source, m, models, items) ? [{ m, n }] : []
  })
}

export function Replacement({
  model,
  id,
  missing,
  models,
  items,
  disabled,
  choose,
}: {
  model?: Model
  id: string
  missing: number
  models: Model[]
  items: Items
  disabled: boolean
  choose: (target: Model, count: number) => void
}) {
  const options = choices(models, items, id, missing)
  return options.length ? (
    <label className="field gear-replacement">
      <span>Подобрать замену · {missing} шт.</span>
      <select
        aria-label={'Замена · ' + (model?.name || id)}
        value=""
        disabled={disabled}
        onChange={(e) => {
          const selected = options.find(({ m }) => String(m.id) === e.target.value)
          if (selected) choose(selected.m, selected.n)
        }}
      >
        <option value="">Выбери другую модель</option>
        {options.map(({ m, n }) => (
          <option key={m.id} value={m.id}>
            {m.name} · заменить {n} шт.
          </option>
        ))}
      </select>
    </label>
  ) : (
    <small className="gear-replacement">
      Подходящей свободной замены нет. Можно выбрать другую модель вручную.
    </small>
  )
}

export function useCartReplacement(
  cart: Cart,
  exclude: number | undefined,
  blocked: boolean,
  displayed: Model[],
  apply: (items: Items) => void,
  retry: () => void,
) {
  const { b, toast, route } = useApp()
  const [checking, setChecking] = useState(false)
  const pending = useRef(false)
  const latest = useRef<{ snapshot: string; revision: number; models: Model[] } | null>(null)
  const snapshot = JSON.stringify([
    b.me.id,
    b.me.profileVersion,
    b.rights,
    b.training?.generation,
    route,
    cart,
    exclude,
    blocked,
  ])
  useLayoutEffect(() => {
    latest.current = { snapshot, revision: b.revision, models: displayed }
    return () => {
      latest.current = null
    }
  })
  const replace = async (source: Model, target: Model, count: number) => {
    if (pending.current || blocked) return
    pending.current = true
    setChecking(true)
    const { items, responsible, start, end } = cart
    const id = String(source.id)
    try {
      // Validate the exact advertised move. Never silently take more or fewer
      // units if another booking landed while the native picker was open.
      const matches = (models: Model[]) => {
        const original = models.find((m) => m.id === source.id)
        const missing = items[id] - (original?.allowed ? original.available : 0)
        return (
          original &&
          original.name === source.name &&
          choices(models, items, id, missing).some(
            ({ m, n }) => m.id === target.id && m.name === target.name && n === count,
          )
        )
      }
      const check = () =>
        preview<GearPlan>({
          kind: 'equipment',
          view: 'cart',
          items,
          responsible,
          exclude,
          ...(validGearPeriod(cart) ? { start, end } : {}),
        })
      let revision = b.revision
      let current = await check()
      // A newer push may have arrived after the server read the stock. Retry
      // once if the choice is still on screen, then ask for another selection.
      if (
        latest.current?.snapshot === snapshot &&
        latest.current.revision !== revision &&
        matches(latest.current.models)
      ) {
        revision = latest.current.revision
        current = await check()
      }
      if (!latest.current) return
      const models = current.models.map((m) => ({ ...m, available: m.available ?? m.total }))
      if (
        latest.current.snapshot !== snapshot ||
        latest.current.revision !== revision ||
        !matches(latest.current.models) ||
        !matches(models)
      ) {
        retry()
        toast('Состав или наличие изменились. Проверь корзину ещё раз.')
        return
      }
      const next = { ...items, [id]: items[id] - count, [target.id]: (items[target.id] || 0) + count }
      if (!next[id]) delete next[id]
      apply(next)
      toast('Замена · ' + target.name + ' · ' + count + ' шт.')
    } catch (e) {
      if (latest.current?.snapshot === snapshot) toast(asError(e).message + ' Корзина не изменена.')
    } finally {
      pending.current = false
      setChecking(false)
    }
  }
  return { checking, replace }
}
