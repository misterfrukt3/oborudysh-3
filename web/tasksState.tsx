import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import { ChevronRight, MessageCircle } from 'lucide-react'
import { type Brief, type Kind, kinds, period } from './bookingTypes'
import { SummaryCard } from './bookingHome'
import { TextField, useFilter } from './fields'
import { states } from './inventoryCommon'
import { Button, Loading, Modal, Notice, Tag, useApp, useLoad, date } from './ui'
import { Screen, Select, useQuery, useClock, usePosition, type Person } from './tasksCommon'
import type { Result } from './tasksOrders'

type Unit = {
  id: number
  number: number
  model: number
  status: string
  state: string
  label: string
  holder: string | null
  uid: number | null
  place: string
  inventory: string
  serial: string
  issuer: string | null
  due: string | null
  booking: number | null
  displayNo: number | null
  eta: string | null
  ready: string | null
  late: number
  missing: boolean
  fault: boolean
}
type Gear = {
  id: number
  name: string
  photo: string
  numbered: boolean
  category: string
  available: number
  blocked: boolean
  units: Unit[]
  future: { number: number; displayNo: number; user: string; count: number; start: string; end: string }[]
}
type Data = { models: Gear[]; labels: Record<string, string>; now: string }
type Card = {
  person: Person
  held: (Unit & { name: string; numbered: boolean })[]
  archive: number
  active: Brief[]
  issues: { id: number; number: number; displayNo: number; kind: Kind; text: string }[]
}
const tone = (u: Unit) =>
  u.late || u.fault || u.missing ? 'negative' : u.status === 'free' ? 'good' : 'attention'
const amount = (u: Unit, numbered: boolean) => (numbered ? '№' + u.number : u.inventory || 'Без номера')
const duration = (t: number) =>
  [t >= 3600 ? Math.floor(t / 3600) + ' ч' : '', (Math.floor(t / 60) % 60) + ' мин']
    .filter(Boolean)
    .join(' ')
const norm = (s: string) => s.toLowerCase().replace(/ё/g, 'е').replace(/№/g, '').trim()

function Physical({ u }: { u: Unit }) {
  const { go } = useApp()
  return (
    <>
      <div className="tags">
        <Tag tone={tone(u)}>{u.label}</Tag>
        <Tag>Паспорт · {states[u.state]}</Tag>
        {u.missing && <Tag tone="negative">Не найден</Tag>}
        {u.fault && <Tag tone="negative">Открытая неисправность</Tag>}
      </div>
      {!!u.late && <Notice tone="error">Просрочка · {duration(u.late)}</Notice>}
      {u.due && <span>Плановый возврат · {date(u.due)}</span>}
      {u.eta && <small>Ожидает приехать · {date(u.eta)}</small>}
      {u.ready && (
        <small>
          {u.booking ? 'Прогноз готовности после приёма' : 'Будет готов'} · {date(u.ready)}
        </small>
      )}
      {u.booking && (
        <div className="toolbar">
          <Button kind="secondary" onClick={() => go('booking/' + u.booking)}>
            Техника №{u.displayNo}
          </Button>
          <Button onClick={() => go('work/' + u.booking)}>К приёму</Button>
          <Button kind="plain" onClick={() => go('chat/' + u.booking)}>
            <MessageCircle size={16} />
            Написать держателю
          </Button>
        </div>
      )}
    </>
  )
}

function Passport({ m, u, close }: { m: Gear; u: Unit; close: () => void }) {
  const { b, go } = useApp()
  const details = useLoad<{ unit: { photo: string } }>('/stock/units/' + u.id, b.revision)
  return (
    <Modal title={m.name + ' · ' + amount(u, m.numbered)} close={close}>
      <div className="task-media">
        <img src={details.data?.unit.photo || modelPhoto(m)} alt={m.name} />
        <div className="stack compact">
          <span>Инв. · {u.inventory || 'не указан'}</span>
          <span>Серийный · {u.serial || 'не указан'}</span>
          <small>{u.holder ? 'На руках у получателя' : 'Хранение · ' + u.place}</small>
        </div>
      </div>
      {u.uid && (
        <button className="textlink" type="button" onClick={() => go('search/person/' + u.uid)}>
          Держатель · {u.holder}
          <ChevronRight size={17} />
        </button>
      )}
      {u.issuer && <small>Выдал · {u.issuer}</small>}
      <Physical u={u} />
      <Button kind="secondary" arrow onClick={() => go('inventory/' + m.id + '/' + u.id)}>
        Паспорт, история и неисправности
      </Button>
    </Modal>
  )
}

