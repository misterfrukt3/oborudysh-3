import { useEffect, useId, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  CalendarDays,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  CircleAlert,
  Clock3,
  ListChecks,
  Search,
  SlidersHorizontal,
  UserRound,
  UserRoundPlus,
  UsersRound,
} from 'lucide-react'
import { addDay, caption, day, kinds, time } from './bookingTypes'
import { openOrderCounter, useFilter } from './fields'
import { openTeamDigest } from './reports-common'
import { Back, Button, Loading, Modal, Notice, Tag, useApp, date } from './ui'
import {
  Chips,
  Screen,
  Select,
  useQuery,
  useClock,
  usePosition,
  MobileFilters,
  VisitText,
  Warnings,
  type Visit,
  type FilterOption,
} from './tasksCommon'
import './tasks227.css'

type Task = Visit & {
  status: string
  statusLabel: string
  done: boolean
  successor?: string
  urgent: boolean
  late: boolean
  confirm: boolean
  day: string
  canTake: boolean
  scheduled: string
}
type Summary = { date: string; load: number; issue: number; receive: number; studio: number; free: number }
type Data = {
  now: string
  rows: Task[]
  total: number
  more: boolean
  staff: FilterOption[]
  counts: Record<string, number>
  days: Summary[]
  extra: { key: string; text: string; route: string; group: string }[]
}
const quicks = {
  all: 'Все задачи',
  mine: 'Мои',
  unclaimed: 'Без ответственного',
  review: 'На согласовании',
  issues: 'Проблемы',
  issue: 'К выдаче',
  receive: 'К приёму',
}
const resources = { all: 'Всё', equipment: 'Техника', '626': '626', '628': '628' }
const taskDate = (d: string) => caption(d, { weekday: 'short', day: 'numeric', month: 'short' })
const tag = (r: Task) =>
  r.done
    ? 'Выполнено'
    : r.successor
      ? 'Передано'
      : r.late
        ? 'Просрочено'
        : r.action === 'check'
          ? 'Проверить'
          : r.confirm
            ? 'Нужен ответ'
            : ''

function TaskCard({ r, closest = false, reload }: { r: Task; closest?: boolean; reload: () => void }) {
  const { go, send, busy } = useApp()
  const [confirm, show] = useState(false)
  const take = async () => {
    await send(
      '/tasks/take',
      { key: r.key, version: r.version, signature: r.signature, accept: true },
      { message: 'Визит добавлен в твой план' },
    )
    show(false)
    reload()
  }
  const working = !r.done && !r.successor
  return (
    <article
      className={'task-card stack tight' + (working ? '' : ' is-done') + (closest ? ' is-next' : '')}
    >
      <div className="tags">
        {closest && <Tag>Ближайшая</Tag>}
        {tag(r) && <Tag tone={r.done ? 'good' : r.late ? 'negative' : 'attention'}>{tag(r)}</Tag>}
        {!r.owner && <Tag tone="attention">Без куратора</Tag>}
        {working && r.status === 'pending' && <Tag>{r.statusLabel}</Tag>}
      </div>
      <button type="button" className="task-open" onClick={() => go('booking/' + r.number)}>
        <b>
          {r.label} · {kinds[r.kind]} №{r.displayNo}
        </b>
        <span>{r.title}</span>
        <small>
          {r.user}
          {r.kind === 'equipment' && r.amount ? ' · ' + r.amount + ' шт.' : ''}
        </small>
        <small className="task-owner" key={r.successor || r.owner || 'unassigned'}>
          {r.successor
            ? 'Передано · ' + r.successor
            : r.staff
              ? 'Исполнитель · ' + r.staff
              : 'Ожидает назначения'}
        </small>
        {!working && <small>План · {date(r.scheduled)}</small>}
      </button>
      <div className="toolbar">
        {r.canTake && (
          <Button disabled={busy} onClick={() => show(true)}>
            Взять
          </Button>
        )}
        {working && r.status !== 'pending' && !r.confirm && (
          <button type="button" className="textlink" onClick={() => go('work/' + r.number)}>
            К действию
            <ChevronRight size={16} />
          </button>
        )}
        {(r.confirm || r.status === 'pending') && (
          <button type="button" className="textlink" onClick={() => go('booking/' + r.number)}>
            К заявке
          </button>
        )}
      </div>
      {confirm && (
        <Modal title="Взять визит?" close={() => !busy && show(false)}>
          <VisitText v={r} />
          <Warnings v={r} />
          <p>Остальные назначения по этой заявке сохранятся.</p>
          <Button disabled={busy} onClick={take}>
            {r.clash?.length || r.busy ? 'Взять всё равно' : 'Подтвердить'}
          </Button>
          <Button kind="plain" disabled={busy} onClick={() => show(false)}>
            Отказаться
          </Button>
        </Modal>
      )}
    </article>
  )
}

