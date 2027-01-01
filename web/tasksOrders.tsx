import { useEffect, useState } from 'react'
import { ChevronRight, Search, SlidersHorizontal, Trash2 } from 'lucide-react'
import { TextField, openOrderCounter, useFilter } from './fields'
import { Button, Loading, Modal, Notice, Tag, useApp, useLoad, date } from './ui'
import { SummaryCard } from './bookingHome'
import { type Brief, type Counters, kinds, period } from './bookingTypes'
import {
  Chips,
  MobileFilters,
  Screen,
  Select,
  useClock,
  useQuery,
  usePosition,
  type FilterOption,
  type Person,
} from './tasksCommon'

type Filters = Partial<
  Record<
    | 'kind'
    | 'status'
    | 'staff'
    | 'sort'
    | 'from'
    | 'to'
    | 'dates'
    | 'org'
    | 'memberOrg'
    | 'department'
    | 'user'
    | 'approved'
    | 'issued'
    | 'received'
    | 'model'
    | 'instance'
    | 'query',
    string
  >
> & { mine?: boolean; unclaimed?: boolean; problem?: boolean; help?: boolean }
type Preset = { id: number; label: string; filters: Filters }
type Meta = {
  people: FilterOption[]
  staff: FilterOption[]
  organizations: string[]
  units: string[]
  models: FilterOption[]
  instances: (FilterOption & { model: number })[]
  recent: string[]
  presets: Preset[]
  status: Record<string, string>
}
type Order = Brief & {
  user: string
  applicant: number
  availableTask: boolean
  decisionPriority?: 'urgent' | 'priority' | 'waiting'
  waitingHours?: number
}
export type Result = {
  group: string
  counts: Record<string, number>
  page: number
  more: boolean
  rows: Order[]
  people: Person[]
}
const tabs: Record<string, string> = {
  active: 'Активные',
  archive: 'Архив',
  attention: 'Срочные и приоритетные',
  first: 'Первичное согласование',
  repeat: 'Повторное согласование',
  check: 'Ждут приёма',
  unclaimed: 'Без куратора',
  priority: 'Подтверждение времени',
}
const groups = {
  people: 'Люди',
  active: 'Заявки на технику',
  held: 'На руках',
  studio: 'Студии',
  archive: 'Архив',
}
const sorts = {
  nearest: 'Ближайшее действие',
  new: 'Сначала новые',
  old: 'Сначала старые',
  asc: 'Номер по возрастанию',
  desc: 'Номер по убыванию',
  start: 'Время получения',
  end: 'Время возврата',
}
const options = (a: string[]) => Object.fromEntries(a.map((v) => [v, v]))
type Patch = (changes: Filters) => void

