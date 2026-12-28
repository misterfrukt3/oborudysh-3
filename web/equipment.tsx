import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, CalendarDays, Camera, Check, ChevronRight, Layers3, ShoppingBag } from 'lucide-react'
import { date, Button, Loading, Notice, PageTitle, Tag, useApp, useLoad, focusField } from './ui'
import {
  type Booking,
  type Cart,
  type CartSnapshot,
  cartDraft,
  type Kit,
  type Model,
  type Period,
  day,
  type GearPlan,
  qty,
  time,
} from './bookingTypes'
import { TextField, useFilter } from './fields'
import { Availability, CartList, Compatibility, KitList, Quantity, SaveKit } from './gearParts'
import { command } from './api'
import { GearPeriod, periodProblem, validGearPeriod, useGearCalendar } from './gearPeriod'
import { useCart } from './cart'
import {
  EventFields,
  firstCell,
  MonthGrid,
  PlanNotices,
  ReviewChange,
  ReviewPeriod,
  usePlanning,
} from './planning'

const purposes = ['Интервью', 'Видео', 'Фото', 'Подкаст', 'Трансляция', 'Другое']
const empty = { version: 0, data: null, updated: null }
function modelRows(data?: GearPlan): Model[] {
  return (data?.models || []).map((m) => ({ ...m, available: m.available ?? m.total }))
}

type CatalogRequest = {
  kind: 'equipment'
  view: 'catalog'
  q: string
  category: string
  start?: string
  end?: string
  exclude?: number
  responsible: boolean
}

// The first page carries the cart. Additional pages hold only their own rows
// and can be reloaded independently when reopening the catalog.
function CatalogPage({
  request,
  number,
  render,
}: {
  request: CatalogRequest
  number: number
  render: (model: Model) => ReactNode
}) {
  const part = usePlanning<GearPlan>({ ...request, page: number })
  if (!part.data) return <Loading error={part.error} retry={part.retry} />
  return <>{modelRows(part.data).map(render)}</>
}

export default function Gear({ original, stale }: { original?: Booking; stale?: boolean }) {
  const { b } = useApp()
  const server = useLoad<CartSnapshot>(original ? null : '/rental/draft', b.revision)
  if (!original && !server.data) return <Loading error={server.error} retry={server.retry} />
  return (
    <GearForm
      stale={stale}
      key={original?.number || b.me.id}
      server={server.data || empty}
      original={original}
    />
  )
}