function Timeline({
  rows,
  now,
  live = true,
  reload,
  dates = false,
}: {
  rows: Task[]
  now: string
  live?: boolean
  reload: () => void
  dates?: boolean
}) {
  if (!rows.length) return <p className="task-empty">На это время задач нет.</p>
  const next = rows.find((r) => !r.done && !r.successor && !r.urgent && r.at >= now)
  const marker = rows.findIndex((r) => r.at >= now)
  const line = (
    <div className="task-now">
      <b>{time(now)}</b>
      <span>Сейчас</span>
    </div>
  )
  return (
    <div className="task-timeline stack tight">
      {rows.map((r, i) => (
        <div className="stack compact" key={r.key}>
          {dates && r.day !== rows[i - 1]?.day && <h3>{taskDate(r.day)}</h3>}
          {live && i === marker && line}
          <div className="task-rail">
            <time dateTime={r.at}>{time(r.at)}</time>
            <TaskCard r={r} reload={reload} closest={r === next} />
          </div>
        </div>
      ))}
      {live && marker < 0 && line}
    </div>
  )
}

const weekdays = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const shortMonths = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек']
const civilDay = (d: string) => Number(d.slice(8))
const monday = (d: string) => addDay(d, -((new Date(d).getUTCDay() + 6) % 7))
const minDay = '2000-01-01'
const maxDay = '2099-12-31'
const validDay = (d: string) =>
  d >= minDay && d <= maxDay && Number.isFinite(Date.parse(d)) && addDay(d, 0) === d

