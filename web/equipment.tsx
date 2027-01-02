import { useCartReplacement } from './gearReplacement'
import { modelPhoto } from './modelPhoto'
import { useBasketMotion } from './rentalMotion227'
import { motionAllowed } from './motion227'
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  CalendarDays,
  Check,
  ChevronDown,
  ChevronRight,
  Layers3,
  Pencil,
  Search,
  ShoppingBag,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { date, Button, Loading, Notice, PageTitle, Tag, useApp, useLoad, focusField } from './ui'
import {
  type Booking,
  type Cart,
  type CartSnapshot,
  bookingOrganizations,
  cartDraft,
  type Kit,
  type Model,
  type Period,
  day,
  type GearPlan,
  period,
  qty,
} from './bookingTypes'
import { TextField, useFilter } from './fields'
import {
  Availability,
  CameraAccessories,
  CartList,
  Compatibility,
  KitList,
  Quantity,
  SaveKit,
} from './gearParts'
import { command } from './api'
import { GearPeriod, ModelHours, periodProblem, validGearPeriod, useGearCalendar } from './gearPeriod'
import { useCart } from './cart'
import { cameraMarks, retainedMarks } from './own'
import {
  DraftWindow,
  EventFields,
  firstCell,
  MonthGrid,
  PauseNotice,
  PlanNotices,
  ReviewChange,
  ReviewPeriod,
  usePlanning,
} from './planning'
import './gear227.css'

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
  onlyFree?: boolean
  start?: string
  end?: string
  exclude?: number
  responsible: boolean
}
type CompatibilityHint = NonNullable<NonNullable<GearPlan['catalog']>['compatibility']>[string]