function GearForm({
  original,
  server,
  stale,
}: {
  original?: Booking
  server: CartSnapshot
  stale?: boolean
}) {
  const { route, go, b, send, busy, back, toast } = useApp()
  const [step, stage] = useState('gear-cart')
  const page = original ? step : route
  const kitList = useLoad<{ items: Kit[] }>(page === 'kits' ? '/rental/kits' : null, b.revision)
  const [kit, saveKit] = useState(false)
  const [removed, undo] = useState<{ id: string; count: number; name: string }>()
  const [sort, setSort] = useFilter('catalog.order', 'gear')
  const [cat, setCategory] = useFilter('catalog.category', '')
  const rail = useRef<HTMLDivElement>(null)
  const [railLeft, keepRail] = useFilter('catalog.scroll', 0)
  const [q, setQ] = useFilter('catalog.query', '')
  const [depth, setDepth] = useFilter('catalog.depth', 1)
  const filter = (value: string) => {
    setCategory(value)
    setDepth(1)
  }
  const search = (value: string) => {
    setQ(value)
    setDepth(1)
  }
  const [error, warn] = useState('')
  const [errs, errors] = useState<Record<string, string>>({})
  const [locked, lock] = useState(false)
  const guard = useRef(false)
  const state = useCart(server, original)
  const { value: d } = state
  const hasTime = !!(d.start && d.end)
  const timeIssue = periodProblem(d)
  const validTime = validGearPeriod(d)
  const [cartEditing, editCart] = useState(false)
  const dates = useGearCalendar(d, (v) => {
    if (page === 'gear-cart') editCart(true)
    patch(v)
  })
  const { month, move, onPick: pick } = dates.grid
  const [highlight, highlightModel] = useState<number>()
  const model = page.startsWith('model/') ? Number(page.split('/')[1]) : undefined
  const selected = model || highlight
  const calendar = page === 'gear-time' || page === 'gear-cart' || !!model
  const common = {
    kind: 'equipment' as const,
    responsible: d.responsible,
    ...(validTime ? { start: d.start, end: d.end } : {}),
    exclude: original?.number,
  }
  const catalog: CatalogRequest = {
    ...common,
    view: 'catalog',
    q: q.normalize('NFC').trim().replace(/\s+/g, ' '),
    category: cat,
  }
  const query = usePlanning<GearPlan>({
    ...(page === 'catalog'
      ? catalog
      : { ...common, view: page === 'kits' ? 'kits' : model ? undefined : 'cart' }),
    items: { ...d.items, ...(selected && !d.items[selected] ? { [selected]: 1 } : {}) },
    ...(calendar ? { month: firstCell(month), model: selected } : {}),
  })
  const models = modelRows(query.data)
  const data = query.data && { ...query.data, models }
  const index = data?.catalog
  const searching = index?.query !== catalog.q || index?.category !== cat
  useLayoutEffect(() => {
    if (page === 'catalog' && index && rail.current) rail.current.scrollLeft = railLeft
  }, [page, index?.categories.length])
  const active = models.find((x) => x.id === model)
  const counts = Object.entries(d.items)
  const amount = qty(d.items)
  const bad = counts.some(([k, v]) => {
    const m = models.find((x) => String(x.id) === k)
    return !m?.allowed || v > m.available
  })
  const closedEndpoint =
    data?.days?.[day(d.start)]?.issue.length === 0 ||
    data?.days?.[day(d.end)]?.receive.length === 0 ||
    (!query.pending && data?.code === 'SCHEDULE')
  const showDates = cartEditing || !validTime || bad || !!data?.error
  const patch = (v: Partial<Cart>) => {
    state.change(v)
    errors({})
    warn('')
  }
  const navigate = (path: string, replace = false) => {
    warn('')
    errors({})
    if (path !== 'gear-cart') editCart(false)
    if (original) {
      stage(path)
      document.querySelector('.work')?.scrollTo(0, 0)
    } else go(path, replace)
  }
  const shortageFor = (value: Period) =>
    validGearPeriod(value) && !query.pending
      ? (m: Model, n: number) => {
          toast(
            'На весь срок свободно ' +
              m.available +
              ' из ' +
              n +
              '. Выбери другое время или уменьши количество.',
          )
          void command('/reports/demand', {
            model: m.id,
            quantity: n,
            starts: value.start,
            ends: value.end,
            booking: original?.number,
          }).catch(() => toast('Не удалось передать сведения о нехватке. Состав сохранён.'))
        }
      : undefined
  const shortage = shortageFor(d)
  const add = (k: string, n: number) => {
    const items = { ...d.items }
    if (n > 0) {
      items[k] = n
      if (removed?.id === k) undo(undefined)
    } else {
      if (items[k])
        undo({ id: k, count: items[k], name: models.find((x) => String(x.id) === k)?.name || 'Позиция' })
      delete items[k]
    }
    patch({ items })
  }
  const open = (m: Model) => navigate('model/' + m.id)
  const toTime = (id?: number) => {
    highlightModel(id)
    dates.reset()
    navigate('gear-time')
  }
  const next = (current: string) => {
    if (current === 'gear-time') {
      if (!validTime) {
        warn('Укажи выдачу и возврат. Возврат должен быть позже выдачи.')
        return
      }
      if (closedEndpoint || query.error) return
      if (highlight) {
        const id = highlight
        highlightModel(undefined)
        navigate('model/' + id, true)
        return
      }
      navigate(amount ? 'gear-cart' : 'catalog', true)
    } else if (!validTime) toTime()
    else navigate('gear-details')
  }
  const tile = (m: Model) => (
    <article key={m.id} className="model-tile panel">
      <button className="model-open" aria-label={'Открыть · ' + m.name} onClick={() => open(m)}>
        <div className="model-art">
          <img alt="" loading="lazy" decoding="async" src={m.photo} />
        </div>
        <b>{m.name}</b>
      </button>
      <Availability model={m} timed={validTime} asked={d.items[m.id]} />
      <Quantity
        model={m}
        amount={d.items[m.id] || 0}
        onChange={(n) => add(String(m.id), n)}
        onShortage={shortage ? (n) => shortage(m, n) : undefined}
      />
    </article>
  )
  const responsibility = (
    <label className="check">
      <input
        type="checkbox"
        checked={d.responsible}
        disabled={!!original}
        onChange={(e) => patch({ responsible: e.target.checked })}
      />
      <span>
        Ответственный за медиа<small>Только для этой съёмки. Не открывает специальную технику.</small>
      </span>
    </label>
  )
  const message = (
    <>
      {state.state === 'conflict' && (
        <Notice tone="error">
          <p>Корзину изменили на другом устройстве. Текущий ввод сохранён отдельно.</p>
          <Button kind="secondary" onClick={state.reset}>
            Загрузить актуальную версию
          </Button>
        </Notice>
      )}
      {(state.state === 'offline' || state.state === 'invalid') && (
        <Notice tone="error">
          <p>{state.message} Ввод остался в этой вкладке.</p>
          <Button kind="plain" onClick={() => void state.flush()}>
            Повторить сохранение
          </Button>
        </Notice>
      )}
      {query.error && (
        <Notice tone="error">
          {query.error}
          <Button kind="secondary" onClick={query.retry}>
            Обновить
          </Button>
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </>
  )
  // A background check of exactly the same basket must not swallow a tap.
  // The write validates availability again inside the booking transaction.
  const checkingSelection = query.pending && !query.rechecking
  const commit = async () => {
    if (guard.current || busy || locked || state.state === 'conflict') return
    if (stale) {
      warn('Сначала сравни изменения. Твоя правка ещё не отправлена.')
      return
    }
    if (!validTime || !amount || bad || checkingSelection || query.error || data?.error) {
      warn('Проверь время и наличие техники в корзине.')
      return
    }
    const missing = !d.title.trim() ? 'title' : !d.org ? 'org' : ''
    if (missing) {
      errors({ [missing]: 'Заполни поле' })
      focusField(missing)
      return
    }
    guard.current = true
    lock(true)
    try {
      if (!(await state.flush())) return
      const body = original
        ? {
            action: 'edit',
            items: d.items,
            note: d.note,
            own: d.own,
            purpose: d.purpose,
            start: d.start,
            end: d.end,
            version: original.version,
          }
        : { ...d, kind: 'equipment', draftVersion: state.version.current }
      const result = await send(
        original ? '/rental/booking/' + original.number : '/rental/bookings',
        body,
        {
          onError: (e) => {
            warn(e.message)
            errors(e.fields)
            query.retry()
            focusField(Object.keys(e.fields)[0] || 'form')
          },
        },
      )
      if (result) {
        state.clear()
        go('booking/' + result.number, true)
      }
    } finally {
      guard.current = false
      lock(false)
    }
  }
  useEffect(() => {
    if (!model && page !== 'gear-time') highlightModel(undefined)
  }, [page, model])
  if (!data)
    return (
      <div className="wide stack">
        <PageTitle title="Техника" back />
        <Loading error={query.error} retry={query.retry} />
      </div>
    )
  const stockHint = query.changedRange
    ? query.error
      ? 'Количество не проверено.'
      : 'Проверяем количество…'
    : undefined
  const inCart = (
    <CartList d={d} models={models} change={add} open={open} shortage={shortage} stockHint={stockHint} />
  )
  const status = (
    <small className="cart-status">
      {original
        ? 'Правка заявки №' + original.displayNo
        : state.state === 'saving'
          ? 'Сохраняем состав…'
          : !cartDraft(d)
            ? d.start || d.end
              ? 'Срок останется в этой вкладке. Добавь технику, чтобы сохранить черновик.'
              : 'Без резерва до отправки'
            : state.state === 'saved'
              ? 'Черновик сохранён'
              : server.updated
                ? 'Изменён ' + date(server.updated)
                : 'Без резерва до отправки'}
    </small>
  )
  const cartCta = (
    <button type="button" className="button primary wide-btn" onClick={() => navigate('gear-cart')}>
      <ShoppingBag size={21} />
      Корзина · {amount}
      <ArrowRight size={19} />
    </button>
  )
  const title =
    page === 'catalog'
      ? 'Техника'
      : page === 'gear-cart'
        ? 'Корзина'
        : page === 'gear-time'
          ? 'Срок выдачи'
          : page === 'kits'
            ? 'Готовые наборы'
            : model
              ? 'Карточка модели'
              : original
                ? 'Изменить заявку'
                : 'Детали и отправка'
  return (
    <div
      className={'wide stack rent-page ' + (page === 'catalog' ? 'catalog-view' : '')}
      data-pending={locked || undefined}
    >
      <PageTitle
        title={title}
        back={!original}
        share={active && !original ? 'model/' + active.id : undefined}
      >
        {original ? (
          <button className="textlink" onClick={() => (step === 'gear-cart' ? back() : stage('gear-cart'))}>
            Назад
          </button>
        ) : null}
      </PageTitle>
      <div className="stack" inert={locked || busy}>
        {message}
        {removed && !d.items[removed.id] && (
          <div className="undo-cart row" role="status">
            <span>
              {removed.name} · убрано {removed.count} шт.
            </span>
            <button type="button" className="textlink" onClick={() => add(removed.id, removed.count)}>
              Вернуть
            </button>
            <button
              type="button"
              className="round"
              onClick={() => undo(undefined)}
              aria-label="Скрыть удаление"
            >
              ×
            </button>
          </div>
        )}
        {original &&
          original.version !== server.version &&
          original.status === 'correction' &&
          original.reason && <Notice>{original.reason}</Notice>}
        {page === 'catalog' ? (
          <>
            <div className="rent-split">
              <div className="stack">
                <div className="tabs-order">
                  <button
                    aria-pressed={sort === 'time'}
                    onClick={() => {
                      setSort('time')
                      toTime()
                    }}
                  >
                    <CalendarDays size={18} />
                    Сначала время
                  </button>
                  <button aria-pressed={sort === 'gear'} onClick={() => setSort('gear')}>
                    <Camera size={18} />
                    Сначала техника
                  </button>
                </div>
                <div className="panel stack catalog-controls">
                  <button className="row kit-shortcut" onClick={() => navigate('kits')}>
                    <span>
                      <Layers3 size={21} /> Готовые наборы
                    </span>
                    <ChevronRight size={19} />
                  </button>
                  <ReviewPeriod
                    value={d}
                    label={hasTime ? 'Изменить' : 'Выбрать срок'}
                    choose={() => toTime()}
                  />
                  {timeIssue && <Notice tone="error">{timeIssue}</Notice>}
                  <TextField
                    search
                    label="Поиск по технике"
                    value={q}
                    placeholder="Модель или характеристика"
                    onChange={search}
                  />
                  <div
                    ref={rail}
                    onScroll={(e) => keepRail(e.currentTarget.scrollLeft)}
                    className="chips category-rail"
                    role="group"
                    aria-label="Категории техники"
                  >
                    <button aria-pressed={!cat} onClick={() => filter('')}>
                      Все
                    </button>
                    {index?.categories.map((k) => (
                      <button key={k} aria-pressed={cat === k} onClick={() => filter(k)}>
                        {k}
                      </button>
                    ))}
                  </div>
                  {responsibility}
                </div>
                {!index || searching ? (
                  <Loading error={query.error} retry={query.retry} />
                ) : (
                  <>
                    <div className="row">
                      <h2>{cat || 'Все позиции'}</h2>
                      <Tag>{index.total}</Tag>
                    </div>
                    {!index.total ? (
                      <div className="panel stack" role="status">
                        <p>
                          {cat
                            ? 'В этой категории ничего не нашлось.'
                            : catalog.q
                              ? 'По запросу ничего не нашлось.'
                              : 'В каталоге пока нет техники.'}
                        </p>
                        {cat && (
                          <Button kind="secondary" onClick={() => filter('')}>
                            Искать во всех категориях
                          </Button>
                        )}
                        {(cat || q) && (
                          <Button
                            kind="plain"
                            onClick={() => {
                              search('')
                              filter('')
                            }}
                          >
                            Сбросить
                          </Button>
                        )}
                      </div>
                    ) : (
                      <div className="model-grid">
                        {models.filter((m) => index.ids.includes(m.id)).map(tile)}
                        {Array.from(
                          { length: Math.min(depth, Math.ceil(index.total / index.size)) - 1 },
                          (_, i) => (
                            <CatalogPage
                              key={JSON.stringify([catalog, i])}
                              request={catalog}
                              number={i + 1}
                              render={tile}
                            />
                          ),
                        )}
                      </div>
                    )}
                    {depth * index.size < index.total && (
                      <Button kind="secondary" onClick={() => setDepth((v) => v + 1)}>
                        Показать ещё
                      </Button>
                    )}
                  </>
                )}
              </div>
              <aside className="panel stack side-cart">
                <div className="row">
                  <h2>Корзина</h2>
                  <Tag>{amount} шт.</Tag>
                </div>
                {amount ? inCart : <p>Добавь нужные позиции. Количество можно изменить перед отправкой.</p>}
                {status}
                {cartCta}
              </aside>
            </div>
            {amount > 0 && <div className="mobile-cart">{cartCta}</div>}
          </>
        ) : page === 'gear-cart' ? (
          <div className="cols">
            <div className="panel stack">
              <div className="row">
                <h2>Состав</h2>
                <Tag>
                  {counts.length} поз. · {amount} шт.
                </Tag>
              </div>
              {amount ? inCart : <p>В корзине пока пусто. Выбери технику или начни с набора.</p>}
              <Button kind="secondary" onClick={() => navigate('catalog')}>
                Подобрать технику
              </Button>
              {!amount && (
                <Button kind="plain" onClick={() => navigate('kits')}>
                  Готовые наборы
                </Button>
              )}
              {amount > 0 && (
                <Button kind="plain" onClick={() => saveKit(true)}>
                  <Layers3 size={18} />
                  Сохранить как набор
                </Button>
              )}
              <Compatibility models={models} d={d} change={add} patch={patch} />
            </div>
            <div className="panel stack">
              <h2>Срок выдачи</h2>
              {showDates ? (
                <GearPeriod
                  calendar={dates}
                  plan={data}
                  pending={query.pending}
                  error={query.error}
                  errors={errs}
                  bad={bad}
                  empty={!amount}
                />
              ) : (
                <>
                  <ReviewPeriod
                    value={d}
                    label="Изменить"
                    choose={() => {
                      dates.reset()
                      editCart(true)
                    }}
                  />
                  <PlanNotices plan={data} />
                </>
              )}
              {(d.start || d.end) && (
                <Button
                  kind="plain"
                  onClick={() => {
                    const emptyPeriod = { start: '', end: '' }
                    dates.reset(emptyPeriod)
                    editCart(true)
                    patch(emptyPeriod)
                  }}
                >
                  Убрать срок
                </Button>
              )}
              {responsibility}
              {bad && !query.pending && (
                <Notice tone="error">Часть техники недоступна. Остальные позиции сохранены.</Notice>
              )}
              {status}
              <Button
                disabled={!amount || !validTime || bad || !!data.error || !!query.error || query.pending}
                onClick={() => next(page)}
                arrow
              >
                Перейти к оформлению
              </Button>
            </div>
          </div>
        ) : page === 'gear-time' ? (
          <GearPeriod
            calendar={dates}
            plan={data}
            pending={query.pending}
            error={query.error}
            errors={errs}
            bad={bad}
            empty={!amount && !selected}
            columns
          >
            {!!selected && <h2>{models.find((m) => m.id === selected)?.name}</h2>}
            {amount > 0 && inCart}
            {/* This only keeps the dates. The cart and final submission each recheck availability. */}
            <Button
              arrow
              disabled={!validTime || !!query.error || closedEndpoint}
              onClick={() => next(page)}
            >
              Применить срок
            </Button>
            <Button
              kind="plain"
              onClick={() => {
                patch({ start: '', end: '' })
                navigate('catalog')
              }}
            >
              Без срока
            </Button>
          </GearPeriod>
        ) : page === 'kits' ? (
          kitList.data ? (
            <KitList
              exclude={original?.number}
              shortageFor={shortageFor}
              pending={query.pending}
              d={d}
              models={models}
              kits={kitList.data.items}
              patch={patch}
              done={(value) => {
                dates.reset(value)
                editCart(false)
                navigate('gear-cart')
              }}
            />
          ) : (
            <Loading error={kitList.error} retry={kitList.retry} />
          )
        ) : model ? (
          active ? (
            <div className="cols">
              <div className="panel stack">
                <div className="model-art big">
                  <img alt="" src={active.photo} />
                </div>
                <Tag>{active.category}</Tag>
                <h2>{active.name}</h2>
                <p>{active.description}</p>
                {active.specs && Object.keys(active.specs).length > 0 && (
                  <dl className="spec-list">
                    {Object.entries(active.specs).map(([field, value]) => (
                      <div key={field}>
                        <dt>{field}</dt>
                        <dd>{value}</dd>
                      </div>
                    ))}
                  </dl>
                )}
                <b>В комплекте</b>
                <p>{active.contents}</p>
                {(active.guide || active.guideUrl) && (
                  <details>
                    <summary>Как пользоваться</summary>
                    {active.guide && <p>{active.guide}</p>}
                    {active.guideUrl && /^https:\/\//.test(active.guideUrl) && (
                      <a rel="noopener noreferrer" target="_blank" href={active.guideUrl}>
                        Открыть инструкцию
                      </a>
                    )}
                  </details>
                )}
              </div>
              <div className="panel stack">
                <Availability model={active} timed={validTime} asked={d.items[active.id]} />
                <ReviewPeriod
                  value={d}
                  choose={() => toTime(active.id)}
                  label={hasTime ? 'Изменить' : 'Выбрать срок'}
                />
                {timeIssue && <Notice tone="error">{timeIssue}</Notice>}
                <h3>Доступность модели</h3>
                <MonthGrid
                  month={month}
                  move={move}
                  from={day(d.start)}
                  to={day(d.end)}
                  days={data.days}
                  onPick={(v) => {
                    pick(v)
                    highlightModel(active.id)
                    navigate('gear-time')
                  }}
                />
                {d.start &&
                  data.timeline
                    ?.filter((v) => day(v.end) >= day(d.start) && day(v.start) <= day(d.start))
                    .map((v) => (
                      <small key={v.start}>
                        {day(v.start) < day(d.start) ? '00:00' : time(v.start)} –{' '}
                        {day(v.end) > day(d.start) ? '24:00' : time(v.end)} · {v.available} шт.
                      </small>
                    ))}
                <Quantity
                  detail
                  model={active}
                  amount={d.items[active.id] || 0}
                  onChange={(n) => add(String(active.id), n)}
                  onShortage={shortage ? (n) => shortage(active, n) : undefined}
                />
                {cartCta}
              </div>
            </div>
          ) : (
            <Notice>Модель недоступна.</Notice>
          )
        ) : (
          <div className="cols">
            <div className="panel stack">
              <h2>Детали съёмки</h2>
              <EventFields data={d} patch={patch} locked={!!original} errors={errs} />
              <div className="field">
                <b>Цель съёмки · необязательно</b>
                <div className="chips">
                  {purposes.map((x) => (
                    <button
                      key={x}
                      aria-pressed={d.purpose === x}
                      onClick={() => patch({ purpose: d.purpose === x ? '' : x })}
                    >
                      {x}
                    </button>
                  ))}
                </div>
              </div>
              {responsibility}
            </div>
            <div className="panel stack">
              <h2>Проверь корзину</h2>
              <ReviewPeriod value={d} choose={() => toTime()} />
              {inCart}
              <Button kind="secondary" onClick={() => navigate('gear-cart')}>
                Изменить состав
              </Button>
              {original && (
                <>
                  <ReviewChange
                    value={d}
                    original={original}
                    added={counts.some(([k, n]) => n > (original.items[k] || 0))}
                  />
                  <ul>
                    {[...new Set([...Object.keys(original.items), ...Object.keys(d.items)])]
                      .filter((k) => original.items[k] !== d.items[k])
                      .map((k) => (
                        <li key={k}>
                          {original.models[k] || models.find((m) => m.id === +k)?.name} ·{' '}
                          {original.items[k] || 0} → {d.items[k] || 0}
                        </li>
                      ))}
                  </ul>
                </>
              )}
              <PlanNotices plan={data} />
              {status}
              <p>Резерв появится после отправки. Решение администратора придёт отдельно.</p>
              {error && (
                <span className="error" role="alert" id="field-form" tabIndex={-1}>
                  {error}
                </span>
              )}
              <Button
                disabled={
                  busy ||
                  locked ||
                  !amount ||
                  bad ||
                  !!data.error ||
                  checkingSelection ||
                  !!query.error ||
                  !validTime ||
                  state.state === 'conflict'
                }
                onClick={() => void commit()}
              >
                {locked ? 'Отправляем…' : original ? 'Сохранить изменения' : 'Отправить заявку'}
                <Check size={18} />
              </Button>
            </div>
          </div>
        )}
        {kit && <SaveKit items={d.items} close={() => saveKit(false)} />}
      </div>
    </div>
  )
}