export function State() {
  const { b, go } = useApp()
  const tick = useClock()
  const { data: d, error, retry } = useLoad<Data>('/tasks/state', b.revision + ':' + tick)
  const [q, setQ] = useFilter('state.query', '')
  const [group, category] = useFilter('state.group', '')
  const [status, filter] = useFilter('state.status', '')
  const [selection, pick] = useState(0)
  const reset = usePosition('state', !!d)
  if (!d)
    return (
      <Screen title="Состояние техники">
        <Loading error={error} retry={retry} />
      </Screen>
    )
  const groups = Object.fromEntries(d.models.map((m) => [m.category, m.category]))
  const model = d.models.find((m) => m.units.some((u) => u.id === selection))
  const unit = model?.units.find((u) => u.id === selection)
  const search = norm(q)
  const shown = d.models
    .filter((m) => !group || m.category === group)
    .map((m) => {
      const base = norm(
        m.name +
          ' ' +
          m.category +
          ' ' +
          m.future.map((r) => r.user + ' Техника №' + r.displayNo).join(' '),
      ).includes(search)
      return {
        ...m,
        total: m.units.length,
        units: m.units.filter(
          (u) =>
            (!status || status === u.status) &&
            (base ||
              norm(
                [
                  u.number,
                  u.serial,
                  u.inventory,
                  u.holder,
                  u.place,
                  u.displayNo ? 'Техника №' + u.displayNo : '',
                  u.issuer,
                ].join(' '),
              ).includes(search)),
        ),
      }
    })
    .filter(
      (m) => m.units.length || (!m.total && !status && norm(m.name + ' ' + m.category).includes(search)),
    )
  const count = [group, status, search].filter(Boolean).length
  return (
    <Screen
      title="Состояние техники"
      actions={
        b.rights.senior ? (
          <Button kind="secondary" onClick={() => go('inventory')}>
            Реестр
          </Button>
        ) : undefined
      }
    >
      <section className="panel stack tight">
        <TextField label="Модель, номер, держатель или заявка" value={q} search onChange={setQ} />
        <div className="task-pair">
          <Select label="Категория" value={group} options={groups} change={category} />
          <Select label="Состояние" value={status} options={d.labels} change={filter} />
        </div>
        <div className="row wrap">
          <small>
            Моделей · {shown.length} · {date(d.now)}
          </small>
          {!!count && (
            <button
              className="textlink"
              type="button"
              onClick={() => {
                reset()
                setQ('')
                category('')
                filter('')
              }}
            >
              Сбросить всё · {count}
            </button>
          )}
        </div>
      </section>
      {!shown.length && <p className="task-empty">Подходящих экземпляров нет.</p>}
      <div className="task-stock">
        {shown.map((m) => (
          <section className="panel stack tight" key={m.id}>
            <div className="task-media">
              <img loading="lazy" src={modelPhoto(m)} alt="" />
              <div>
                <small>{m.category}</small>
                <h2>{m.name}</h2>
                <small>
                  Доступно сейчас · {m.available} из {m.total}
                </small>
              </div>
            </div>
            {m.blocked && <Notice>Модель временно недоступна для бронирования.</Notice>}
            <div className="task-numbers">
              {m.units.map((u) => (
                <button type="button" key={u.id} onClick={() => pick(u.id)}>
                  <b>{amount(u, m.numbered)}</b>
                  <Tag tone={tone(u)}>{u.label}</Tag>
                  {states[u.state] !== u.label && u.state !== 'ready' && <small>{states[u.state]}</small>}
                  {u.holder && <small>{u.holder}</small>}
                  {!!u.late && <small className="error">{duration(u.late)}</small>}
                  {u.ready && (
                    <small>
                      {u.booking ? 'Прогноз · ' : 'Готов · '}
                      {date(u.ready)}
                    </small>
                  )}
                </button>
              ))}
            </div>
            {!!m.future.length && (
              <details className="task-details">
                <summary>Брони модели · {m.future.length}</summary>
                <small>Номера выбирают при выдаче.</small>
                {m.future.map((r) => (
                  <button
                    className="task-open"
                    type="button"
                    key={r.number}
                    onClick={() => go('booking/' + r.number)}
                  >
                    <b>
                      Техника №{r.displayNo} · {r.count} шт.
                    </b>
                    <span>{r.user}</span>
                    <small>{period(r)}</small>
                  </button>
                ))}
              </details>
            )}
          </section>
        ))}
      </div>
      {unit && model && <Passport m={model} u={unit} close={() => pick(0)} />}
    </Screen>
  )
}

