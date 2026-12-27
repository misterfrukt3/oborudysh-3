import { useState } from 'react'
import { CalendarDays, ChevronLeft, ChevronRight, Clock3, ListChecks, Search } from 'lucide-react'
import { addDay, caption, day, time } from './bookingTypes'
import { useFilter } from './fields'
import { openTeamDigest } from './reports-common'
import { Button, Loading, Modal, Notice, Tag, useApp, date } from './ui'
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
          {r.label}
          {r.kind === 'equipment' ? '' : ' ' + r.kind} · №{r.number}
        </b>
        <span>{r.title}</span>
        <small>
          {r.user}
          {r.kind === 'equipment' && r.amount ? ' · ' + r.amount + ' шт.' : ''}
        </small>
        <small>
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

function Count({ d, peak }: { d: Summary; peak: number }) {
  return (
    <span className={'task-week-summary' + (peak > 0 && d.load === peak ? ' peak' : '')}>
      <b>{taskDate(d.date)}</b>
      <small>
        Задач {d.load}
        {peak > 0 && d.load === peak ? ' · Пик' : ''}
      </small>
      <small>
        Выдач {d.issue} · Приёмов {d.receive}
      </small>
      <small>
        Студий {d.studio} · Без куратора {d.free}
      </small>
    </span>
  )
}

function Week({ data, reload, pick }: { data: Data; reload: () => void; pick: (d: string) => void }) {
  const [chosen, set] = useState('')
  const { rows, days, now } = data
  const peak = Math.max(0, ...days.map((d) => d.load))
  const hours = [...new Set(rows.map((r) => time(r.at).slice(0, 2)))].sort()
  const selected = rows.find((r) => r.key === chosen)
  return (
    <>
      <section className="task-week-grid panel" aria-label="Расписание недели">
        <span className="task-week-zone">МСК</span>
        {days.map((d) => (
          <button type="button" key={d.date} onClick={() => pick(d.date)}>
            <Count d={d} peak={peak} />
          </button>
        ))}
        {hours.map((h) => (
          <div key={h} className="task-week-line">
            <small>{h}:00</small>
            {days.map((d) => (
              <div className="task-week-cell" key={d.date}>
                {rows
                  .filter((r) => r.day === d.date && time(r.at).startsWith(h))
                  .map((r) => (
                    <button
                      key={r.key}
                      type="button"
                      className={'task-week-event' + (r.late ? ' late' : r.done ? ' done' : '')}
                      onClick={() => set(r.key)}
                    >
                      <b>
                        {time(r.at)} · №{r.number}
                      </b>
                      <span>
                        {r.label} {r.kind !== 'equipment' ? r.kind : ''}
                      </span>
                      <small>{r.staff || 'Без куратора'}</small>
                      {tag(r) && <small>{tag(r)}</small>}
                    </button>
                  ))}
              </div>
            ))}
          </div>
        ))}
        {!rows.length && <p className="task-empty">На неделе нет задач по выбранным условиям.</p>}
      </section>
      <div className="task-week-mobile stack tight">
        {days.map((d) => (
          <details key={d.date} className="panel task-details" open={day(now) === d.date || undefined}>
            <summary>
              <Count d={d} peak={peak} />
            </summary>
            <Timeline
              rows={rows.filter((r) => r.day === d.date)}
              now={now}
              live={day(now) === d.date}
              reload={reload}
            />
            <Button kind="secondary" onClick={() => pick(d.date)}>
              Открыть день
            </Button>
          </details>
        ))}
      </div>
      {selected && (
        <Modal title={date(selected.at)} close={() => set('')}>
          <TaskCard r={selected} reload={reload} />
        </Modal>
      )}
    </>
  )
}

