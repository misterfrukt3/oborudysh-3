import { modelPhoto } from './modelPhoto'
import { useQuantityMotion } from './rentalMotion227'
import { accessoryReview, cameraMarks } from './own'
import { useLayoutEffect, useRef, useState } from 'react'
import {
  CalendarDays,
  Check,
  ChevronDown,
  ChevronRight,
  Layers3,
  LockKeyhole,
  Minus,
  Pencil,
  Plus,
  Trash2,
  PackageOpen,
  X,
} from 'lucide-react'
import { Button, Modal, Notice, Tag, useApp, Loading } from './ui'
import { TextField, useFilter } from './fields'
import { asError, preview } from './api'
import { firstCell, ReviewPeriod, usePlanning } from './planning'
import { GearPeriod, validGearPeriod, useGearCalendar } from './gearPeriod'
import {
  type Cart,
  type Items,
  type Model,
  type Kit,
  type GearPlan,
  type Period,
  period,
  qty,
} from './bookingTypes'

export function Quantity({
  amount,
  model,
  onChange,
  onShortage,
  detail = false,
  quick = false,
  disabled = false,
}: {
  amount: number
  model: Model
  onChange: (n: number) => void
  onShortage?: (q: number) => void
  detail?: boolean
  quick?: boolean
  disabled?: boolean
}) {
  const [edit, set] = useState<string>()
  const input = useQuantityMotion(amount)
  const available = model.allowed ? model.available : 0
  const { toast } = useApp()
  const record = onShortage && model.allowed && !disabled ? onShortage : undefined
  if (!amount && !available && record)
    return (
      <Button kind="secondary" aria-label={'Не хватает · ' + model.name} onClick={() => record(1)}>
        Не хватает
      </Button>
    )
  if (!amount)
    return (
      <Button
        kind={detail ? 'primary' : 'secondary'}
        className={quick ? 'gear-add' : ''}
        data-quantity={model.id}
        disabled={!available || disabled}
        aria-label={(detail ? 'Добавить в корзину · ' : 'Добавить · ') + model.name}
        onClick={() => onChange(1)}
      >
        {quick && !available ? <LockKeyhole size={18} /> : <Plus size={quick ? 23 : 18} />}
        {!quick && (detail ? 'Добавить в корзину' : 'Добавить')}
      </Button>
    )
  return (
    <div className="rent-counter" data-quantity={model.id}>
      <button
        aria-label={'Уменьшить · ' + model.name}
        type="button"
        disabled={disabled}
        onClick={() => {
          set(undefined)
          onChange(amount - 1)
        }}
      >
        {amount === 1 ? <Trash2 size={16} /> : <Minus size={17} />}
      </button>
      <input
        ref={input}
        aria-label={'Количество · ' + model.name}
        type="text"
        inputMode="numeric"
        disabled={disabled}
        maxLength={6}
        value={edit ?? amount}
        onChange={(e) => {
          const s = e.target.value
          if (/^\d{0,6}$/.test(s)) {
            set(s)
            if (+s > 0 && +s <= available) onChange(+s)
          } else toast('Для количества введи только цифры.')
        }}
        onBlur={() => {
          if (edit !== undefined && Number(edit) !== amount) {
            if (!+edit) toast('Укажи количество от 1 шт.')
            else if (+edit > available) {
              if (record) record(+edit)
              else if (available) toast('Можно выбрать не больше ' + available + ' шт.')
              else toast(model.reason || 'Сейчас добавить эту позицию нельзя.')
            }
          }
          set(undefined)
        }}
        onFocus={(e) => e.target.select()}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            e.currentTarget.blur()
          }
        }}
      />
      <button
        aria-label={'Увеличить · ' + model.name}
        type="button"
        disabled={disabled || (amount >= available && !record)}
        onClick={() => {
          set(undefined)
          if (amount >= available) record?.(amount + 1)
          else onChange(amount + 1)
        }}
      >
        <Plus size={18} />
      </button>
    </div>
  )
}
function PackageContents({ model, count }: { model: Model; count: number }) {
  if (!/\bamaran\s+pt4c\b/i.test(model.name + ' ' + model.full)) return null
  return (
    <small>
      В комплекте две световые трубки и одна длинная сумка.
      {count > 1 && (
        <>
          {' '}
          Всего трубок — {count * 2}, сумок — {count}.
        </>
      )}
    </small>
  )
}
const currentStock = (model: Model) =>
  model.allowed && model.availableNow !== undefined
    ? 'Сейчас свободно ' + model.availableNow + ' из ' + model.total
    : ''