export function PersonWork({ uid }: { uid: number }) {
  const { b, go } = useApp()
  const tick = useClock()
  const { data: d, error, retry } = useLoad<Card>('/tasks/person/' + uid, b.revision + ':' + tick)
  const [page, move] = useFilter('tasks.person.' + uid, -1)
  const archive = useQuery<Result>(
    page < 0 ? null : { view: 'orders', group: 'archive', filters: { user: uid }, page },
  )
  usePosition('person.' + uid, !!d && (page < 0 || !!archive.data))
  if (!d)
    return (
      <Screen title="Рабочая карточка">
        <Loading error={error} retry={retry} />
      </Screen>
    )
  const gear = d.active.filter(
    (r) => r.kind === 'equipment' && !['issued', 'returned', 'problem'].includes(r.status),
  )
  const studio = d.active.filter((r) => r.kind !== 'equipment')
  const check = d.held.filter((u) => u.status === 'check').length
  const late = d.held.filter((u) => u.late).length
  return (
    <Screen
      title="Рабочая карточка"
      actions={
        <Button kind="secondary" onClick={() => go('people/' + uid)}>
          Профиль
        </Button>
      }
    >
      <div className="panel stack tight">
        <h2>{d.person.name}</h2>
        <small>
          {[d.person.username ? '@' + d.person.username : '', ...d.person.org, ...d.person.units]
            .filter(Boolean)
            .join(' · ')}
        </small>
        <div className="tags">
          <Tag>На руках · {d.held.length}</Tag>
          {!!check && <Tag tone="attention">На проверке · {check}</Tag>}
          {!!late && <Tag tone="negative">Просрочено · {late}</Tag>}
        </div>
      </div>
      <div className="task-desk">
        <section className="stack">
          <h2>Остаток по всем заявкам</h2>
          {!d.held.length && <p className="task-empty">Всё принято.</p>}
          {[...d.held]
            .sort((a, b) => b.late - a.late)
            .map((u) => (
              <div key={u.id} className="panel stack tight">
                <button
                  className="textlink"
                  type="button"
                  onClick={() => go('inventory/' + u.model + '/' + u.id)}
                >
                  {u.name} · {amount(u, u.numbered)}
                  <ChevronRight size={17} />
                </button>
                <Physical u={u} />
              </div>
            ))}
        </section>
        <div className="stack">
          {!!d.issues.length && (
            <section className="panel stack tight">
              <h2>Открытые проблемы</h2>
              {d.issues.map((v) => (
                <button
                  type="button"
                  className="task-open"
                  key={v.id}
                  onClick={() => go('work/' + v.number)}
                >
                  <b>
                    {kinds[v.kind]} №{v.displayNo}
                  </b>
                  <span>{v.text}</span>
                </button>
              ))}
            </section>
          )}
          <section className="panel stack tight">
            <h2>Предстоящие получения · {gear.length}</h2>
            {gear.map((r) => (
              <SummaryCard key={r.number} row={r} />
            ))}
          </section>
          <section className="panel stack tight">
            <h2>Студии · {studio.length}</h2>
            {studio.map((r) => (
              <SummaryCard key={r.number} row={r} />
            ))}
          </section>
          <section className="panel stack tight">
            <h2>История · {d.archive}</h2>
            {!!d.archive &&
              (page < 0 ? (
                <Button kind="secondary" onClick={() => move(0)}>
                  Открыть историю
                </Button>
              ) : archive.data ? (
                <>
                  {archive.data.rows.map((r) => (
                    <SummaryCard key={r.number} row={r} />
                  ))}
                  <div className="toolbar">
                    {page > 0 && (
                      <Button kind="secondary" onClick={() => move(page - 1)}>
                        Назад
                      </Button>
                    )}
                    {archive.data.more && (
                      <Button kind="secondary" onClick={() => move(page + 1)}>
                        Дальше
                      </Button>
                    )}
                    <Button kind="plain" onClick={() => move(-1)}>
                      Свернуть
                    </Button>
                  </div>
                </>
              ) : (
                <Loading error={archive.error} retry={archive.retry} />
              ))}
          </section>
        </div>
      </div>
    </Screen>
  )
}