function FilterPanel({
  m,
  f,
  patch,
  apply,
  clear,
  count,
  prioritize,
}: {
  m: Meta
  f: Filters
  patch: Patch
  apply: Patch
  clear: () => void
  count: number
  prioritize: boolean
}) {
  const { busy, send } = useApp()
  const [save, open] = useState(false)
  const [title, label] = useState('')
  const setFlag = (k: 'mine' | 'unclaimed' | 'help' | 'problem', text: string) => (
    <label className="check">
      <input
        type="checkbox"
        checked={!!f[k]}
        onChange={(e) => {
          if (k === 'mine' || k === 'unclaimed')
            patch({ mine: false, unclaimed: false, staff: '', [k]: e.target.checked })
          else patch({ [k]: e.target.checked })
        }}
      />
      {text}
    </label>
  )
  const pick = (k: keyof Filters, title: string, list: FilterOption[] | Record<string, string>) => (
    <Select label={title} options={list} value={String(f[k] || '')} change={(v) => patch({ [k]: v })} />
  )
  return (
    <>
      <div className="task-type" role="group" aria-label="Быстрый выбор типа заявки">
        {(
          [
            ['', 'Все'],
            ['equipment', 'Техника'],
            ['626', '626'],
            ['628', '628'],
          ] as const
        ).map(([kind, title]) => (
          <button
            type="button"
            key={kind}
            aria-pressed={(f.kind || '') === kind}
            onClick={() => patch({ kind })}
          >
            {title}
          </button>
        ))}
      </div>
      <MobileFilters title={'Фильтры и сортировка' + (count ? ' · ' + count : '')}>
        <div className="task-controls">
          <label className="field">
            Дата
            <input
              type="date"
              aria-label="Дата"
              value={f.from || ''}
              onChange={(e) => patch({ from: e.target.value, to: e.target.value })}
            />
          </label>
          {pick('kind', 'Тип заявки', kinds)}
          {pick('status', 'Статус', m.status)}
          <Select
            label="Ответственный"
            options={m.staff}
            value={f.staff || ''}
            change={(staff) => patch({ staff, mine: false, unclaimed: false })}
          />
        </div>
        <div className="task-order-flags">
          {setFlag('mine', 'Только мои')}
          {setFlag('unclaimed', 'Без ответственного')}
          <Select
            label="Сортировка"
            options={prioritize ? { auto: 'Сначала срочные', ...sorts } : sorts}
            empty=""
            value={f.sort || (prioritize ? 'auto' : 'nearest')}
            change={(sort) => patch({ sort: sort === 'auto' ? undefined : sort })}
          />
        </div>
        <details className="task-details">
          <summary>
            <span className="toolbar">
              <SlidersHorizontal size={17} /> Дополнительные фильтры
            </span>
          </summary>
          <div className="stack tight">
            <Chips
              label="Отбор по дате"
              value={f.dates || 'bookings'}
              options={{ bookings: 'Брони на день', actions: 'Действия за день' }}
              change={(dates) => patch({ dates })}
            />
            <div className="task-controls">
              <label className="field">
                С даты
                <input
                  type="date"
                  aria-label="С даты"
                  value={f.from || ''}
                  onChange={(e) => patch({ from: e.target.value })}
                />
              </label>
              <label className="field">
                По дату
                <input
                  type="date"
                  aria-label="По дату"
                  value={f.to || ''}
                  onChange={(e) => patch({ to: e.target.value })}
                />
              </label>
              {pick('org', 'Организация мероприятия', options(m.organizations))}
              {pick('memberOrg', 'Организация заявителя', options(m.organizations))}
              {pick('department', 'Отдел', options(m.units))}
              {pick('user', 'Заявитель', m.people)}
              <Select
                label="Модель"
                value={f.model || ''}
                options={m.models}
                change={(model) => patch({ model, instance: '' })}
              />
              {pick(
                'instance',
                'Экземпляр',
                m.instances.filter((x) => !f.model || x.model === Number(f.model)),
              )}
              {pick('approved', 'Кто согласовал', m.staff)}
              {pick('issued', 'Кто выдал или открыл', m.staff)}
              {pick('received', 'Кто принял', m.staff)}
            </div>
            <div className="toolbar">
              {setFlag('problem', 'Есть проблемы')}
              {setFlag('help', 'Нужна помощь Media Tech')}
            </div>
          </div>
        </details>
      </MobileFilters>
      <div className="toolbar">
        {m.presets.map((p) => (
          <div key={p.id} className="task-saved">
            <button type="button" className="textlink" onClick={() => apply(p.filters)}>
              {p.label}
            </button>
            <button
              type="button"
              className="round"
              disabled={busy}
              aria-label={'Удалить фильтр «' + p.label + '»'}
              onClick={() => send('/tasks/preferences', { action: 'remove', id: p.id })}
            >
              <Trash2 size={16} />
            </button>
          </div>
        ))}
        {!!count && (
          <>
            <button type="button" className="textlink" onClick={() => open(true)}>
              Сохранить фильтры
            </button>
            <button type="button" className="textlink" onClick={clear}>
              Сбросить всё · {count}
            </button>
          </>
        )}
      </div>
      {save && (
        <Modal title="Сохранить фильтры" close={() => !busy && open(false)}>
          <TextField label="Название" value={title} onChange={label} />
          {m.presets.some((x) => x.label === title.trim()) && (
            <Notice>Существующий набор с этим названием будет обновлён.</Notice>
          )}
          <Button
            disabled={busy || !title.trim()}
            onClick={async () => {
              if (
                await send(
                  '/tasks/preferences',
                  { action: 'save', label: title, filters: f },
                  { message: 'Фильтры сохранены' },
                )
              ) {
                open(false)
                label('')
              }
            }}
          >
            Сохранить
          </Button>
        </Modal>
      )}
    </>
  )
}

function DecisionPriority({ row }: { row: Order }) {
  if (!row.decisionPriority) return null
  if (row.decisionPriority === 'urgent') return <Tag tone="negative">Срочно</Tag>
  return (
    <Tag tone="attention">
      {row.decisionPriority === 'priority' ? 'В приоритете · ' : ''}Ждёт {row.waitingHours} ч
    </Tag>
  )
}