function WeekStrip({ date, today, move }: { date: string; today: string; move: (value: string) => void }) {
  const first = monday(date)
  return (
    <div className="tp-strip" role="group" aria-label="Дни недели">
      {weekdays.map((label, i) => {
        const d = addDay(first, i)
        return (
          <button
            key={d}
            type="button"
            aria-label={caption(d, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}
            aria-current={d === today ? 'date' : undefined}
            aria-pressed={d === date}
            disabled={!validDay(d)}
            onClick={() => move(d)}
          >
            <span>{label}</span>
            <b>{civilDay(d)}</b>
          </button>
        )
      })}
    </div>
  )
}

// Keep native date-picking, with the displayed civil date independent of the WebView locale.
function PlanDate({ date, move }: { date: string; move: (value: string) => void }) {
  return (
    <label className="tp-picker">
      <CalendarDays size={17} aria-hidden="true" />
      <span aria-hidden="true">
        {civilDay(date)} {shortMonths[Number(date.slice(5, 7)) - 1]} {date.slice(0, 4)}
      </span>
      <input
        type="date"
        aria-label="Дата плана"
        min={minDay}
        max={maxDay}
        value={date}
        onClick={(event) => {
          try {
            event.currentTarget.showPicker?.()
          } catch {
            /* The native control remains available in restricted WebViews. */
          }
        }}
        onChange={(event) => move(event.target.value)}
      />
    </label>
  )
}

function DayStep({
  date,
  week = false,
  back = false,
  move,
}: {
  date: string
  week?: boolean
  back?: boolean
  move: (value: string) => void
}) {
  const to = addDay(date, (week ? 7 : 1) * (back ? -1 : 1))
  const Icon = week ? (back ? ChevronsLeft : ChevronsRight) : back ? ChevronLeft : ChevronRight
  return (
    <button
      type="button"
      className={'tp-step ' + (week ? 'tp-week-step ' : '') + (back ? 'tp-before' : 'tp-after')}
      aria-label={
        week
          ? back
            ? 'Предыдущая неделя'
            : 'Следующая неделя'
          : back
            ? 'Предыдущий день'
            : 'Следующий день'
      }
      disabled={!validDay(to)}
      onClick={() => move(to)}
    >
      <Icon aria-hidden="true" size={20} />
    </button>
  )
}

function weekCaption(date: string) {
  const start = monday(date)
  const end = addDay(start, 6)
  return (start.slice(0, 7) === end.slice(0, 7) ? civilDay(start) : caption(start)) + '–' + caption(end)
}

function briefAction(r: Task) {
  if (r.kind === 'equipment') return r.action === 'issue' ? 'Выдача' : 'Возврат'
  return (r.slot === 'opener' ? 'Открыть ' : 'Принять ') + r.kind
}

function TaskFlags({ r }: { r: Task }) {
  const { b } = useApp()
  const mine = r.owner === b.me.id
  const status = r.action === 'check' && !r.done && !r.successor ? 'Проверить сдачу' : tag(r)
  const Icon = r.done ? Check : r.late ? Clock3 : r.action === 'check' ? Search : CircleAlert
  return (
    <span className="tp-flags" key={[r.owner, r.successor, status, r.status].join(':')}>
      {status && (
        <span className={'tp-status ' + (r.done ? 'complete' : r.late ? 'late' : '')}>
          <Icon aria-hidden="true" size={14} />
          {status}
        </span>
      )}
      {!r.done && !r.successor && r.status === 'pending' && (
        <span className="tp-status">{r.statusLabel}</span>
      )}
      {!r.done && !r.successor && !r.owner ? (
        <span className="tp-available">
          <UserRoundPlus aria-hidden="true" size={14} />
          Без куратора
        </span>
      ) : mine && !r.successor ? (
        <span className="tp-assigned">
          <UserRound aria-hidden="true" size={14} />
          Моя
        </span>
      ) : (
        (r.staff || r.successor) && (
          <span>
            <UsersRound aria-hidden="true" size={14} />
            {r.successor || r.staff}
          </span>
        )
      )}
    </span>
  )
}

function VisitList({
  rows,
  now,
  live,
  selected,
  choose,
}: {
  rows: Task[]
  now: string
  live: boolean
  selected?: string
  choose: (key: string) => void
}) {
  const { b } = useApp()
  const done = rows.filter((r) => r.done || r.successor)
  const todo = rows.filter((r) => !r.done && !r.successor)
  const next = todo.findIndex((r) => r.at >= now)
  const line = (
    <span className="tp-now" data-current-time="">
      Сейчас · {time(now)}
    </span>
  )
  function card(r: Task) {
    return (
      <button
        key={r.key}
        type="button"
        className={'tp-visit' + (r.late ? ' tp-late' : '') + (r.owner === b.me.id ? ' tp-mine' : '')}
        aria-pressed={selected ? r.key === selected : undefined}
        onClick={() => choose(r.key)}
      >
        <span className="tp-time">
          <time dateTime={r.at}>{time(r.at)}</time>
          <span>{briefAction(r)}</span>
        </span>
        <span className="tp-event">
          <b>{r.title}</b>
          <span>
            {r.user} · №{r.displayNo}
          </span>
        </span>
        <TaskFlags r={r} />
        <ChevronRight className="tp-next" size={16} aria-hidden="true" />
      </button>
    )
  }
  return (
    <div className="tp-visits">
      {!rows.length ? (
        <p className="task-empty">На это время задач нет.</p>
      ) : (
        <>
          {todo.map((r, i) => (
            <div className="tp-line" key={r.key}>
              {live && i === next && line}
              {card(r)}
            </div>
          ))}
          {live && next < 0 && line}
          {!!done.length && (
            <details className="tp-completed">
              <summary>
                Выполнено · {done.length}
                <ChevronDown size={16} aria-hidden="true" />
              </summary>
              {done.map(card)}
            </details>
          )}
        </>
      )}
    </div>
  )
}

function Count({ d, peak, today }: { d: Summary; peak: number; today: boolean }) {
  const title = 'Выдач ' + d.issue + ' · Приёмов ' + d.receive + ' · Студий ' + d.studio
  const label = caption(d.date, { weekday: 'short', day: 'numeric' })
  return (
    <span className={'tp-count' + (today ? ' is-today' : '')} title={title}>
      <strong>
        {label[0].toLocaleUpperCase('ru') + label.slice(1)}
        {today && <span>Сегодня</span>}
      </strong>
      <span>Задач {d.load}</span>
      <span>Без куратора {d.free}</span>
      <span className="tp-meter" aria-hidden="true">
        <span style={{ width: (peak ? (100 * d.load) / peak : 0) + '%' }} />
      </span>
      <span className="sr-only-227">
        {title}
        {peak > 0 && d.load === peak ? ' · Пик' : ''}
      </span>
    </span>
  )
}

function Week({
  data,
  reload,
  pick,
  openDays,
  toggleDay,
}: {
  data: Data
  reload: () => void
  pick: (d: string) => void
  openDays: string[]
  toggleDay: (d: string, open: boolean) => void
}) {
  const [chosen, set] = useState('')
  const { rows, days, now } = data
  const peak = Math.max(0, ...days.map((d) => d.load))
  const hours = [...new Set(rows.map((r) => time(r.at).slice(0, 2)))].sort()
  const selected = rows.find((r) => r.key === chosen)
  const { b } = useApp()
  return (
    <>
      <section className="task-week-grid panel" aria-label="Расписание недели">
        <span className="task-week-zone">МСК</span>
        {days.map((d) => (
          <button type="button" key={d.date} disabled={!validDay(d.date)} onClick={() => pick(d.date)}>
            <Count d={d} peak={peak} today={d.date === day(now)} />
          </button>
        ))}
        {hours.map((h) => (
          <div className="task-week-line" key={h}>
            <small>{h}:00</small>
            {days.map((d) => (
              <div className="task-week-cell" key={d.date}>
                {rows
                  .filter((r) => r.day === d.date && time(r.at).startsWith(h))
                  .map((r) => (
                    <button
                      type="button"
                      key={r.key}
                      onClick={() => set(r.key)}
                      className={
                        'task-week-event' +
                        (r.late
                          ? ' late'
                          : r.done
                            ? ' done'
                            : r.owner === b.me.id
                              ? ' tp-mine'
                              : !r.owner
                                ? ' tp-unclaimed'
                                : '')
                      }
                    >
                      <b>
                        {time(r.at)} · №{r.displayNo}
                      </b>
                      <span>{briefAction(r)}</span>
                      <TaskFlags r={r} />
                    </button>
                  ))}
              </div>
            ))}
          </div>
        ))}
        {!rows.length && <p className="task-empty">На неделе нет задач по выбранным условиям.</p>}
      </section>
      <div className="task-week-mobile">
        {days.map((d) => (
          <details
            key={d.date}
            className="tp-week-detail"
            open={openDays.includes(d.date)}
            onToggle={(event) => {
              const open = event.currentTarget.open
              // Restoring an open <details> also fires toggle on mount.
              if (open !== openDays.includes(d.date)) toggleDay(d.date, open)
            }}
          >
            <summary>
              <Count d={d} peak={peak} today={d.date === day(now)} />
              <ChevronDown size={16} aria-hidden="true" />
            </summary>
            <small className="tp-summary">
              Выдач {d.issue} · Приёмов {d.receive} · Студий {d.studio}
            </small>
            <VisitList
              rows={rows.filter((r) => r.day === d.date)}
              now={now}
              live={d.date === day(now)}
              choose={set}
            />
            <Button kind="secondary" disabled={!validDay(d.date)} onClick={() => pick(d.date)}>
              Открыть день
            </Button>
          </details>
        ))}
      </div>
      {selected && (
        <Modal title={date(selected.at)} close={() => set('')}>
          <TaskCard key={selected.key} r={selected} reload={reload} />
        </Modal>
      )}
    </>
  )
}

function Day({ data, reload, live }: { data: Data; reload: () => void; live: boolean }) {
  const { route } = useApp()
  const { rows, now } = data
  const [picked, select] = useFilter(route + '.picked', '')
  const [dialog, open] = useState('')
  const [summary] = data.days
  const selected = rows.find((r) => r.key === picked) ?? rows.find((r) => !r.done && !r.successor)
  const mobile = rows.find((r) => r.key === dialog)
  return (
    <div className="task-day tp-day">
      <div className="tp-agenda">
        <VisitList
          rows={rows}
          now={now}
          live={live}
          selected={selected?.key}
          choose={(key) => {
            if (window.matchMedia('(min-width: 1000px)').matches) select(key)
            else open(key)
          }}
        />
        <div className="tp-total">
          <h2>План на день · {data.total}</h2>
          <small>Время по Москве</small>
          {summary && (
            <small>
              Выдач {summary.issue} · Приёмов {summary.receive} · Студий {summary.studio} · Без куратора{' '}
              {summary.free}
            </small>
          )}
          {rows.some((r) => r.late) && (
            <Tag tone="negative">Просрочено · {rows.filter((r) => r.late).length}</Tag>
          )}
          {rows.some((r) => r.action === 'check' && !r.done) && (
            <Tag tone="attention">
              Ожидают приёма · {rows.filter((r) => r.action === 'check' && !r.done).length}
            </Tag>
          )}
        </div>
      </div>
      {selected && (
        <aside className="tp-preview">
          <TaskCard key={selected.key} r={selected} reload={reload} />
        </aside>
      )}
      {mobile && (
        <Modal title={date(mobile.at)} close={() => open('')}>
          <TaskCard key={mobile.key} r={mobile} reload={reload} />
        </Modal>
      )}
    </div>
  )
}
export function Plan({ page, selected, uid }: { page: string; selected?: string; uid?: string }) {
  const { go, b, route } = useApp()
  const mine = page === 'tasks',
    digest = mine && !!selected,
    week = page === 'week'
  const today = day(b.now)
  // Both calendar tabs share the day filters. Personal tasks have a separate resource filter.
  const [when, setWhen] = useFilter('day.date', today)
  const [quick, setQuick] = useFilter('day.quick', 'all')
  const [resource, setResource] = useFilter(mine ? 'tasks.my.kind' : 'day.kind', 'all')
  const [staff, setStaff] = useFilter('day.staff', '')
  const [disclosed, showDays] = useFilter<string[] | null>('week.openDays', null)
  const [mode, setMode] = useFilter('tasks.my.mode', 'open')
  const [history, turn] = useFilter('tasks.history', 0)
  const [override, change] = useFilter(route + '.planOverride', !!selected)
  const [expanded, expand] = useFilter(route + '.showFilters', false)
  const filterId = useId()
  const which = override && selected ? selected : when
  const openDays = disclosed ?? [which]
  const focus = uid === 'issue' || uid === 'receive' ? uid : ''
  const who = override ? (focus ? '' : uid || '') : staff
  const filter = mine ? 'mine' : override ? focus || 'all' : quick
  const activeResource = digest || (override && focus) ? 'all' : resource
  const view = digest ? 'digest' : page
  const tick = useClock()
  const query = useQuery<Data>(
    {
      view,
      date: which,
      quick: filter,
      resource: activeResource,
      staff: mine ? '' : who,
      mode: mine && !digest ? mode : 'open',
      page: mine && !digest && mode !== 'open' ? history : 0,
    },
    tick,
  )
  const d = query.data
  // Quick tabs filter the rows, not their totals. Keep the labels still while
  // querying the same date, employee and resource. Never reuse the previous list.
  const scope = [view, which, who, activeResource].join('|')
  const [last, remember] = useState<{ scope: string; counts: Data['counts'] }>()
  useEffect(() => {
    if (d && !mine) remember({ scope, counts: d.counts })
  }, [scope, d, mine])
  const counts = d?.counts ?? (!query.error && last?.scope === scope ? last.counts : undefined)
  const top = usePosition(route, !!d)
  const move = (date: string) => {
    if (!validDay(date)) return
    if (date !== which) showDays(null)
    if (override) {
      setStaff(who)
      if (focus) setResource('all')
      setQuick(filter)
      change(false)
    }
    setWhen(date)
  }
  const toggleDay = (date: string, open: boolean) => {
    const remaining = openDays.filter((d) => d !== date)
    showDays(open ? [...remaining, date] : remaining)
    const next = open ? date : date === which ? remaining.at(-1) : undefined
    if (next && validDay(next)) setWhen(next)
  }
  const switchPlan = (destination: string, date = which) => {
    if (!validDay(date) || page === destination) return
    // Both routes remount. Commit the calendar date and dashboard filter before replacing the tab.
    flushSync(() => move(date))
    go(destination, true)
  }
  const reset = () => {
    showDays(null)
    setWhen(today)
    setResource('all')
    setStaff('')
    setQuick('all')
    setMode('open')
    turn(0)
    change(false)
  }
  if (!validDay(which))
    return (
      <Screen title="Задачи админов">
        <Notice tone="error">Проверь дату в ссылке.</Notice>
        <Button onClick={reset}>Сегодня</Button>
      </Screen>
    )
  const count =
    Number(activeResource !== 'all') +
    (mine ? Number(mode !== 'open') : Number(!!who) + Number(filter !== 'all') + Number(which !== today))
  const heading = digest ? 'Мои задачи · ' + taskDate(which) : 'Мои задачи'
  const pickQuick = (k: string) => {
    move(which)
    setQuick(k)
    if (k === 'mine' || k === 'unclaimed') setStaff('')
  }
  const filters = (
    <div className="task-plan-filter">
      <Chips
        label="Ресурсы"
        value={activeResource}
        options={resources}
        change={(v) => {
          if (override && focus) move(which)
          turn(0)
          setResource(v)
        }}
      />
      {!mine && (
        <Select
          label="Сотрудник"
          options={d?.staff || []}
          value={who}
          change={(v) => {
            move(which)
            setStaff(v)
            setQuick('all')
          }}
        />
      )}
      {!!count && (
        <button type="button" className="textlink" onClick={reset}>
          Сбросить всё · {count}
        </button>
      )}
    </div>
  )
  const teamLinks = (
    <>
      <button type="button" className="textlink" onClick={() => go('orders')}>
        <ListChecks size={17} /> Все заявки
      </button>
      <button type="button" className="textlink" onClick={() => go('search')}>
        <Search size={17} /> Поиск
      </button>
      <button
        type="button"
        className="textlink"
        onClick={() => {
          openTeamDigest(b.me.id)
          go('digest')
        }}
      >
        Сводка
      </button>
    </>
  )
  if (!mine) {
    const live = !week && which === today
    const extra = ['review', 'issues', 'issue', 'receive'].includes(filter)
    const active = quicks[filter as keyof typeof quicks]
    const strip = <WeekStrip date={which} today={today} move={move} />
    const split = addDay(today, 1)
    return (
      <div className={'task-screen wide stack tp-plan' + (week ? ' tp-week' : '')}>
        <div className="tp-top">
          <Back />
          <button type="button" className="tp-desk" onClick={() => go('desk')}>
            <UsersRound size={17} aria-hidden="true" /> Я в рубке
          </button>
          {live && d?.rows.length ? (
            <button
              type="button"
              className="tp-jump"
              onClick={() =>
                document.querySelector('.tp-agenda .tp-now')?.scrollIntoView({ block: 'center' })
              }
            >
              <Clock3 size={16} aria-hidden="true" />К {time(d.now)}
            </button>
          ) : null}
        </div>
        <h1 tabIndex={-1}>Расписание</h1>
        <div className="task-plan-head">
          <div className="tp-tabs" role="group" aria-label="Расписание">
            <button type="button" aria-pressed={!week} onClick={() => switchPlan('day')}>
              День
            </button>
            <button type="button" aria-pressed={week} onClick={() => switchPlan('week')}>
              Неделя
            </button>
          </div>
          <div className="tp-relative">
            {week && <PlanDate date={which} move={move} />}
            <button
              type="button"
              aria-label={week ? 'Текущая неделя' : 'Сегодня'}
              aria-pressed={today === which}
              onClick={() => move(today)}
            >
              Сегодня
            </button>
            {!week && (
              <button type="button" aria-pressed={which === split} onClick={() => move(split)}>
                Завтра
              </button>
            )}
          </div>
          <div className="tp-date">
            {week ? (
              <>
                <DayStep date={which} week back move={move} />
                <strong>{weekCaption(which)} · мск</strong>
                <DayStep date={which} week move={move} />
              </>
            ) : (
              <>
                <DayStep date={which} week back move={move} />
                <DayStep date={which} back move={move} />
                <PlanDate date={which} move={move} />
                <DayStep date={which} move={move} />
                <DayStep date={which} week move={move} />
              </>
            )}
          </div>
          {!week && (
            <div className="tp-weekbar">
              <DayStep date={which} week back move={move} />
              {strip}
              <DayStep date={which} week move={move} />
            </div>
          )}
          <div className="tp-quick" role="group" aria-label="Назначения">
            {(['all', 'mine', 'unclaimed'] as const).map((key, i) => {
              const n = counts?.[key]
              return (
                <button
                  type="button"
                  key={key}
                  aria-pressed={filter === key}
                  aria-label={quicks[key] + (n === undefined ? '' : ' ' + n)}
                  onClick={() => pickQuick(key)}
                >
                  {['Все', 'Мои', 'Свободные'][i]}
                  <b className="tp-value" key={n}>
                    {n ?? '–'}
                  </b>
                </button>
              )
            })}
            <button
              type="button"
              className="tp-more"
              aria-label={'Фильтры · ' + active + (d ? ' · ' + d.rows.length : '')}
              title="Фильтры"
              aria-expanded={expanded}
              aria-controls={filterId}
              onClick={() => expand(!expanded)}
            >
              <SlidersHorizontal size={17} aria-hidden="true" />
            </button>
          </div>
          {week && <div className="tp-week-pick">{strip}</div>}
          {(extra || who || activeResource !== 'all') && (
            <div className="tp-chosen">
              <b>
                {[
                  extra && active,
                  activeResource !== 'all' && kinds[activeResource as keyof typeof kinds],
                  who && d?.staff.find((s) => String(s.id) === who)?.name,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </b>
              {d && <span>Задач {d.total}</span>}
              <button type="button" className="textlink" onClick={reset}>
                Сбросить всё
              </button>
            </div>
          )}
          <div id={filterId} hidden={!expanded} className="tp-extra">
            <Chips
              label="Тип задачи"
              value={filter}
              options={{
                issue: quicks.issue,
                receive: quicks.receive,
                review: quicks.review,
                issues: quicks.issues,
              }}
              counts={d?.counts}
              change={pickQuick}
            />
            {filters}
          </div>
        </div>
        {!d ? (
          <Loading error={query.error} retry={query.retry} />
        ) : week ? (
          <Week
            data={d}
            openDays={openDays}
            toggleDay={toggleDay}
            reload={query.retry}
            pick={(v) => switchPlan('day', v)}
          />
        ) : (
          <Day data={d} live={live} reload={query.retry} />
        )}
        <nav className="tp-links" aria-label="Разделы работы">
          {teamLinks}
          <button type="button" className="textlink" onClick={() => go('tasks')}>
            Мои задачи
          </button>
          <button type="button" className="textlink" onClick={() => go('state')}>
            Состояние техники
          </button>
          <button type="button" className="textlink" onClick={() => go('orders/unclaimed')}>
            Без куратора
          </button>
          <button type="button" className="textlink" onClick={() => go('problems')}>
            Проблемы
          </button>
        </nav>
      </div>
    )
  }
  return (
    <Screen
      title={heading}
      actions={
        <Button onClick={() => go('desk')}>
          <Clock3 size={18} />Я в рубке
        </Button>
      }
    >
      <div className="task-plan-head stack tight">
        <div className="toolbar task-links">
          <Chips
            label="Расписание"
            value={page}
            options={{ day: 'День', week: 'Неделя', tasks: 'Мои задачи' }}
            change={(v) => go(v)}
          />
          {teamLinks}
        </div>
        {!digest && (
          <>
            <Chips
              label="Моя работа"
              value={mode}
              options={{ open: 'Предстоит', done: 'Выполнено', given: 'Передано коллегам' }}
              change={(v) => {
                turn(0)
                setMode(v)
              }}
            />
            <MobileFilters title={'Фильтры · Мои' + (d ? ' · ' + d.rows.length : '')}>
              {filters}
            </MobileFilters>
          </>
        )}
      </div>
      {digest && (
        <Notice>
          Мои срочные назначения и план по выбранным разделам личной сводки.{' '}
          <button className="textlink" type="button" onClick={() => go('tasks')}>
            Все мои задачи
          </button>
        </Notice>
      )}
      {!d ? (
        <Loading error={query.error} retry={query.retry} />
      ) : (
        <div className="task-day">
          <div className="stack">
            {digest &&
              d.extra
                .filter((x) => !x.key.startsWith('count:'))
                .map((x) => (
                  <Button kind="secondary" key={x.key} onClick={() => go(x.route)}>
                    {x.text}
                  </Button>
                ))}
            <Timeline rows={d.rows} now={d.now} reload={query.retry} live={false} dates />
            {!digest && mode !== 'open' && (d.more || history > 0) && (
              <div className="row wrap">
                <Button
                  kind="secondary"
                  disabled={!history}
                  onClick={() => {
                    top()
                    turn(history - 1)
                  }}
                >
                  Назад
                </Button>
                <small>Страница {history + 1}</small>
                <Button
                  kind="secondary"
                  disabled={!d.more}
                  onClick={() => {
                    top()
                    turn(history + 1)
                  }}
                >
                  Дальше
                </Button>
              </div>
            )}
          </div>
          <aside className="stack">
            <div className="panel stack tight">
              <h2>Рабочие задачи · {d.total}</h2>
              <small>Время по Москве</small>
              {d.rows.some((r) => r.late) && (
                <Tag tone="negative">Просрочено · {d.rows.filter((r) => r.late).length}</Tag>
              )}
              {d.rows.some((r) => r.action === 'check') && (
                <Tag tone="attention">
                  Ожидают приёма · {d.rows.filter((r) => r.action === 'check').length}
                </Tag>
              )}
              {digest &&
                d.extra
                  .filter((x) => x.key.startsWith('count:'))
                  .map((x) => (
                    <button
                      className="textlink"
                      type="button"
                      onClick={() => openOrderCounter(x.route, go)}
                      key={x.key}
                    >
                      {x.text}
                    </button>
                  ))}
              <Button kind="secondary" onClick={() => go('state')}>
                Состояние техники
              </Button>
              <Button kind="secondary" onClick={() => go('orders/unclaimed')}>
                Без куратора
              </Button>
              <Button kind="plain" onClick={() => go('problems')}>
                Проблемы
              </Button>
              {mine && (
                <Button kind="plain" onClick={() => go('digest')}>
                  <CalendarDays size={18} />
                  Личная сводка
                </Button>
              )}
            </div>
          </aside>
        </div>
      )}
    </Screen>
  )
}