export function Plan({ page, selected, uid }: { page: string; selected?: string; uid?: string }) {
  const { go, b, route } = useApp()
  const mine = page === 'tasks',
    digest = mine && !!selected,
    week = page === 'week'
  const today = day(b.now)
  const [when, setWhen] = useFilter('tasks.date', today)
  const [quick, setQuick] = useFilter('tasks.quick', 'all')
  const [resource, setResource] = useFilter(mine ? 'tasks.my.kind' : 'tasks.kind', 'all')
  const [staff, setStaff] = useFilter('tasks.staff', '')
  const [mode, setMode] = useFilter('tasks.my.mode', 'open')
  const [history, turn] = useFilter('tasks.history', 0)
  const [override, change] = useState(!!selected)
  const which = override && selected ? selected : when
  const who = override ? uid || '' : staff
  const filter = mine ? 'mine' : override ? 'all' : quick
  const view = digest ? 'digest' : page
  const tick = useClock()
  const query = useQuery<Data>(
    {
      view,
      date: which,
      quick: filter,
      resource: digest ? 'all' : resource,
      staff: mine ? '' : who,
      mode: mine && !digest ? mode : 'open',
      page: mine && !digest && mode !== 'open' ? history : 0,
    },
    tick,
  )
  const d = query.data
  const top = usePosition(route, !!d)
  const move = (date: string) => {
    if (!date || date < '2000-01-01' || date > '2099-12-31') return
    if (override) {
      setStaff(who)
      setQuick(filter)
      change(false)
    }
    setWhen(date)
  }
  const showDay = (date: string) => {
    move(date)
    if (page !== 'day') go('day')
  }
  const reset = () => {
    setWhen(today)
    setResource('all')
    setStaff('')
    setQuick('all')
    setMode('open')
    turn(0)
    change(false)
  }
  if (!Number.isFinite(Date.parse(which)) || addDay(which, 0) !== which)
    return (
      <Screen title="Задачи админов">
        <Notice tone="error">Проверь дату в ссылке.</Notice>
        <Button onClick={reset}>Сегодня</Button>
      </Screen>
    )
  const delta = week ? 7 : 1
  const count =
    Number(resource !== 'all') +
    (mine ? Number(mode !== 'open') : Number(!!who) + Number(filter !== 'all') + Number(which !== today))
  const heading = digest ? 'Мои задачи · ' + taskDate(which) : mine ? 'Мои задачи' : 'Задачи админов'
  const weekTitle =
    week && d?.days.length ? taskDate(d.days[0].date) + ' — ' + taskDate(d.days[6].date) : ''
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
            change={(v) => {
              if (override && !mine) move(which)
              go(v)
            }}
          />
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
        </div>
        {!mine && (
          <>
            <div className="task-datebar">
              <button
                type="button"
                className="round"
                aria-label={week ? 'Предыдущая неделя' : 'Предыдущий день'}
                onClick={() => move(addDay(which, -delta))}
              >
                <ChevronLeft size={18} />
              </button>
              <b>{weekTitle || taskDate(which)}</b>
              <button
                type="button"
                className="round"
                aria-label={week ? 'Следующая неделя' : 'Следующий день'}
                onClick={() => move(addDay(which, delta))}
              >
                <ChevronRight size={18} />
              </button>
              <div className="toolbar">
                <input
                  type="date"
                  aria-label="Дата плана"
                  value={which}
                  min="2000-01-01"
                  max="2099-12-31"
                  onChange={(e) => move(e.target.value)}
                />
                <button type="button" className="textlink" onClick={() => move(today)}>
                  {week ? 'Текущая неделя' : 'Сегодня'}
                </button>
                {!week && (
                  <button type="button" className="textlink" onClick={() => move(addDay(today, 1))}>
                    Завтра
                  </button>
                )}
              </div>
            </div>
          </>
        )}
        {mine && !digest && (
          <Chips
            label="Моя работа"
            value={mode}
            options={{ open: 'Предстоит', done: 'Выполнено', given: 'Передано коллегам' }}
            change={(v) => {
              turn(0)
              setMode(v)
            }}
          />
        )}
        {!digest && (
          <MobileFilters
            title={
              'Фильтры · ' +
              (mine ? 'Мои' : quicks[filter as keyof typeof quicks]) +
              (d ? ' · ' + d.rows.length : '')
            }
          >
            {!mine && (
              <Chips
                label="Назначения"
                value={filter}
                options={quicks}
                counts={d?.counts}
                change={(k) => {
                  move(which)
                  setQuick(k)
                  if (k === 'mine' || k === 'unclaimed') setStaff('')
                }}
              />
            )}
            <div className="task-plan-filter">
              <Chips
                label="Ресурсы"
                value={resource}
                change={(v) => {
                  turn(0)
                  setResource(v)
                }}
                options={resources}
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
          </MobileFilters>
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
      ) : week ? (
        <Week data={d} reload={query.retry} pick={showDay} />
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
            <Timeline
              rows={d.rows}
              now={d.now}
              reload={query.retry}
              live={!mine && which === day(d.now)}
              dates={mine}
            />
            {mine && !digest && mode !== 'open' && (d.more || history > 0) && (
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
              <h2>
                {mine ? 'Рабочие задачи' : 'План на день'} · {d.total}
              </h2>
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
                    <button className="textlink" type="button" onClick={() => go(x.route)} key={x.key}>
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