export function Availability({
  model: m,
  timed,
  asked = 0,
}: {
  model: Model
  timed: boolean
  asked?: number
}) {
  const available = m.allowed ? m.available : 0
  const low = asked > available
  const now = !timed && currentStock(m)
  return (
    <div className="stack tight gear-stock" data-timed={timed}>
      <small
        className={
          low || !m.allowed || m.available === 0 || (now && m.availableNow === 0)
            ? 'qty-blocked'
            : 'qty-available'
        }
      >
        {m.reason ||
          (timed ? 'Свободно ' + m.available + ' из ' + m.total : now || 'В рентале · ' + m.total)}
      </small>
      {low && (
        <small className="qty-blocked">
          Нужно {asked} · доступно {available}
        </small>
      )}
      <PackageContents model={m} count={asked} />
    </div>
  )
}
export function CartList({
  d,
  models,
  change,
  open,
  shortage,
  stockHint,
  small = false,
}: {
  d: Cart
  models: Model[]
  change: (k: string, n: number) => void
  open?: (m: Model) => void
  shortage?: (m: Model, n: number) => void
  stockHint?: string
  small?: boolean
}) {
  const timed = validGearPeriod(d)
  return (
    <div className={'gear-list ' + (small ? 'compact' : '')}>
      {Object.entries(d.items).map(([k, q]) => {
        const m = models.find((v) => String(v.id) === k)
        const remove = () => change(k, 0)
        if (!m)
          return (
            <div key={k} className="row">
              <small>
                Модель №{k} скрыта · {q} шт.
              </small>
              <Button kind="danger" onClick={remove}>
                Убрать
              </Button>
            </div>
          )
        return (
          <div key={k} className="gear-line" data-short={!m.allowed || (!stockHint && q > m.available)}>
            <button className="mini-model" type="button" disabled={!open} onClick={() => open?.(m)}>
              <img alt="" src={modelPhoto(m)} />
              <b>{m.name}</b>
            </button>
            {stockHint ? (
              <small role="status">{stockHint}</small>
            ) : (
              <Availability model={m} timed={timed} asked={q} />
            )}
            <Quantity
              disabled={!!stockHint}
              amount={q}
              model={m}
              onChange={(n) => change(k, n)}
              onShortage={shortage ? (n) => shortage(m, n) : undefined}
            />
            {q > 1 && (
              <button type="button" className="round" aria-label={'Удалить · ' + m.name} onClick={remove}>
                <Trash2 size={16} />
              </button>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function CameraAccessories({
  cam,
  models,
  items,
  marks,
  onMarks,
  change,
}: {
  cam: Model
  models: Model[]
  items: Items
  marks: Set<string>
  onMarks: (marks: string[]) => void
  change?: (k: string, n: number) => void
}) {
  return (
    <>
      {(['lens', 'battery'] as const).map((type) => {
        const lens = type === 'lens',
          label = lens ? 'Объектив' : 'Аккумулятор',
          key = lens ? 'mount' : 'battery'
        const included = lens ? cam.lensIncluded : cam.batteryIncluded
        const target = cam[key]
        const fits = models.filter((m) => m.kind === type && target && m[key] === target)
        const selected = models.filter((m) => m.kind === type && items[m.id])
        const match = fits.some((m) => items[m.id])
        const unknown = !target || selected.some((m) => !m[key])
        const mark = type + ':' + cam.id
        const own = marks.has(mark)
        const state = included
          ? 'Входит в комплект'
          : match
            ? 'Подходит'
            : own
              ? 'Есть своё'
              : unknown
                ? 'Нет данных о совместимости'
                : selected.length
                  ? 'Крепление или тип не подходит'
                  : 'Подбери ' + target
        if (change && included && !own) return <small key={type}>{label} уже входит в комплект</small>
        return (
          <div key={type} className="stack tight gear-accessory">
            {change ? (
              <small>
                {label} · {state}
              </small>
            ) : (
              <>
                <b>
                  {lens ? 'Объектив' : 'Питание'}
                  {target && ' · ' + target}
                </b>
                <small>
                  {!included && !match && !unknown && !selected.length ? 'В комплект не входит' : state}
                </small>
              </>
            )}
            {(own || (!match && !included)) && (
              <div className="chips">
                <button
                  type="button"
                  aria-label={'Есть своё · ' + cam.name + ' · ' + label}
                  aria-pressed={own}
                  onClick={() => onMarks(own ? [...marks].filter((t) => t !== mark) : [...marks, mark])}
                >
                  {own && <Check size={16} aria-hidden="true" />}
                  Есть своё
                </button>
                {change &&
                  !own &&
                  fits.map((m) => (
                    <button
                      type="button"
                      key={m.id}
                      disabled={!m.allowed || m.available < 1}
                      onClick={() => change(String(m.id), 1)}
                    >
                      <Plus size={16} />
                      {m.name}
                    </button>
                  ))}
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}

export function Compatibility({
  models,
  d,
  ownReview,
  change,
  patch,
  collapsible = false,
}: {
  models: Model[]
  d: Cart
  ownReview?: string[]
  change: (k: string, n: number) => void
  patch: (v: Partial<Cart>) => void
  collapsible?: boolean
}) {
  const cameras = models.filter((m) => m.kind === 'camera' && d.items[m.id])
  if (!cameras.length) return null
  const marks = cameraMarks(d.own, cameras)
  const resolved = (cam: Model, type: 'lens' | 'battery') => {
    const key = type === 'lens' ? 'mount' : 'battery'
    return (
      (type === 'lens' ? cam.lensIncluded : cam.batteryIncluded) ||
      marks.has(type + ':' + cam.id) ||
      (cam[key] && models.some((m) => m.kind === type && d.items[m.id] && m[key] === cam[key]))
    )
  }
  const missing = (['lens', 'battery'] as const).filter((type) =>
    cameras.some((cam) => !resolved(cam, type)),
  )
  const reminder = accessoryReview(
    missing.filter((kind) => ownReview?.includes(kind)),
    d.own,
  )
  const contents = (
    <>
      {reminder && <Notice>{reminder} Нажми «Есть своё» у нужной камеры.</Notice>}
      {cameras.map((cam) => (
        <div className="stack tight" key={cam.id}>
          <b>{cam.name}</b>
          <CameraAccessories
            cam={cam}
            items={d.items}
            models={models}
            marks={marks}
            onMarks={(own) => patch({ own })}
            change={change}
          />
        </div>
      ))}
      <small>Подсказки не препятствуют отправке.</small>
    </>
  )
  if (collapsible) {
    const complete = !missing.length
    return (
      <details className="gear-fold gear-fit" open={!complete}>
        <summary>
          <h3>Совместимость</h3>
          {complete && (
            <span className="gear-match">
              <Check size={16} />
              Всё есть
            </span>
          )}
          <ChevronDown size={18} />
        </summary>
        <div className="stack">{contents}</div>
      </details>
    )
  }
  return (
    <div className="subcard stack">
      <h3>Совместимость</h3>
      {contents}
    </div>
  )
}

function withAmount(items: Items, id: string, value: number) {
  const next = { ...items }
  if (value) next[id] = value
  else delete next[id]
  return next
}

const capacity = (m?: Model) => (m?.allowed ? m.available : 0)
type Shortage = (m: Model, n: number) => void

function AddModel({
  models,
  items,
  change,
}: {
  models: Model[]
  items: Items
  change: (v: Items) => void
}) {
  const choices = models.filter((m) => !items[m.id])
  if (!choices.length) return null
  return (
    <label className="field">
      <span>Добавить модель</span>
      <select
        value=""
        onChange={(e) => {
          if (e.target.value) change(withAmount(items, e.target.value, 1))
        }}
      >
        <option value="">Выбери модель</option>
        {choices.map((m) => (
          <option key={m.id} value={m.id}>
            {m.category} · {m.name}
          </option>
        ))}
      </select>
    </label>
  )
}

export function SaveKit({
  items,
  close,
  existing,
  onDone,
  sharedByDefault = false,
  personalOnly = false,
}: {
  items: Items
  close: () => void
  existing?: Kit
  onDone?: () => void
  sharedByDefault?: boolean
  personalOnly?: boolean
}) {
  const { send, busy, b } = useApp()
  const catalog = usePlanning({ kind: 'equipment', view: 'kits' })
  const models = catalog.data?.models || []
  const [content, change] = useState(items)
  const [name, set] = useState(existing?.name || '')
  const [desc, describe] = useState(existing?.description || '')
  const [shared, share] = useState(existing?.shared ?? sharedByDefault)
  const [pub, publish] = useState(existing?.published ?? false)
  const [error, warn] = useState('')
  const [removing, del] = useState(false)
  const denied = shared && !b.rights.senior
  const save = async (remove = false) => {
    if (busy || denied) return
    warn('')
    const r = await send(
      '/rental/kits',
      {
        id: existing?.id,
        version: existing?.version,
        shared,
        ...(remove
          ? { remove: true }
          : {
              name,
              items: content,
              ...(shared ? { description: desc, published: pub } : {}),
            }),
      },
      {
        message: remove
          ? 'Набор удалён'
          : shared
            ? pub
              ? 'Набор опубликован'
              : 'Черновик набора сохранён'
            : 'Личный набор сохранён',
        onError: (e) => warn(Object.values(e.fields)[0] || e.message),
      },
    )
    if (r) {
      close()
      onDone?.()
    }
  }
  return (
    <Modal
      title={
        removing
          ? 'Удалить набор?'
          : existing
            ? 'Изменить набор'
            : sharedByDefault
              ? 'Создать общий набор'
              : personalOnly
                ? 'Создать набор'
                : 'Сохранить как набор'
      }
      close={() => !busy && (removing ? del(false) : close())}
    >
      {denied ? (
        <Notice tone="error">Управлять общими наборами могут только старшие администраторы.</Notice>
      ) : removing ? (
        <>
          <p>
            «{existing?.name}» исчезнет из списка{shared ? ' у всех участников' : ''}. Заявки и копии в
            корзине сохранятся.
          </p>
          <Button disabled={busy} kind="secondary" onClick={() => del(false)}>
            Оставить
          </Button>
          <Button disabled={busy} kind="danger" onClick={() => void save(true)}>
            Удалить
          </Button>
        </>
      ) : (
        <>
          <TextField label="Название набора" limit={80} value={name} onChange={set} />
          {b.rights.senior && !existing && !sharedByDefault && !personalOnly && (
            <label className="check">
              <input
                type="checkbox"
                checked={shared}
                onChange={(e) => {
                  share(e.target.checked)
                  publish(false)
                }}
              />
              Общий набор Media BMSTU
            </label>
          )}
          {shared && (
            <>
              <TextField label="Для какой съёмки" limit={400} rows={2} value={desc} onChange={describe} />
              <label className="check">
                <input type="checkbox" checked={pub} onChange={(e) => publish(e.target.checked)} />
                Опубликовать для участников
              </label>
              {!pub && <small>Набор увидят только старшие администраторы.</small>}
            </>
          )}
          <h3>
            Состав · {Object.keys(content).length} поз. · {qty(content)} шт.
          </h3>
          <small>
            Сохраняются модели и количества. Срок и доступность проверим при применении. Бронь и корзина не
            изменятся.
          </small>
          {!catalog.data ? (
            <Loading error={catalog.error} retry={catalog.retry} />
          ) : (
            <>
              {Object.entries(content).map(([id, q]) => {
                const model = models.find((m) => String(m.id) === id)
                return (
                  <div key={id} className="stack tight">
                    <b>
                      {model?.name || 'Модель №' + id + ' скрыта'} · {q} шт.
                    </b>
                    {model && (
                      <>
                        <PackageContents model={model} count={q} />
                        {(!model.allowed || q > model.total) && (
                          <small>{model.reason || 'В рентале · ' + model.total}</small>
                        )}
                        <Quantity
                          amount={q}
                          model={{ ...model, allowed: shared || model.allowed, available: model.total }}
                          disabled={busy}
                          onChange={(n) => change(withAmount(content, id, n))}
                        />
                      </>
                    )}
                    {(!model || q > 1) && (
                      <Button
                        kind="plain"
                        disabled={busy}
                        onClick={() => change(withAmount(content, id, 0))}
                      >
                        Убрать из набора
                      </Button>
                    )}
                  </div>
                )
              })}
              <AddModel
                models={models.filter((m) => m.total && (shared || m.allowed))}
                items={content}
                change={change}
              />
            </>
          )}
          <Button
            disabled={busy || !name.trim() || !qty(content) || !catalog.data}
            onClick={() => void save()}
          >
            Сохранить
          </Button>
          {existing && (
            <Button kind="danger" disabled={busy} onClick={() => del(true)}>
              Удалить набор
            </Button>
          )}
        </>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </Modal>
  )
}

function kitStock(models: GearPlan['models'], items: Items) {
  const index = new Map(models.map((m) => [String(m.id), m]))
  return JSON.stringify(
    Object.keys(items).map((id) => {
      const m = index.get(id)
      return m ? [id, m.name, m.allowed, m.total, m.available ?? m.total] : [id]
    }),
  )
}

// Only the missing amount is replaced. Lines already in the cart never shrink
// during a merge, even if they became unavailable after a change of dates.
function KitPreview({
  pick,
  models: initial,
  d,
  patch,
  done,
  exclude,
  pending: loading,
  retryStock,
  shortageFor,
  close,
  edit,
}: Omit<KitProps, 'kits'> & {
  pick: Kit
  close: () => void
  edit: () => void
}) {
  const { b } = useApp()
  const [draft, setDraft] = useState(pick.items)
  const [mode, choose] = useState<'merge' | 'replace'>()
  const [checking, check] = useState(false)
  const [error, warn] = useState('')
  // Only applying a kit writes the cart. A date check can be cancelled even
  // after editing a copy or selecting how to merge it.
  const [chosen, setChosen] = useState<Period>()
  const [editing, setEditing] = useState<Period>()
  const current = chosen ?? { start: d.start, end: d.end }
  const value = editing ?? current
  const calendar = useGearCalendar(value, (v) => setEditing((old) => ({ ...(old || current), ...v })))
  const timed = validGearPeriod(value)
  const shortage = shortageFor(value)
  const nonempty = qty(d.items) > 0
  const needsChoice = nonempty && !mode
  const merge = nonempty && mode === 'merge'
  const original: Items = merge ? d.items : {}
  const full = { ...original }
  for (const [id, q] of Object.entries(draft)) full[id] = (original[id] || 0) + q
  const request = {
    view: 'kits',
    kind: 'equipment',
    responsible: d.responsible,
    exclude,
    items: full,
    ...(timed ? { start: value.start, end: value.end } : {}),
    ...(editing ? { month: firstCell(calendar.grid.month) } : {}),
  }
  const query = usePlanning<GearPlan>(editing || chosen ? request : null)
  const models = query.data?.models.map((m) => ({ ...m, available: m.available ?? m.total })) || initial
  const plan = query.data && { ...query.data, models }
  const pending = loading || query.pending || !!query.error
  const modelFor = (id: string) => models.find((m) => String(m.id) === id)
  const partial = { ...original }
  for (const [id, q] of Object.entries(draft)) {
    const before = original[id] || 0
    const accepted = Math.min(q, Math.max(0, capacity(modelFor(id)) - before))
    if (accepted) partial[id] = before + accepted
  }
  const short = Object.keys(full).filter((id) => full[id] > capacity(modelFor(id)))
  const blocked = Object.keys(draft).some((id) => !modelFor(id)?.allowed)
  const adding = qty(partial) - qty(original)
  const disabled = pending || checking || !qty(draft) || needsChoice
  const changed = useRef('')
  // An unrelated booking also changes the global revision. Compare the user's
  // actual selection and the affected models instead of cancelling a valid tap.
  const stock = kitStock(models, full)
  const snapshot = JSON.stringify([
    b.me.id,
    b.me.profileVersion,
    b.training?.generation,
    b.rights,
    d,
    value,
    editing,
    mode,
    draft,
    exclude,
    stock,
  ])
  useLayoutEffect(() => {
    changed.current = snapshot
    return () => {
      changed.current = ''
    }
  }, [snapshot])
  const apply = async (onlyAvailable: boolean) => {
    if (disabled || (onlyAvailable ? !adding : blocked)) return
    const unavailable = 'Набор изменён или больше не доступен. Открой список заново. Корзина не изменена.'
    check(true)
    warn('')
    try {
      const currentPlan = await preview<GearPlan>({ ...request, kit: pick.id })
      if (!changed.current) return
      if (currentPlan.kitVersion !== pick.version) {
        warn(unavailable)
        return
      }
      if (changed.current !== snapshot || kitStock(currentPlan.models, full) !== stock) {
        if (chosen) query.retry()
        else retryStock()
        warn('Данные обновились. Проверь состав ещё раз.')
        return
      }
      for (const id of short) {
        const m = modelFor(id)
        if (m?.allowed && draft[id] && timed) shortage?.(m, full[id])
      }
      patch({ items: onlyAvailable ? partial : full, kit: pick.id, ...current })
      close()
      done(current)
    } catch (e) {
      const failure = asError(e)
      warn(failure.status === 404 ? unavailable : failure.message)
    } finally {
      check(false)
    }
  }

  const retry = query.error && (
    <Notice tone="error">
      {query.error}
      <Button kind="secondary" onClick={query.retry}>
        Проверить ещё раз
      </Button>
    </Notice>
  )
  if (editing)
    return (
      <Modal key="period" title="Срок выдачи" close={() => setEditing(undefined)}>
        <b>
          {pick.name} · {qty(full)} шт.
        </b>
        <GearPeriod
          calendar={calendar}
          plan={plan}
          pending={pending}
          error={query.error}
          bad={!!short.length}
          empty={!qty(full)}
        >
          {retry}
          {timed &&
            !pending &&
            short.map((id) => (
              <small className="qty-blocked" key={id}>
                {modelFor(id)?.name || 'Модель недоступна'} · нужно {full[id]}, доступно{' '}
                {capacity(modelFor(id))}
              </small>
            ))}
          <Button
            disabled={!timed || pending || plan?.code === 'SCHEDULE'}
            onClick={() => {
              setChosen(editing)
              setEditing(undefined)
            }}
          >
            Вернуться к набору
          </Button>
          <Button kind="plain" onClick={() => setEditing(undefined)}>
            Отмена
          </Button>
        </GearPeriod>
      </Modal>
    )

  return (
    <Modal key="kit" title={pick.name} close={close}>
      {pick.description && <p>{pick.description}</p>}
      {!timed && (
        <small>
          Наличие проверим после выбора дат. Пока можно добавить и те экземпляры, которые сейчас заняты.
        </small>
      )}
      <ReviewPeriod
        value={current}
        label={timed ? 'Изменить' : 'Проверить наличие на дату'}
        choose={() => {
          if (!checking) {
            calendar.reset(current)
            setEditing(current)
          }
        }}
      />
      {retry}
      {query.pending && <small role="status">Проверяем доступность…</small>}
      {timed && !pending && plan?.error && <Notice>{plan.error}</Notice>}
      {nonempty && (
        <>
          <b>В корзине · {qty(d.items)} шт.</b>
          <div className="chips">
            <button type="button" aria-pressed={merge} onClick={() => choose('merge')}>
              Добавить к текущему
            </button>
            <button type="button" aria-pressed={mode === 'replace'} onClick={() => choose('replace')}>
              Заменить состав
            </button>
          </div>
          {needsChoice && <small>Выбери, что сделать с текущим составом.</small>}
        </>
      )}
      <h3>
        {needsChoice ? 'Состав набора' : 'Итоговый состав'} · {qty(full)} шт.
      </h3>
      {Object.entries(full).map(([id, total]) => {
        const m = modelFor(id)
        const before = original[id] || 0
        const part = draft[id] || 0
        const available = capacity(m)
        const remaining = Math.max(0, available - before)
        const missing = Math.max(0, part - remaining)
        const substitutes = missing
          ? models.filter((alt) => {
              if (String(alt.id) === id || capacity(alt) <= (full[alt.id] || 0)) return false
              if (!m) return true
              if (m.category !== alt.category || m.kind !== alt.kind) return false
              if (m.kind === 'lens') return !!m.mount && m.mount === alt.mount
              if (m.kind === 'battery') return !!m.battery && m.battery === alt.battery
              return true
            })
          : []
        return (
          <div key={id} className="gear-line" data-short={total > available}>
            <div className="stack tight">
              <b>{m?.name || 'Модель №' + id + ' скрыта'}</b>
              {merge && (
                <small>
                  В корзине {before} + из набора {part}
                </small>
              )}
              <small className={total > available ? 'qty-blocked' : 'qty-available'}>
                Нужно {total} · {timed || !m?.allowed ? 'доступно' : 'в рентале'} {available}
              </small>
              {!timed && m && currentStock(m) && (
                <small className={m.availableNow ? 'qty-available' : 'qty-blocked'}>
                  {currentStock(m)}
                </small>
              )}
              {m?.reason && <small className="qty-blocked">{m.reason}</small>}
              {m && <PackageContents model={m} count={total} />}
              {part > 0 && (
                <>
                  {m && (
                    <Quantity
                      amount={part}
                      model={{ ...m, available: remaining }}
                      disabled={checking}
                      onChange={(n) => setDraft(withAmount(draft, id, n))}
                      onShortage={shortage && !pending ? (n) => shortage(m, n + before) : undefined}
                    />
                  )}
                  {(!m || part > 1) && (
                    <Button
                      kind="plain"
                      disabled={checking}
                      onClick={() => setDraft(withAmount(draft, id, 0))}
                    >
                      Убрать из копии
                    </Button>
                  )}
                  {missing > 0 &&
                    (substitutes.length ? (
                      <label className="field">
                        <span>Подобрать замену · {missing} шт.</span>
                        <select
                          aria-label={'Замена · ' + (m?.name || id)}
                          value=""
                          disabled={checking}
                          onChange={(e) => {
                            const alt = modelFor(e.target.value)
                            if (!alt) return
                            const moved = Math.min(missing, capacity(alt) - (full[alt.id] || 0))
                            const next = withAmount(draft, id, part - moved)
                            setDraft(withAmount(next, String(alt.id), (draft[alt.id] || 0) + moved))
                          }}
                        >
                          <option value="">Выбери другую модель</option>
                          {substitutes.map((alt) => (
                            <option key={alt.id} value={alt.id}>
                              {alt.name} · заменить {Math.min(missing, capacity(alt) - (full[alt.id] || 0))}{' '}
                              шт.
                            </option>
                          ))}
                        </select>
                      </label>
                    ) : (
                      <small>Подходящей свободной замены нет. Можно выбрать другую модель вручную.</small>
                    ))}
                </>
              )}
            </div>
          </div>
        )
      })}
      <AddModel
        models={models.filter((m) => capacity(m) > (original[m.id] || 0))}
        items={draft}
        change={setDraft}
      />
      {short.length > 0 && (
        <Notice>
          {blocked
            ? 'Скрытые позиции и модели с ограничением нужно убрать или заменить.'
            : 'Часть техники недоступна. До отправки измени количество или срок.'}
          {merge && ' Позиции из корзины сохранятся.'}
          {adding < qty(draft) && ' Из набора можно добавить ' + adding + ' из ' + qty(draft) + ' шт.'}
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <Button disabled={disabled || blocked} onClick={() => void apply(false)}>
        <PackageOpen size={18} />
        Добавить в корзину
      </Button>
      {adding < qty(draft) && (
        <Button kind="secondary" disabled={disabled || !adding} onClick={() => void apply(true)}>
          Добавить доступное
        </Button>
      )}
      {(!pick.shared || b.rights.senior) && (
        <Button kind="secondary" disabled={checking} onClick={edit}>
          <Check size={18} />
          Изменить сам набор
        </Button>
      )}
      <Button kind="plain" onClick={close}>
        Отмена
      </Button>
    </Modal>
  )
}

type KitProps = {
  kits: Kit[]
  d: Cart
  models: Model[]
  patch: (d: Partial<Cart>) => void
  done: (value: Period) => void
  exclude?: number
  pending: boolean
  retryStock: () => void
  shortageFor: (value: Period) => Shortage | undefined
}

function KitDates({
  d,
  exclude,
  choose,
  close,
}: {
  d: Cart
  exclude?: number
  choose: (value: Period) => void
  close: () => void
}) {
  const [value, set] = useState<Period>({ start: d.start, end: d.end })
  const calendar = useGearCalendar(value, (change) => set((current) => ({ ...current, ...change })))
  const valid = validGearPeriod(value)
  const info = usePlanning({
    kind: 'equipment',
    view: 'cart',
    responsible: d.responsible,
    exclude,
    month: firstCell(calendar.grid.month),
    ...(valid ? value : {}),
  })
  return (
    <Modal title="Срок для проверки наборов" close={close}>
      <GearPeriod
        calendar={calendar}
        plan={info.data}
        pending={info.pending}
        error={info.error}
        empty
        bad={false}
      >
        {info.error && (
          <Notice tone="error">
            {info.error}
            <Button kind="secondary" onClick={info.retry}>
              Повторить
            </Button>
          </Notice>
        )}
        <Button
          disabled={!valid || info.pending || !!info.error || !!info.data?.error}
          onClick={() => choose(value)}
        >
          Проверить наборы
        </Button>
        <Button kind="plain" onClick={close}>
          Отмена
        </Button>
      </GearPeriod>
    </Modal>
  )
}

export function KitList({
  kits,
  choosePeriod,
  previewPeriod,
  ...props
}: KitProps & {
  choosePeriod: (value: Period | undefined) => void
  previewPeriod?: Period
}) {
  const { b } = useApp()
  const [pick, show] = useState<Kit>()
  const [edit, setEdit] = useState<Kit | 'new' | 'personal'>()
  const [dates, openDates] = useState(false)
  const [own, toggle] = useFilter('catalog.kits.' + b.me.id, false)
  const visible = kits.filter((k) => k.shared !== own)
  const timed = validGearPeriod(props.d)
  const byId = new Map(props.models.map((m) => [String(m.id), m]))
  const createPersonal = (
    <Button onClick={() => setEdit('personal')}>
      <Plus size={19} /> Создать набор
    </Button>
  )
  return (
    <div className="stack gear-templates">
      <div className="tab-strip gear-kit-tabs" role="group" aria-label="Наборы техники">
        <button aria-pressed={own} onClick={() => toggle(true)}>
          Мои наборы
        </button>
        <button aria-pressed={!own} onClick={() => toggle(false)}>
          Media BMSTU
        </button>
      </div>
      <div className="gear-kit-tools">
        <div className="gear-kit-period">
          <button type="button" className="textlink" onClick={() => openDates(true)}>
            <CalendarDays size={19} />
            {timed ? period(props.d) : 'Указать срок'}
            {timed && <Pencil size={16} />}
          </button>
          {previewPeriod && (
            <button
              className="round"
              type="button"
              aria-label="Сбросить выбранный срок"
              onClick={() => choosePeriod(undefined)}
            >
              <X size={18} />
            </button>
          )}
        </div>
        {own && visible.length > 0 && createPersonal}
        {!own && b.rights.senior && (
          <Button kind="secondary" onClick={() => setEdit('new')}>
            <Plus size={18} />
            Создать общий набор
          </Button>
        )}
      </div>
      {previewPeriod && <small>Даты в корзине изменятся только после добавления набора.</small>}
      {!own && visible.length > 0 && (
        <p className="gear-kit-hint">
          Примеры для разных съёмок. Перед отправкой можно поменять модели и количество.
        </p>
      )}
      {!visible.length && (
        <section className="panel stack gear-kit-empty">
          <span className="glyph">
            <Layers3 size={24} />
          </span>
          <h2>{own ? 'Сохрани свой первый набор' : 'Общих наборов пока нет.'}</h2>
          {own && (
            <>
              <p>В наборе сохраняются модели и количество. Даты выберешь при бронировании.</p>
              {createPersonal}
            </>
          )}
        </section>
      )}
      {own && !visible.length && (
        <p className="gear-kit-hint">
          Личные наборы видны только тебе. Состав можно сохранить и из корзины.
        </p>
      )}
      <div className="kit-grid" aria-busy={props.pending}>
        {visible.map((k) => (
          <button key={k.id} className="panel stack kit-card" onClick={() => show(k)}>
            <div className="kit-art">
              {Object.keys(k.items)
                .slice(0, 3)
                .map((id) => {
                  const photo = modelPhoto(byId.get(id))
                  return (
                    <span key={id}>
                      <img
                        alt=""
                        src={photo}
                        title={photo.startsWith('/art/equipment-') ? 'Иллюстрация' : undefined}
                      />
                    </span>
                  )
                })}
            </div>
            <div className="row">
              <h2>{k.name}</h2>
              <ChevronRight size={20} />
            </div>
            {k.description && <p>{k.description}</p>}
            <div className="kit-summary">
              <span>
                {Object.keys(k.items).length} поз. · {qty(k.items)} шт.
              </span>
              {k.shared && !k.published && <Tag>Черновик</Tag>}
              {!timed ? (
                <small>Нужны даты</small>
              ) : (
                <small>
                  {props.pending
                    ? 'Проверяем наличие…'
                    : Object.entries(k.items).every(([id, q]) => capacity(byId.get(id)) >= q)
                      ? 'Весь набор доступен'
                      : 'Проверь доступность позиций'}
                </small>
              )}
            </div>
          </button>
        ))}
      </div>
      {dates && (
        <KitDates
          d={props.d}
          exclude={props.exclude}
          choose={(v) => {
            choosePeriod(v)
            openDates(false)
          }}
          close={() => openDates(false)}
        />
      )}
      {pick && (
        <KitPreview
          {...props}
          pick={pick}
          close={() => show(undefined)}
          edit={() => {
            setEdit(pick)
            show(undefined)
          }}
        />
      )}
      {edit && (
        <SaveKit
          items={typeof edit === 'string' ? {} : edit.items}
          existing={typeof edit === 'string' ? undefined : edit}
          sharedByDefault={edit === 'new'}
          personalOnly={edit === 'personal'}
          close={() => setEdit(undefined)}
        />
      )}
    </div>
  )
}