function OrderResults({
  rows,
  selected,
  choose,
}: {
  rows: Order[]
  selected: number
  choose: (id: number) => void
}) {
  const { b, go } = useApp()
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const r = rows.find((x) => x.number === selected) || rows[0]
  if (!r) return null
  return (
    <>
      <div className="task-register">
        <table>
          <thead>
            <tr>
              <th>Заявка</th>
              <th>Срок</th>
              <th>Статус и куратор</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((x) => (
              <tr key={x.number} className={x.number === r.number ? 'chosen' : ''}>
                <td>
                  <button
                    type="button"
                    aria-pressed={x.number === r.number}
                    onClick={() => choose(x.number)}
                  >
                    <b>
                      {kinds[x.kind]} №{x.displayNo}
                    </b>
                    <span>{x.title}</span>
                    <small>{x.user}</small>
                  </button>
                </td>
                <td>{period(x)}</td>
                <td>
                  <DecisionPriority row={x} />
                  <span key={x.status} className="task-status">
                    {x.label}
                  </span>
                  <small
                    key={'owner-' + (x.availableTask ? 'none' : x.opener || x.receiver)}
                    className="task-owner"
                  >
                    {x.availableTask ? 'Без куратора' : x.opener || x.receiver}
                  </small>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <aside className="panel stack" key={r.number}>
          <h2>
            {kinds[r.kind]} №{r.displayNo}
          </h2>
          <DecisionPriority row={r} />
          <SummaryCard row={r} unread={counts?.bookings?.[r.number]} />
          <button className="textlink" type="button" onClick={() => go('search/person/' + r.applicant)}>
            {r.user}
            <ChevronRight size={16} />
          </button>
          <small>
            {r.org} · создана {date(r.created)}
          </small>
          {r.receiver && <span>Приём · {r.receiver}</span>}
          {r.availableTask && <Tag tone="attention">Без куратора</Tag>}
          {r.linked && (
            <Button kind="secondary" onClick={() => go('booking/' + r.linked)}>
              Связанная бронь
              {r.linkedKind && r.linkedDisplayNo
                ? ' · ' + kinds[r.linkedKind] + ' №' + r.linkedDisplayNo
                : ''}
            </Button>
          )}
          <Button onClick={() => go('booking/' + r.number)} arrow>
            Открыть заявку
          </Button>
        </aside>
      </div>
      <div className="task-orders-mobile stack tight">
        {rows.map((x) => (
          <div className="panel stack tight" key={x.number}>
            <div className="row wrap">
              <button type="button" className="textlink" onClick={() => go('search/person/' + x.applicant)}>
                {x.user}
              </button>
              {x.availableTask && <Tag tone="attention">Без куратора</Tag>}
              <DecisionPriority row={x} />
            </div>
            <SummaryCard row={x} unread={counts?.bookings?.[x.number]} />
          </div>
        ))}
      </div>
    </>
  )
}

function Decisions() {
  const { go, route } = useApp()
  const { data, error, retry } = useQuery<{ items: { key: string; text: string; route: string }[] }>({
    view: 'orders',
    group: 'decisions',
  })
  usePosition(route, !!data)
  return (
    <Screen title="Общая очередь старших" narrow>
      {!data ? (
        <Loading error={error} retry={retry} />
      ) : !data.items.length ? (
        <p className="task-empty">Сейчас нет вопросов, требующих решения.</p>
      ) : (
        data.items.map((item) => (
          <Button kind="secondary" key={item.key} arrow onClick={() => openOrderCounter(item.route, go)}>
            {item.text}
          </Button>
        ))
      )}
    </Screen>
  )
}

type OrderProps = { search: boolean; filter?: string }
export function Orders(props: OrderProps) {
  return props.filter === 'decisions' ? <Decisions /> : <OrderList {...props} />
}

function OrderList({ search, filter }: OrderProps) {
  const { b, go, busy, send, route } = useApp()
  const [q, setQ] = useFilter(route + '.text', '')
  const byStatus = filter && ['pending', 'correction', 'approved'].includes(filter)
  const defaultGroup = byStatus ? 'active' : filter || (search ? 'people' : 'active')
  const [f, set] = useFilter<Filters>(
    route + '.filters',
    byStatus ? { kind: 'equipment', status: filter } : {},
  )
  const [selected, choose] = useFilter(route + '.id', 0)
  const [group, change] = useFilter(route + '.group', defaultGroup)
  const [page, move] = useFilter(route + '.page', 0)
  const meta = useLoad<Meta>('/tasks/meta', b.revision)
  const ready = !search || !!f.query
  const prioritize = !search && (['first', 'repeat', 'attention'].includes(group) || f.status === 'pending')
  const tick = useClock()
  const result = useQuery<Result>(
    ready ? { view: search ? 'search' : 'orders', group, page, filters: f } : null,
    !search && group !== 'archive' ? tick : 0,
  )
  const d = result.data
  const reset = usePosition(route, !!d)
  const first = (g: string) => {
    move(0)
    change(g)
    choose(0)
    reset()
  }
  const patch = (changes: Filters) => {
    set({ ...f, ...changes })
    first(group)
  }
  const count = Object.entries(f).filter(
    ([k, v]) =>
      v &&
      !(k === 'sort' && !prioritize && v === 'nearest') &&
      !(k === 'dates' && v === 'bookings') &&
      !(k === 'to' && v === f.from),
  ).length
  const apply = (data: Filters) => {
    set(data)
    setQ(data.query || '')
    first(group)
  }
  const clear = () => {
    setQ('')
    set({})
    first(defaultGroup)
  }
  const find = (raw: string) => {
    const query = raw.trim()
    if (!query || busy) return
    setQ(query)
    set({ query })
    first('people')
    void send('/tasks/preferences', { action: 'remember', query })
  }
  useEffect(() => {
    if (!d) return
    if (page > 0 && !d.rows.length && !d.people.length) {
      move(page - 1)
      return
    }
    if (search && group === 'people' && !d.people.length) {
      const available = ['active', 'held', 'studio'].find((k) => d.counts[k])
      if (available) change(available)
    }
  }, [d])
  return (
    <Screen
      title={search ? 'Поиск в Админке' : 'Все заявки'}
      actions={
        <Button kind="secondary" onClick={() => go(search ? 'orders' : 'search')}>
          {search ? 'Все заявки' : 'Общий поиск'}
        </Button>
      }
    >
      <section className="panel stack tight">
        {!search && (
          <>
            <div className="task-desktop-tabs">
              <Chips label="Раздел заявок" value={group} options={tabs} change={first} />
            </div>
            <div className="task-mobile-tabs">
              <Select label="Раздел заявок" value={group} options={tabs} empty="" change={first} />
            </div>
          </>
        )}
        <form
          className={'task-search' + (search ? ' has-submit' : '')}
          onSubmit={(e) => {
            e.preventDefault()
            if (search) find(q)
          }}
        >
          <TextField
            label={search ? 'Номер, человек, мероприятие или техника' : 'Поиск по заявкам'}
            value={q}
            search
            placeholder={search ? '№1, Студия 626 №1, ФИО, ник…' : 'Номер или название…'}
            onChange={(v) => {
              setQ(v)
              if (!search) patch({ query: v })
              else if (!v) clear()
            }}
          />
          {search && (
            <Button type="submit" disabled={!q.trim() || busy}>
              <Search size={18} />
              Найти
            </Button>
          )}
        </form>
        {!meta.data ? (
          <Loading error={meta.error} retry={meta.retry} />
        ) : search ? (
          <>
            {!!meta.data.recent.length && (
              <div className="toolbar">
                <small>Недавние</small>
                <div className="chips">
                  {meta.data.recent.map((v) => (
                    <button type="button" key={v} onClick={() => find(v)}>
                      {v}
                    </button>
                  ))}
                </div>
                <button
                  disabled={busy}
                  type="button"
                  className="textlink"
                  onClick={() => send('/tasks/preferences', { action: 'clear' })}
                >
                  Очистить историю
                </button>
              </div>
            )}
            {f.query && (
              <div className="row wrap">
                <b>Результаты · {f.query}</b>
                <button type="button" className="textlink" onClick={clear}>
                  Сбросить всё
                </button>
              </div>
            )}
            {ready && (
              <Chips
                label="Результаты поиска"
                value={group}
                counts={d?.counts}
                options={groups}
                change={first}
              />
            )}
          </>
        ) : (
          <FilterPanel
            m={meta.data}
            f={f}
            patch={patch}
            apply={apply}
            clear={clear}
            count={count}
            prioritize={prioritize}
          />
        )}
      </section>
      {ready &&
        (!d ? (
          <Loading error={result.error} retry={result.retry} />
        ) : (
          <>
            <div className="row wrap">
              <b>
                {(search ? (groups as Record<string, string>) : tabs)[group]} · {d.counts[group]}
              </b>
              {search && group !== 'archive' && d.counts.archive > 0 && (
                <button type="button" className="textlink" onClick={() => first('archive')}>
                  Показать архив · {d.counts.archive}
                </button>
              )}
            </div>
            {!d.rows.length && !d.people.length && (
              <p className="task-empty">По этим условиям ничего нет.</p>
            )}
            {d.people.map((p) => (
              <button
                type="button"
                className="panel task-person"
                key={p.id}
                onClick={() => go('search/person/' + p.id)}
              >
                <span>
                  <b>{p.name}</b>
                  <small>
                    {[p.username ? '@' + p.username : '', ...p.org, ...p.units].filter(Boolean).join(' · ')}
                  </small>
                </span>
                <ChevronRight size={18} />
              </button>
            ))}
            {!!d.rows.length && <OrderResults rows={d.rows} selected={selected} choose={choose} />}
            {(!!page || d.more) && (
              <div className="row wrap">
                <Button
                  kind="secondary"
                  disabled={!page}
                  onClick={() => {
                    reset()
                    move(page - 1)
                  }}
                >
                  Назад
                </Button>
                <small>Страница {page + 1}</small>
                <Button
                  kind="secondary"
                  disabled={!d.more}
                  onClick={() => {
                    reset()
                    move(page + 1)
                  }}
                >
                  Дальше
                </Button>
              </div>
            )}
          </>
        ))}
    </Screen>
  )
}