// The basket affects the required amount and compatibility on every page.
// Off-page basket entries are still in the response but must not become extra tiles.
function CatalogPage({
  request,
  items,
  number,
  render,
}: {
  request: CatalogRequest
  items: Cart['items']
  number: number
  render: (model: Model, hint?: CompatibilityHint) => ReactNode
}) {
  const part = usePlanning<GearPlan>({ ...request, items, page: number })
  if (!part.data) return <Loading error={part.error} retry={part.retry} />
  const index = part.data.catalog
  return (
    <>
      {modelRows(part.data)
        .filter((m) => index?.ids.includes(m.id))
        .map((m) => render(m, index?.compatibility?.[m.id]))}
    </>
  )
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
  // A date check in the kit list is a preview until a kit is applied.
  const [kitRange, setKitRange] = useState<Period>()
  useEffect(() => {
    if (page !== 'kits') setKitRange(undefined)
  }, [page])
  const [removed, undo] = useState<{ id: string; count: number; name: string }>()
  const [ordered, setOrdered] = useState(false)
  const timeFirst = page === 'gear-time' && ordered
  const shop = page === 'catalog' || timeFirst
  const [cat, setCategory] = useFilter('catalog.category', '')
  const rail = useRef<HTMLDivElement>(null)
  const [railLeft, keepRail] = useFilter('catalog.scroll', 0)
  const [q, setQ] = useFilter('catalog.query', '')
  const [options, showOptions] = useState(false)
  const [onlyFree, setOnlyFree] = useFilter('catalog.onlyFree.' + b.me.id, false)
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
  const [rejectedPlan, setRejectedPlan] = useState('')
  const [locked, lock] = useState(false)
  const guard = useRef(false)
  const state = useCart(server, original)
  const { value: d } = state
  const hasTime = !!(d.start && d.end)
  const timeIssue = periodProblem(d)
  const validTime = validGearPeriod(d)
  const free = validTime && onlyFree
  const filterFree = (value: boolean) => {
    setOnlyFree(value)
    setDepth(1)
  }
  const [cartEditing, editCart] = useState(false)
  const dates = useGearCalendar(d, (v) => {
    if (page === 'gear-cart') editCart(true)
    patch(v)
  })
  const { month, move, onPick: pick } = dates.grid
  const [highlight, highlightModel] = useState<number>()
  const model = page.startsWith('model/') ? Number(page.split('/')[1]) : undefined
  const selected = model || highlight
  // A personal lens on an unselected camera is only a preview. Persist the
  // marks together with the camera, never as a detached draft or a reservation.
  const [previewOwn, previewAccessories] = useState<string[]>()
  const modelInCart = !!(model && d.items[model])
  useEffect(() => previewAccessories(undefined), [selected, modelInCart])
  const calendar = page === 'gear-time' || page === 'gear-cart' || !!model
  const requested = page === 'kits' && kitRange ? kitRange : d
  const common = {
    kind: 'equipment' as const,
    responsible: d.responsible,
    ...(validGearPeriod(requested) ? { start: requested.start, end: requested.end } : {}),
    exclude: original?.number,
  }
  const catalog: CatalogRequest = {
    ...common,
    view: 'catalog',
    ...(free ? { onlyFree: true } : {}),
    q: q.normalize('NFC').trim().replace(/\s+/g, ' '),
    category: cat,
  }
  const query = usePlanning<GearPlan>({
    // The catalog summary omits mounts and batteries of the other selected models.
    ...(page === 'catalog' ? catalog : { ...common, view: page === 'kits' ? 'kits' : 'cart' }),
    items: { ...d.items, ...(selected && !d.items[selected] ? { [selected]: 1 } : {}) },
    ...(calendar ? { month: firstCell(month), model: selected } : {}),
  })
  const models = modelRows(query.data)
  const data = query.data && { ...query.data, models }
  // A competing booking can be cancelled while the checkout stays open.
  // Keep the rejection until a successful preview supersedes it, including
  // when the first refresh fails and usePlanning retains its last snapshot.
  useLayoutEffect(() => {
    if (rejectedPlan && !query.pending && !query.error && query.data) setRejectedPlan('')
  }, [rejectedPlan, query.pending, query.error, query.data])
  const pause = data?.pauses?.equipment
  const index = data?.catalog
  const searching =
    index?.query !== catalog.q ||
    index?.category !== cat ||
    !!index?.onlyFree !== free ||
    query.changedRange
  useLayoutEffect(() => {
    if (page === 'catalog' && index && rail.current) rail.current.scrollLeft = railLeft
  }, [page, index?.categories.length])
  const active = models.find((x) => x.id === model)
  const counts = Object.entries(d.items)
  const amount = qty(d.items)
  const basket = useBasketMotion(page, d.items)
  const bad = counts.some(([k, v]) => {
    const m = models.find((x) => String(x.id) === k)
    return !m?.allowed || v > m.available
  })
  const closedEndpoint =
    data?.days?.[day(d.start)]?.issue.length === 0 ||
    data?.days?.[day(d.end)]?.receive.length === 0 ||
    (!query.pending && data?.code === 'SCHEDULE')
  const early =
    !original &&
    !pause &&
    validTime &&
    !query.changedRange &&
    !query.error &&
    data?.code === 'TOO_EARLY' &&
    !!data.opensAt
  const showDates = cartEditing || !validTime || bad || (!!data?.error && !pause && !early)
  const patch = (v: Partial<Cart>) => {
    state.change(
      v.items && !v.own && d.own?.length
        ? { ...v, own: retainedMarks(d.own, d.items, v.items, models) }
        : v,
    )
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
      if (model === Number(k) && !d.items[k] && previewOwn?.length) {
        const own = [...retainedMarks(d.own, d.items, items, models), ...previewOwn]
        previewAccessories(undefined)
        patch({ items, own })
        return
      }
    } else {
      if (items[k])
        undo({ id: k, count: items[k], name: models.find((x) => String(x.id) === k)?.name || 'Позиция' })
      delete items[k]
    }
    patch({ items })
  }
  const open = (m: Model) => navigate('model/' + m.id)
  const toTime = (id?: number, fromTab = false) => {
    setOrdered(fromTab)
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
  const tile = (m: Model, hint?: CompatibilityHint) => {
    const photo = modelPhoto(m)
    const count = d.items[m.id] || 0
    const quick = !count && !(m.allowed && !m.available && validTime)
    const quantity = (
      <Quantity
        model={m}
        quick={quick}
        amount={count}
        onChange={(n) => add(String(m.id), n)}
        onShortage={shortage ? (n) => shortage(m, n) : undefined}
      />
    )
    return (
      <article key={m.id} className="model-tile panel">
        <div className="gear-picture">
          <button className="model-open" aria-label={'Открыть · ' + m.name} onClick={() => open(m)}>
            <span className="model-art">
              <img
                alt=""
                loading="lazy"
                decoding="async"
                src={photo}
                title={photo.startsWith('/art/equipment-') ? 'Иллюстрация' : undefined}
              />
              {!!count && (
                <span className="gear-picked">
                  <Check size={16} aria-hidden="true" />
                </span>
              )}
            </span>
          </button>
          {quick && quantity}
        </div>
        <div className="gear-caption">
          <b>{m.name}</b>
          <Availability model={m} timed={validTime} asked={count} />
          {hint && (
            <small className={hint.matched ? 'gear-match' : 'gear-mismatch'}>
              {!hint.matched
                ? 'Не подходит'
                : hint.matched === hint.cameras
                  ? 'Подходит'
                  : 'Подходит к ' + hint.matched + ' из ' + hint.cameras + ' камер'}
            </small>
          )}
        </div>
        {!quick && quantity}
      </article>
    )
  }
  const responsibility = (
    <label className="check gear-switch">
      <input
        data-motion-local=""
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
      {error && page !== 'gear-details' && <Notice tone="error">{error}</Notice>}
    </>
  )
  // A background check of exactly the same basket must not swallow a tap.
  // The write validates availability again inside the booking transaction.
  const checkingSelection = !!rejectedPlan || (query.pending && !query.rechecking)
  const replacingBlocked =
    page !== 'gear-cart' || !!stale || state.state === 'conflict' || !!query.error || checkingSelection
  const replacement = useCartReplacement(
    d,
    original?.number,
    replacingBlocked,
    models,
    (items) => {
      if (removed && items[removed.id]) undo(undefined)
      patch({ items })
    },
    query.retry,
  )
  const commit = async () => {
    if (guard.current || busy || locked || state.state === 'conflict' || pause) return
    if (stale) {
      warn('Сначала сравни изменения. Твоя правка ещё не отправлена.')
      return
    }
    if (!validTime || !amount || bad || checkingSelection || query.error || data?.error) {
      warn('Проверь время и наличие техники в корзине.')
      return
    }
    const missing = !d.title.trim()
      ? 'title'
      : !original && !bookingOrganizations(b.me.profile).includes(d.org)
        ? 'org'
        : ''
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
            const availability =
              ['STOCK_SHORTAGE', 'STOCK_DENIED', 'SCHEDULE', 'TOO_EARLY', 'RESTRICTED'].includes(e.code) ||
              (e.code === 'FIELDS' && !!(e.fields.start || e.fields.end))
            setRejectedPlan(availability ? e.message : '')
            warn(availability ? '' : e.message)
            errors(availability ? {} : e.fields)
            query.retry()
            focusField(availability ? 'availability' : Object.keys(e.fields)[0] || 'form')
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
    if (page !== 'gear-time') setOrdered(false)
  }, [page, model])
  if (!data && !shop)
    return (
      <div className="wide stack">
        <PageTitle title="Техника" back share={model && !original ? null : undefined} />
        <Loading error={query.error} retry={query.retry} />
      </div>
    )
  const stockHint =
    query.changedRange || rejectedPlan
      ? query.error
        ? 'Количество не проверено.'
        : 'Проверяем количество…'
      : undefined
  const inCart = (
    <CartList
      d={d}
      models={models}
      change={add}
      open={open}
      shortage={shortage}
      stockHint={stockHint}
      replacement={replacingBlocked ? undefined : replacement}
    />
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
  const earlyDraft = early && data && (
    <DraftWindow
      plan={data}
      expires={
        server.version === state.version.current && (state.state === 'ready' || state.state === 'saved')
          ? server.expires
          : undefined
      }
    />
  )
  const cartCta = (
    <button
      type="button"
      className="button primary wide-btn gear-cart-link"
      onClick={() => navigate('gear-cart')}
    >
      <ShoppingBag size={21} />
      <span>
        Корзина · <span className="rent-total">{amount}</span>
      </span>
      <ChevronRight size={19} />
    </button>
  )
  const kitsButton = (
    <button className="kit-shortcut" onClick={() => navigate('kits')}>
      <Layers3 size={19} /> Готовые наборы
    </button>
  )
  const resetFilters = () => {
    search('')
    filter('')
    setOnlyFree(false)
  }
  const catalogOptions = (
    <div className="gear-preferences panel" id="gear-preferences">
      {responsibility}
      {(cat || q || free) && (
        <Button kind="plain" onClick={resetFilters}>
          Сбросить фильтры
        </Button>
      )}
    </div>
  )
  const selectionPeriod = (
    <div className="gear-dates">
      <button className="gear-date-link" type="button" onClick={() => toTime()}>
        <CalendarDays size={18} />
        {hasTime ? period(d) : 'Проверить наличие по датам'}
        {hasTime ? <Pencil size={16} /> : <ChevronRight size={18} />}
      </button>
      {(d.start || d.end) && (
        <button
          className="gear-clear"
          type="button"
          aria-label="Убрать срок"
          onClick={() => {
            const value = { start: '', end: '' }
            dates.reset(value)
            patch(value)
            filterFree(false)
          }}
        >
          <X size={17} />
        </button>
      )}
      {validTime && (
        <label className="check gear-free gear-switch">
          <input
            type="checkbox"
            data-motion-local=""
            checked={onlyFree}
            onChange={(e) => filterFree(e.target.checked)}
          />
          Только свободные
        </label>
      )}
    </div>
  )
  const title = shop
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
  const heading = (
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
      {shop && kitsButton}
    </PageTitle>
  )
  const periodEditor = (
    <GearPeriod
      calendar={dates}
      plan={data}
      showPause={false}
      pending={query.pending}
      error={query.error}
      errors={errs}
      bad={bad}
      empty={!amount && !selected}
      columns={!timeFirst}
      weekFirst={timeFirst}
    >
      {!!selected && <h2>{models.find((m) => m.id === selected)?.name}</h2>}
      {amount > 0 && !timeFirst && inCart}
      {/* This only keeps the dates. The cart and final submission each recheck availability. */}
      <Button
        arrow
        disabled={!data || !validTime || !!query.error || closedEndpoint}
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
  )
  return (
    <div
      className={
        'wide stack rent-page ' +
        (shop
          ? 'catalog-view gear227 gear-shop'
          : page === 'gear-cart'
            ? 'gear227 gear-cart-page'
            : page === 'kits'
              ? 'gear227 gear-kits'
              : model
                ? 'gear227 gear-model'
                : '')
      }
      ref={basket}
      data-time-first={timeFirst || undefined}
      data-pending={locked || undefined}
    >
      {!shop && heading}
      {!shop && <PauseNotice pause={pause} />}
      {page === 'kits' && d.linked && !kitRange ? earlyDraft : null}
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
        {shop ? (
          <>
            <div className="rent-split">
              <div className="gear-browser">
                <div className="gear-navigation catalog-controls">
                  {heading}
                  <PauseNotice pause={pause} />
                  {!timeFirst && d.linked ? earlyDraft : null}
                  <div className="gear-tools" data-options={timeFirst || options}>
                    <div
                      className="tabs-order"
                      role="group"
                      aria-label="С чего начать бронирование"
                      data-motion-local=""
                      onKeyDown={(event) => {
                        if (event.altKey || event.metaKey || event.ctrlKey) return
                        const index =
                          event.key === 'Home'
                            ? 0
                            : event.key === 'End'
                              ? 1
                              : event.key === 'ArrowLeft' || event.key === 'ArrowRight'
                                ? Number(timeFirst)
                                : -1
                        if (index < 0) return
                        event.preventDefault()
                        const target = event.currentTarget.querySelectorAll('button')[index]
                        target.focus({ preventScroll: true })
                        target.click()
                      }}
                    >
                      <button
                        type="button"
                        aria-pressed={timeFirst}
                        onClick={() => {
                          if (!timeFirst) toTime(undefined, true)
                        }}
                      >
                        Сначала время
                      </button>
                      <button
                        type="button"
                        aria-pressed={!timeFirst}
                        onClick={() => {
                          if (timeFirst) {
                            if (original) navigate('catalog')
                            else back()
                          }
                        }}
                      >
                        Сначала техника
                      </button>
                    </div>
                    {!timeFirst && (
                      <>
                        {selectionPeriod}
                        {timeIssue && <Notice tone="error">{timeIssue}</Notice>}
                        <div className="gear-search">
                          <div className="gear-keyword">
                            <Search size={19} aria-hidden="true" />
                            <TextField
                              search
                              label="Поиск по технике"
                              value={q}
                              placeholder="Модель или бренд"
                              onChange={search}
                            />
                          </div>
                          <button
                            type="button"
                            className="gear-filter"
                            aria-label="Фильтры и порядок подбора"
                            aria-expanded={options}
                            aria-controls="gear-preferences"
                            data-active={d.responsible || free}
                            onClick={() => showOptions((v) => !v)}
                          >
                            <SlidersHorizontal size={21} />
                          </button>
                        </div>
                        {options && catalogOptions}
                      </>
                    )}
                  </div>
                  {!timeFirst && (
                    <div
                      onKeyDown={(event) => {
                        if (event.altKey || event.metaKey || event.ctrlKey) return
                        const controls = Array.from(event.currentTarget.querySelectorAll('button'))
                        const current = controls.indexOf(event.target as HTMLButtonElement)
                        if (current < 0) return
                        const next: Record<string, number> = {
                          Home: 0,
                          End: controls.length - 1,
                          ArrowLeft: current - 1,
                          ArrowRight: current + 1,
                          ArrowUp: current - 1,
                          ArrowDown: current + 1,
                        }
                        const target = controls[next[event.key]]
                        if (!target) return
                        event.preventDefault()
                        target.focus({ preventScroll: true })
                        target.click()
                      }}
                      onClick={(event) => {
                        if (!(event.target instanceof Element)) return
                        const button = event.target.closest('button')
                        const strip = event.currentTarget
                        if (!button || strip.scrollWidth <= strip.clientWidth) return
                        const area = strip.getBoundingClientRect()
                        const item = button.getBoundingClientRect()
                        const delta =
                          item.left < area.left
                            ? item.left - area.left - 4
                            : Math.max(0, item.right + 15 - area.right)
                        if (delta)
                          strip.scrollBy({ left: delta, behavior: motionAllowed() ? 'smooth' : 'instant' })
                      }}
                      ref={rail}
                      onScroll={(e) => keepRail(e.currentTarget.scrollLeft)}
                      className="chips category-rail"
                      role="group"
                      aria-label="Категории техники"
                      aria-busy={(!index && query.pending) || undefined}
                    >
                      {index && (
                        <button aria-pressed={!cat} onClick={() => filter('')}>
                          Все
                        </button>
                      )}
                      {index?.categories.map((k) => (
                        <button key={k} aria-pressed={cat === k} onClick={() => filter(k)}>
                          {k}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                {timeFirst ? (
                  <div className="gear-results gear-first-period panel stack">
                    <div className="row">
                      <h2>Срок выдачи</h2>
                      <small>МСК</small>
                    </div>
                    {data ? periodEditor : <Loading error={query.error} retry={query.retry} />}
                  </div>
                ) : (
                  <div className="gear-results stack">
                    {!index || searching ? (
                      <Loading error={query.error} retry={query.retry} />
                    ) : (
                      <>
                        <div
                          className={
                            'row ' + (cat || catalog.q || free ? 'gear-result-count' : 'sr-only-227')
                          }
                        >
                          <h2>{cat || 'Все позиции'}</h2>
                          <Tag>{index.total}</Tag>
                        </div>
                        {!index.total ? (
                          <div className="panel stack" role="status">
                            <p>
                              {free
                                ? 'На этот срок нет свободной техники по твоему запросу.'
                                : cat
                                  ? 'В этой категории ничего не нашлось.'
                                  : catalog.q
                                    ? 'По запросу ничего не нашлось.'
                                    : 'В каталоге пока нет техники.'}
                            </p>
                            {free && (
                              <Button kind="secondary" onClick={() => filterFree(false)}>
                                Показать все модели
                              </Button>
                            )}
                            {cat && (
                              <Button kind="secondary" onClick={() => filter('')}>
                                Искать во всех категориях
                              </Button>
                            )}
                            {(cat || q) && (
                              <Button kind="plain" onClick={resetFilters}>
                                Сбросить
                              </Button>
                            )}
                          </div>
                        ) : (
                          <div className="model-grid">
                            {models
                              .filter((m) => index.ids.includes(m.id))
                              .map((m) => tile(m, index.compatibility?.[m.id]))}
                            {Array.from(
                              { length: Math.min(depth, Math.ceil(index.total / index.size)) - 1 },
                              (_, i) => (
                                <CatalogPage
                                  key={JSON.stringify([catalog, i])}
                                  request={catalog}
                                  items={d.items}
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
                    {!options && catalogOptions}
                  </div>
                )}
              </div>
              <aside className="panel stack side-cart">
                <div className="row">
                  <h2>
                    Корзина · <span className="rent-total">{amount}</span>
                  </h2>
                  <button
                    type="button"
                    className="gear-cart-open"
                    aria-label="Открыть корзину"
                    onClick={() => navigate('gear-cart')}
                  >
                    <ChevronRight size={20} />
                  </button>
                </div>
                {amount ? (
                  data ? (
                    inCart
                  ) : (
                    <small>Проверяем состав…</small>
                  )
                ) : (
                  <p>Добавь нужные позиции. Количество можно изменить перед отправкой.</p>
                )}
                {!timeFirst && (
                  <div className="gear-cart-dates">
                    <h3>Когда нужна?</h3>
                    <button className="gear-date-link" type="button" onClick={() => toTime()}>
                      <CalendarDays size={18} /> {hasTime ? period(d) : 'Выбрать срок'}{' '}
                      <ChevronRight size={17} />
                    </button>
                  </div>
                )}
                {status}
                {cartCta}
              </aside>
            </div>
            {!timeFirst && amount > 0 && <div className="mobile-cart">{cartCta}</div>}
          </>
        ) : page === 'gear-cart' ? (
          <div className="cols">
            <div className="panel stack gear-basket">
              <div className="row">
                <h2>Техника</h2>
                <Tag>
                  <span>
                    {counts.length} поз. · <span className="rent-total">{amount}</span> шт.
                  </span>
                </Tag>
              </div>
              {amount ? inCart : <p>В корзине пока пусто. Выбери технику или начни с набора.</p>}
              {replacement.checking && <small role="status">Проверяем замену на весь срок…</small>}
              <div className="gear-basket-actions">
                <Button kind="secondary" onClick={() => navigate('catalog')}>
                  Подобрать технику
                </Button>
                {!amount && (
                  <Button kind="plain" onClick={() => navigate('kits')}>
                    Готовые наборы
                  </Button>
                )}
                {amount > 0 && (
                  <Button kind="plain" disabled={replacement.checking} onClick={() => saveKit(true)}>
                    <Layers3 size={18} />
                    Сохранить как набор
                  </Button>
                )}
              </div>
              <Compatibility
                collapsible
                models={models}
                d={d}
                ownReview={original?.ownReview ?? server.ownReview}
                change={add}
                patch={patch}
              />
            </div>
            <div className="panel stack gear-basket-time" aria-busy={query.pending}>
              <div className="row">
                <h2>Срок выдачи</h2>
                <small>МСК</small>
              </div>
              {showDates ? (
                <GearPeriod
                  calendar={dates}
                  plan={data}
                  showPause={false}
                  pending={checkingSelection}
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
                  {!pause && !early && <PlanNotices plan={data} />}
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
              {earlyDraft}
              {responsibility}
              {bad && !checkingSelection && (
                <Notice tone="error">Часть техники недоступна. Остальные позиции сохранены.</Notice>
              )}
              {status}
              {early && d.linked ? (
                <Button
                  disabled={state.state === 'conflict' || locked || replacement.checking}
                  onClick={async () => {
                    if (guard.current) return
                    guard.current = true
                    lock(true)
                    try {
                      if (await state.flush()) navigate('booking/' + d.linked, true)
                    } finally {
                      lock(false)
                      guard.current = false
                    }
                  }}
                >
                  {replacement.checking
                    ? 'Проверяем замену…'
                    : state.state === 'ready' || state.state === 'saved'
                      ? 'Вернуться к брони студии'
                      : 'Сохранить и вернуться к студии'}
                </Button>
              ) : (
                <Button
                  disabled={
                    !!pause ||
                    !amount ||
                    !validTime ||
                    bad ||
                    !!data?.error ||
                    !!query.error ||
                    checkingSelection
                  }
                  onClick={() => next(page)}
                  arrow
                >
                  Перейти к оформлению
                </Button>
              )}
            </div>
          </div>
        ) : page === 'gear-time' ? (
          periodEditor
        ) : page === 'kits' ? (
          kitList.data ? (
            <KitList
              exclude={original?.number}
              shortageFor={shortageFor}
              pending={query.pending || !!query.error}
              retryStock={query.retry}
              d={kitRange ? { ...d, ...kitRange } : d}
              choosePeriod={setKitRange}
              previewPeriod={kitRange}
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
            <div className="cols gear-product">
              <div className="panel stack gear-product-main">
                <div className="model-art big">
                  <img alt="" src={modelPhoto(active)} />
                  {modelPhoto(active).startsWith('/art/equipment-') && (
                    <span className="art-note">Иллюстрация</span>
                  )}
                </div>
                <h2>{active.name}</h2>
                <p className="gear-product-caption">
                  {[
                    active.category,
                    active.mount || active.battery,
                    active.kind === 'camera'
                      ? active.lensIncluded
                        ? 'С объективом'
                        : 'Без объектива'
                      : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
                <Availability model={active} timed={validTime} asked={d.items[active.id]} />
                {timeIssue && <Notice tone="error">{timeIssue}</Notice>}
                <Quantity
                  detail
                  model={active}
                  amount={d.items[active.id] || 0}
                  onChange={(n) => add(String(active.id), n)}
                  onShortage={shortage ? (n) => shortage(active, n) : undefined}
                />
                {amount > 0 && cartCta}
              </div>
              <div className="panel gear-product-info">
                <details className="gear-fold gear-when">
                  <summary>
                    <CalendarDays size={21} />
                    <span>
                      Когда свободно<small>{hasTime ? period(d) : 'Выбрать срок'}</small>
                    </span>
                    <ChevronDown size={18} />
                  </summary>
                  <div className="stack">
                    <ReviewPeriod
                      value={d}
                      choose={() => toTime(active.id)}
                      label={hasTime ? 'Изменить' : 'Выбрать срок'}
                    />
                    <h3>{pause ? 'График выдачи и возврата' : 'Доступность модели'}</h3>
                    <MonthGrid
                      month={month}
                      move={move}
                      allowWeek={!pause}
                      weekFirst
                      weekPreview={(date) => (
                        <ModelHours
                          key={date}
                          date={date}
                          plan={
                            active.allowed && !query.pending && !query.error && !pause ? data : undefined
                          }
                          total={active.total}
                          needed={d.items[active.id] || 1}
                          choose={() => {
                            toTime(active.id)
                            move(date)
                          }}
                        />
                      )}
                      from={day(d.start)}
                      to={day(d.end)}
                      days={data?.days}
                      paused={!!pause}
                      onPick={(v) => {
                        pick(v)
                        highlightModel(active.id)
                        navigate('gear-time')
                      }}
                    />
                  </div>
                </details>
                <details
                  className="gear-fold"
                  open={!active.mount && !active.battery && !active.guide && !active.guideUrl}
                >
                  <summary>
                    О модели и комплекте
                    <ChevronDown size={18} />
                  </summary>
                  <div className="stack tight">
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
                  </div>
                </details>
                {(active.mount || active.battery || active.kind === 'camera') && (
                  <details className="gear-fold gear-fit" key={active.id}>
                    <summary>
                      Совместимость
                      <ChevronDown size={18} />
                    </summary>
                    <div className="stack tight">
                      {active.kind === 'camera' && active.allowed ? (
                        <>
                          <CameraAccessories
                            cam={active}
                            models={models}
                            items={d.items}
                            marks={
                              modelInCart
                                ? cameraMarks(
                                    d.own,
                                    models.filter((m) => m.kind === 'camera' && d.items[m.id]),
                                  )
                                : new Set(previewOwn)
                            }
                            onMarks={(own) => (modelInCart ? patch({ own }) : previewAccessories(own))}
                          />
                          {!modelInCart && !!previewOwn?.length && (
                            <small>Сохраним выбор, когда добавишь камеру в корзину.</small>
                          )}
                        </>
                      ) : (
                        <>
                          {active.mount && <p>Байонет · {active.mount}</p>}
                          {active.battery && <p>Аккумулятор · {active.battery}</p>}
                          {active.kind === 'camera' && (
                            <p>
                              {active.batteryIncluded
                                ? 'Аккумулятор входит в комплект.'
                                : 'Аккумулятор нужен отдельно.'}
                            </p>
                          )}
                        </>
                      )}
                    </div>
                  </details>
                )}
                {(active.guide || active.guideUrl) && (
                  <details className="gear-fold">
                    <summary>
                      Как пользоваться
                      <ChevronDown size={18} />
                    </summary>
                    <div className="stack tight">
                      {active.guide && <p>{active.guide}</p>}
                      {active.guideUrl && /^https:\/\//.test(active.guideUrl) && (
                        <a rel="noopener noreferrer" target="_blank" href={active.guideUrl}>
                          Открыть инструкцию
                        </a>
                      )}
                    </div>
                  </details>
                )}
                {!amount && (
                  <Button kind="plain" className="gear-empty-cart" onClick={() => navigate('gear-cart')}>
                    <ShoppingBag size={18} /> Корзина · 0
                  </Button>
                )}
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
              {!pause && !!(rejectedPlan || data?.error || data?.warnings?.length) && (
                <div id="field-availability" tabIndex={-1} className="stack">
                  <PlanNotices plan={data} error={rejectedPlan} />
                </div>
              )}
              {status}
              {!pause && <p>Резерв появится после отправки. Решение администратора придёт отдельно.</p>}
              {error && (
                <span className="error" role="alert" id="field-form" tabIndex={-1}>
                  {error}
                </span>
              )}
              <Button
                disabled={
                  busy ||
                  locked ||
                  !!pause ||
                  !amount ||
                  bad ||
                  !!data?.error ||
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
