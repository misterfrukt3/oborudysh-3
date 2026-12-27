import { useState } from 'react'
import { Check, ChevronRight, Minus, Plus, Trash2, PackageOpen } from 'lucide-react'
import { Button, Modal, Notice, Tag, useApp } from './ui'
import { TextField } from './fields'
import { type Cart, type Items, type Model, type Kit, qty } from './bookingTypes'

export function Quantity({
  amount,
  model,
  onChange,
  onShortage,
  disabled = false,
}: {
  amount: number
  model: Model
  onChange: (n: number) => void
  onShortage?: (q: number) => void
  disabled?: boolean
}) {
  const [edit, set] = useState<string>()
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
        kind="secondary"
        disabled={!available || disabled}
        aria-label={'Добавить · ' + model.name}
        onClick={() => onChange(1)}
      >
        <Plus size={18} />
        Добавить
      </Button>
    )
  return (
    <div className="rent-counter">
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
          if (edit && Number(edit) > available && Number(edit) !== amount) record?.(Number(edit))
          if (edit !== undefined && (!+edit || +edit > available))
            toast('Проверь количество. Свободно ' + available + '.')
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
export function Availability({
  model: m,
  timed,
  asked = 0,
}: {
  model: Model
  timed: boolean
  asked?: number
}) {
  const low = asked > m.available
  return (
    <div className="stack tight">
      <small className={low || !m.allowed || m.available === 0 ? 'qty-blocked' : 'qty-available'}>
        {m.reason || (timed ? 'Свободно ' + m.available + ' из ' + m.total : 'В рентале · ' + m.total)}
      </small>
      {low && (
        <small className="qty-blocked">
          Нужно {asked} · доступно {m.available}
        </small>
      )}
    </div>
  )
}
export function CartList({
  d,
  models,
  change,
  open,
  shortage,
  small = false,
}: {
  d: Cart
  models: Model[]
  change: (k: string, n: number) => void
  open?: (m: Model) => void
  shortage?: (m: Model, n: number) => void
  small?: boolean
}) {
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
          <div key={k} className="gear-line" data-short={!m.allowed || q > m.available}>
            <button className="mini-model" type="button" disabled={!open} onClick={() => open?.(m)}>
              <img alt="" src={m.photo} />
              <b>{m.name}</b>
            </button>
            <Availability model={m} timed={!!(d.start && d.end)} asked={q} />
            <Quantity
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

export function Compatibility({
  models,
  d,
  change,
  patch,
}: {
  models: Model[]
  d: Cart
  change: (k: string, n: number) => void
  patch: (v: Partial<Cart>) => void
}) {
  const cameras = models.filter((m) => m.kind === 'camera' && d.items[m.id])
  if (!cameras.length) return null
  return (
    <div className="subcard stack">
      <h3>Совместимость</h3>
      {cameras.map((cam) => (
        <div className="stack tight" key={cam.id}>
          <b>{cam.name}</b>
          {(['lens', 'battery'] as const).map((type) => {
            const lens = type === 'lens',
              label = lens ? 'Объектив' : 'Аккумулятор',
              key = lens ? 'mount' : 'battery'
            if (lens ? cam.lensIncluded : cam.batteryIncluded)
              return <small key={type}>{label} уже входит в комплект</small>
            const target = cam[key]
            const fits = models.filter((m) => m.kind === type && target && m[key] === target)
            const selected = models.filter((m) => m.kind === type && d.items[m.id])
            const match = fits.some((m) => d.items[m.id])
            const unknown = !target || selected.some((m) => !m[key])
            const own = d.own?.includes(type)
            return (
              <div key={type} className="stack tight">
                <small>
                  {label} ·{' '}
                  {match
                    ? 'Подходит'
                    : own
                      ? 'Есть своё'
                      : unknown
                        ? 'Нет данных о совместимости'
                        : selected.length
                          ? 'Крепление или тип не подходит'
                          : 'Подбери ' + target}
                </small>
                {!match && (
                  <div className="chips">
                    <button
                      type="button"
                      aria-pressed={own}
                      onClick={() =>
                        patch({ own: own ? d.own.filter((t) => t !== type) : [...(d.own || []), type] })
                      }
                    >
                      Есть своё
                    </button>
                    {!own &&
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
        </div>
      ))}
      <small>Подсказки не препятствуют отправке.</small>
    </div>
  )
}

export function SaveKit({
  items,
  close,
  existing,
  onDone,
}: {
  items: Items
  close: () => void
  existing?: Kit
  onDone?: () => void
}) {
  const { send, busy, b } = useApp()
  const [name, set] = useState(existing?.name || ''),
    [desc, describe] = useState(existing?.description || '')
  const [shared, share] = useState(existing?.shared || false),
    [pub, publish] = useState(existing?.published ?? true)
  const [error, warn] = useState('')
  const save = async (remove = false) => {
    const r = await send(
      '/rental/kits',
      {
        id: existing?.id,
        version: existing?.version,
        name,
        description: desc,
        shared,
        published: shared && pub,
        items,
        remove,
      },
      {
        message: remove ? 'Набор удалён' : 'Состав набора сохранён',
        onError: (e) => warn(Object.values(e.fields)[0] || e.message),
      },
    )
    if (r) {
      close()
      onDone?.()
    }
  }
  const [removing, del] = useState(false)
  return (
    <Modal
      title={removing ? 'Удалить набор?' : existing ? 'Изменить набор' : 'Сохранить как набор'}
      close={() => !busy && close()}
    >
      {removing ? (
        <>
          <p>«{name}» исчезнет из списка. Заявки и копии в корзине сохранятся.</p>
          <Button disabled={busy} kind="secondary" onClick={() => del(false)}>
            Оставить
          </Button>
          <Button disabled={busy} kind="danger" onClick={() => void save(true)}>
            Удалить
          </Button>
        </>
      ) : (
        <>
          <p>
            {Object.keys(items).length} поз. · {qty(items)} шт. Сохраняется только состав.
          </p>
          <TextField label="Название набора" limit={80} value={name} onChange={set} />
          {b.rights.senior && !existing && (
            <label className="check">
              <input type="checkbox" checked={shared} onChange={(e) => share(e.target.checked)} />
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
            </>
          )}
          <Button disabled={busy || !name.trim()} onClick={() => void save()}>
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

export function KitList({
  kits,
  d,
  models,
  patch,
  done,
}: {
  kits: Kit[]
  d: Cart
  models: Model[]
  patch: (d: Partial<Cart>) => void
  done: () => void
}) {
  const { b } = useApp()
  const [pick, show] = useState<Kit>(),
    [edit, setEdit] = useState<Kit>()
  const [draft, setDraft] = useState<Items>({})
  const [merge, join] = useState(false)
  const [own, toggle] = useState(false)
  const shared = kits.filter((k) => k.shared !== own)
  const quantities = { ...(merge ? d.items : {}) }
  for (const [k, v] of Object.entries(draft)) quantities[k] = (quantities[k] || 0) + v
  const missing = (k: string) => {
    const m = models.find((x) => String(x.id) === k)
    return !m?.allowed || m.available < quantities[k]
  }
  const short = Object.keys(quantities).some(missing)
  const apply = (availableOnly: boolean) => {
    const final = { ...quantities }
    if (availableOnly)
      for (const k of Object.keys(final)) {
        const m = models.find((x) => String(x.id) === k)
        if (missing(k)) {
          const v = Math.max(merge ? d.items[k] || 0 : 0, m?.allowed ? m.available : 0)
          if (v) final[k] = v
          else delete final[k]
        }
      }
    if (!qty(final)) return
    patch({ items: final, kit: pick?.id })
    show(undefined)
    done()
  }
  return (
    <div className="stack">
      <div className="tab-strip">
        <button aria-pressed={!own} onClick={() => toggle(false)}>
          Общие
        </button>
        <button aria-pressed={own} onClick={() => toggle(true)}>
          Мои наборы
        </button>
      </div>
      {!shared.length && <Notice>Собери комплект и выбери «Сохранить как набор» в корзине.</Notice>}
      <div className="kit-grid">
        {shared.map((k) => (
          <button
            key={k.id}
            className="panel stack kit-card"
            onClick={() => {
              show(k)
              setDraft(k.items)
              join(false)
            }}
          >
            <div className="row">
              <h2>{k.name}</h2>
              <ChevronRight />
            </div>
            <p>{k.description}</p>
            <div className="kit-art">
              {Object.keys(k.items)
                .slice(0, 4)
                .map((id) => (
                  <img
                    key={id}
                    alt=""
                    src={models.find((m) => String(m.id) === id)?.photo || '/art/equipment-other.svg'}
                  />
                ))}
            </div>
            <div className="tags">
              <Tag>{qty(k.items)} шт.</Tag>
              {k.shared && !k.published && <Tag>Черновик</Tag>}
            </div>
          </button>
        ))}
      </div>
      {pick && (
        <Modal title={pick.name} close={() => show(undefined)}>
          {!d.start || !d.end ? <Notice>Наличие проверим, когда выберешь срок.</Notice> : null}
          <CartList
            d={{ ...d, items: draft }}
            models={models}
            change={(id, n) => {
              const next = { ...draft }
              if (n) next[id] = n
              else delete next[id]
              setDraft(next)
            }}
          />
          {qty(d.items) > 0 && (
            <div className="chips">
              <button aria-pressed={merge} onClick={() => join(true)}>
                Добавить к текущему
              </button>
              <button aria-pressed={!merge} onClick={() => join(false)}>
                Заменить состав
              </button>
            </div>
          )}
          {short && (
            <Notice>
              В итоговом составе не хватает{' '}
              {Object.keys(quantities)
                .filter(missing)
                .map(
                  (k) =>
                    (models.find((m) => String(m.id) === k)?.name || 'Модель №' + k) +
                    ' × ' +
                    quantities[k],
                )
                .join(', ')}
              . Можно оставить их в корзине и скорректировать срок.
            </Notice>
          )}
          <Button disabled={!qty(draft)} onClick={() => apply(false)}>
            <PackageOpen size={18} />
            {merge ? 'Добавить к комплекту' : 'В корзину'}
          </Button>
          {short && (
            <Button kind="secondary" onClick={() => apply(true)}>
              Добавить доступное
            </Button>
          )}
          {(!pick.shared || b.rights.senior) && (
            <Button
              kind="secondary"
              onClick={() => {
                setEdit(pick)
                show(undefined)
              }}
            >
              <Check size={18} />
              Изменить сам набор
            </Button>
          )}
          <Button kind="plain" onClick={() => show(undefined)}>
            Отмена
          </Button>
        </Modal>
      )}
      {edit && <SaveKit items={draft} existing={edit} close={() => setEdit(undefined)} />}
    </div>
  )
}
