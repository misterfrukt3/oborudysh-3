import { useEffect, useState } from 'react'
import { Check, Megaphone, X } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, PageTitle, Submit, Tag, useApp, useLoad } from './ui'
import { proposedAudience, offerAudience, Picker, SampleTile, TextBox, usePen } from './talk-shared'
import type { Person } from './talk-shared'

const labels = {
  org: 'Организация участника',
  unit: 'Отдел участника',
  level: 'Уровень пользователя',
  staff: 'Полномочия сотрудника',
  has: 'Наличие заявок',
  kind: 'Тип брони или студия',
  status: 'Статус заявки',
  dates: 'Дата внутри брони',
  model: 'Модель техники',
  eventOrg: 'Организация мероприятия',
  booking: 'Номер заявки',
}
const names: Record<string, string> = {
  none: 'Без административных прав',
  admin: 'Администратор',
  senior: 'Старший администратор',
  equipment: 'Техника',
  '626': 'Студия 626',
  '628': 'Студия 628',
  pending: 'На рассмотрении',
  approved: 'Согласована',
  correction: 'На исправлении',
  cancelled: 'Отменена',
  declined: 'Отклонена',
  expired: 'Срок истёк',
  issued: 'Выдано',
  returned: 'Ждёт приёма',
  problem: 'Проблема',
  closed: 'Завершена',
}
const has: Record<string, string> = {
  any: 'Есть любая заявка',
  active: 'Есть действующая бронь',
  none: 'Нет заявок',
}
type Key = keyof typeof labels
type Value = string | number
type Filters = Partial<Record<Exclude<Key, 'has'>, Value[]>> & { has?: string }
type Options = Record<Exclude<Key, 'has' | 'dates' | 'booking' | 'model'>, string[]> & {
  model: { id: number; name: string }[]
}
type Draft = { text: string; photos: number[]; mode: 'all' | 'groups' | ''; filters: Filters }
type BookingRef = { id: number; displayNo: number; kind: string; label: string }
type Batch = Draft & {
  bookingRefs: BookingRef[]
  number: number
  version: number
  at: string
  sent: string | null
  count: number
  delivered: number
  failed: number
  excluded: number[]
  audience: (Person & { delivered: string | null; attempts: number })[]
}
type Config = { options: Options; history: Batch[] }
const clean: Draft = { text: '', photos: [], mode: '', filters: {} }

function label(options: Options, key: Key, val: Value) {
  if (key === 'model') return options.model.find((x) => x.id === val)?.name || 'Модель №' + val
  if (key === 'has') return has[val] || String(val)
  if (key === 'dates') return String(val).split('-').reverse().join('.')
  return names[val] || String(val)
}
function AddDate({ values, add }: { values: Value[]; add: (v: Value) => void }) {
  const [value, set] = useState('')
  const ok = !!value && !values.includes(value)
  const submit = () => {
    if (!ok) return
    add(value)
    set('')
  }
  return (
    <div className="stack tight">
      <input
        aria-label={labels.dates}
        type="date"
        min="2000-01-01"
        value={value}
        onChange={(e) => set(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            submit()
          }
        }}
      />
      <Button kind="secondary" disabled={!ok} onClick={submit}>
        Добавить дату
      </Button>
    </div>
  )
}

function BookingSearch({ values, add }: { values: Value[]; add: (v: Value) => void }) {
  const { b } = useApp()
  const [input, setInput] = useState('')
  const [query, find] = useState('')
  const valid = /^[1-9][0-9]{0,15}$/.test(input)
  const lookup = useLoad<{ items: BookingRef[] }>(
    query ? '/talk/broadcasts/find/' + query : null,
    b.revision,
  )
  return (
    <div className="stack tight">
      <input
        type="text"
        inputMode="numeric"
        maxLength={16}
        aria-label={labels.booking}
        value={input}
        onChange={(e) => {
          setInput(e.target.value)
          find('')
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            if (valid) find(input)
          }
        }}
      />
      <Button kind="secondary" disabled={!valid} onClick={() => find(input)}>
        Найти заявку
      </Button>
      {query &&
        (!lookup.data ? (
          <Loading error={lookup.error} retry={lookup.retry} />
        ) : lookup.data.items.length ? (
          <div className="chips">
            {lookup.data.items.map((x) => (
              <button
                type="button"
                key={x.id}
                disabled={values.includes(x.id) || values.length >= 500}
                onClick={() => add(x.id)}
              >
                {values.includes(x.id) ? 'Выбрано' : 'Добавить'} · {x.label}
              </button>
            ))}
          </div>
        ) : (
          <small>Заявок с таким номером нет.</small>
        ))}
    </div>
  )
}

const bookingPage = 100
function ChosenBookings({ values, remove }: { values: Value[]; remove: (v: Value) => void }) {
  const { b } = useApp()
  const selection = useLoad<{ items: BookingRef[] }>(
    '/talk/broadcasts/selected/' + values.join('-'),
    b.revision,
  )
  if (!selection.data) return <Loading error={selection.error} retry={selection.retry} />
  const names = new Map(selection.data.items.map((item) => [item.id, item.label]))
  return (
    <div className="chips">
      {values.map((id) => (
        <button type="button" key={id} aria-pressed="true" onClick={() => remove(id)}>
          {names.get(Number(id)) || 'Заявка недоступна'}
          <X size={15} />
        </button>
      ))}
    </div>
  )
}

function Conditions({
  value: f,
  options,
  edit,
  bookingRefs,
}: {
  value: Filters
  options: Options
  bookingRefs?: BookingRef[]
  edit?: (v: Filters) => void
}) {
  const used = Object.keys(f) as Key[]
  const available = (Object.keys(labels) as Key[]).filter((k) => !used.includes(k))
  return (
    <div className="stack tight">
      {edit && (
        <small>
          Выбери одно или несколько значений в каждом условии. Все условия брони должны совпасть в одной
          заявке.
        </small>
      )}
      {used.map((k) => {
        const current = f[k]
        const values = Array.isArray(current) ? current : current ? [current] : []
        const toggle = (v: Value) =>
          edit?.({ ...f, [k]: values.includes(v) ? values.filter((x) => x !== v) : [...values, v] })
        return (
          <div key={k} className="subcard stack tight">
            <div className="row">
              <b>{labels[k]}</b>
              {!!edit && (
                <button
                  type="button"
                  className="round"
                  aria-label={'Убрать условие ' + labels[k]}
                  onClick={() => {
                    const copy = { ...f }
                    delete copy[k]
                    edit(copy)
                  }}
                >
                  <X size={15} />
                </button>
              )}
            </div>
            {k === 'booking' ? (
              edit ? (
                <>
                  <BookingSearch values={values} add={toggle} />
                  {Array.from({ length: Math.ceil(values.length / bookingPage) }, (_, i) => (
                    <ChosenBookings
                      key={i}
                      values={values.slice(i * bookingPage, (i + 1) * bookingPage)}
                      remove={toggle}
                    />
                  ))}
                </>
              ) : (
                <p>{bookingRefs?.map((x) => x.label).join(', ') || 'Заявка недоступна'}</p>
              )
            ) : !edit ? (
              <p>{values.map((v) => label(options, k, v)).join(', ')}</p>
            ) : k === 'has' ? (
              <select
                aria-label={labels[k]}
                value={f.has}
                onChange={(e) => edit({ ...f, has: e.target.value })}
              >
                {Object.entries(has).map(([v, n]) => (
                  <option key={v} value={v}>
                    {n}
                  </option>
                ))}
              </select>
            ) : k === 'dates' ? (
              <>
                <AddDate values={values} add={toggle} />
                <div className="chips">
                  {values.map((item) => (
                    <button type="button" key={item} aria-pressed="true" onClick={() => toggle(item)}>
                      {label(options, k, item)}
                      <X size={15} />
                    </button>
                  ))}
                </div>
              </>
            ) : (
              <div className="chips tk-options">
                {(k === 'model' ? options.model.map((x) => x.id) : options[k]).map((v) => (
                  <button type="button" key={v} aria-pressed={values.includes(v)} onClick={() => toggle(v)}>
                    {values.includes(v) && <Check size={16} />}
                    {label(options, k, v)}
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      })}
      {edit && available.length > 0 && (
        <select
          aria-label="Добавить условие"
          value=""
          onChange={(e) => {
            const k = e.target.value
            if (k) edit({ ...f, [k]: k === 'has' ? 'active' : [] })
          }}
        >
          <option value="">Добавить условие</option>
          {available.map((k) => (
            <option key={k} value={k}>
              {labels[k]}
            </option>
          ))}
        </select>
      )}
    </div>
  )
}

function Preview({
  batch: x,
  options,
  back,
  open,
  done,
}: {
  batch: Batch
  options: Options
  back: () => void
  open: (n: number) => void
  done: () => void
}) {
  const { busy, send } = useApp()
  const [excluded, set] = useState(x.excluded)
  const [confirm, review] = useState(false)
  const [error, fail] = useState('')
  const changed = excluded.length !== x.excluded.length || excluded.some((id) => !x.excluded.includes(id))
  const total = x.audience.length - excluded.length
  const recalc = async () => {
    fail('')
    const r = await send(
      '/talk/broadcasts',
      { text: x.text, photos: x.photos, mode: x.mode, filters: x.filters, excluded },
      { onError: (e) => fail(e.message) },
    )
    if (r?.number) open(r.number)
  }
  const submit = async () => {
    if (changed || busy) return
    const r = await send(
      '/talk/broadcasts/' + x.number,
      { action: x.sent ? 'retry' : 'send', version: x.version, confirm: true },
      { onError: (e) => fail(e.message) },
    )
    review(false)
    if (r) {
      done()
      fail('')
    }
  }
  return (
    <div className="panel stack">
      <div className="row wrap">
        <h2>{x.sent ? 'Результат рассылки' : 'Проверь сообщение'}</h2>
        <Tag>№{x.number}</Tag>
      </div>
      <div className="tk-post">
        <Megaphone size={18} />
        <p className="tk-copy">{x.text}</p>
        {!!x.photos.length && (
          <div className="tk-pics">
            {x.photos.map((v, i) => (
              <SampleTile sample={v} key={i} />
            ))}
          </div>
        )}
      </div>
      <b>{x.mode === 'all' ? 'Всем подтверждённым участникам' : 'По группам'}</b>
      <Conditions value={x.filters} options={options} bookingRefs={x.bookingRefs} />
      {x.sent && (
        <>
          <div className="tk-results">
            <div>
              <strong>{x.delivered}</strong>Доставлено
            </div>
            <div>
              <strong>{x.failed}</strong>Не доставлено
            </div>
          </div>
          <small>Доставка на стенде не означает, что сообщение прочитали.</small>
        </>
      )}
      <h3>Получатели · {total}</h3>
      {x.audience.length === 0 && <p>По этим условиям никого не нашли. Проверь фильтры.</p>}
      <div className="stack tight tk-audience">
        {x.audience.map((u) => (
          <label key={u.id} className="check">
            <input
              type="checkbox"
              checked={!excluded.includes(u.id)}
              disabled={busy || !!x.sent}
              onChange={(e) =>
                set(e.target.checked ? excluded.filter((v) => v !== u.id) : [...excluded, u.id])
              }
            />
            <span>
              <b>{u.name}</b> {u.username && '@' + u.username}
              {x.sent && (
                <small className="tk-block">
                  {excluded.includes(u.id)
                    ? 'Исключён'
                    : u.delivered
                      ? 'Доставлено · ' + date(u.delivered)
                      : 'Не доставлено'}
                </small>
              )}
            </span>
          </label>
        ))}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {changed ? (
        <Button disabled={busy} onClick={() => void recalc()}>
          Пересчитать список
        </Button>
      ) : (
        (!x.sent || x.failed > 0) && (
          <Button disabled={busy || !total} onClick={() => review(true)}>
            {x.sent ? 'Повторить для неуспешных' : 'Перейти к отправке'}
          </Button>
        )
      )}
      <Button kind="secondary" disabled={busy} onClick={back}>
        {x.sent ? 'К рассылкам' : 'Вернуться к тексту и условиям'}
      </Button>
      {confirm && (
        <Modal
          title={x.sent ? 'Повторить недоставленные?' : 'Отправить на стенде?'}
          close={() => {
            if (!busy) review(false)
          }}
        >
          <p>
            Получателей · {x.sent ? x.failed : x.count}. Реальные сообщения в Telegram отправлены не будут.
          </p>
          <p className="tk-copy">{x.text}</p>
          <Button disabled={busy} onClick={() => void submit()}>
            {busy ? 'Отправляем…' : 'Подтвердить отправку'}
          </Button>
          <Button kind="plain" disabled={busy} onClick={() => review(false)}>
            Отмена
          </Button>
        </Modal>
      )}
    </div>
  )
}

export default function Broadcast() {
  const { b, send, busy } = useApp()
  const config = useLoad<Config>('/talk/broadcasts', b.revision)
  const [draft, set, clear] = usePen<Draft>('broadcast', clean)
  const [bookings, choose] = useState(() => proposedAudience(b.me.id))
  useEffect(() => {
    offerAudience([])
  }, [])
  const [id, open] = useState(0)
  const [ownPreview, setOwnPreview] = useState(false)
  const [error, fail] = useState('')
  const batch = useLoad<Batch>(id ? '/talk/broadcasts/' + id : null, b.revision)
  const preview = async () => {
    if (!draft.mode || busy) return
    fail('')
    const r = await send('/talk/broadcasts', draft, {
      onError: (e) => fail(Object.values(e.fields)[0] || e.message),
    })
    if (r?.number) {
      setOwnPreview(true)
      open(r.number)
      config.retry()
    }
  }
  if (!config.data) return <Loading error={config.error} retry={config.retry} />
  const opt = config.data
  return (
    <div className="tk narrow stack">
      <PageTitle title="Рассылки" back />
      <Notice>Учебная отправка. Сообщения появятся только в локальном чате бота.</Notice>
      {id ? (
        batch.data ? (
          <Preview
            key={id}
            batch={batch.data}
            options={opt.options}
            open={open}
            back={() => open(0)}
            done={() => {
              batch.retry()
              config.retry()
              if (ownPreview) clear()
            }}
          />
        ) : (
          <Loading error={batch.error} retry={batch.retry} />
        )
      ) : (
        <>
          <form
            className="panel stack"
            onSubmit={(e) => {
              e.preventDefault()
              void preview()
            }}
          >
            <fieldset disabled={busy} className="tk-fields stack">
              <TextBox
                title="Сообщение"
                value={draft.text}
                set={(text) => set({ ...draft, text })}
                limit={1600}
              />
              <Picker value={draft.photos} set={(photos) => set({ ...draft, photos })} />
              <h3>Кому отправить</h3>
              {!!bookings.length && (
                <div className="subcard stack">
                  <strong>Заявки из реестра · {bookings.length}</strong>
                  {bookings.length > 500 ? (
                    <p>Выбери в реестре до 500 заявок за раз.</p>
                  ) : (
                    <>
                      <p>
                        Можно выбрать авторов этих заявок вместо текущих условий отбора. Текст и фотографии
                        сохранятся.
                      </p>
                      <Button
                        kind="secondary"
                        onClick={() => {
                          set({ ...draft, mode: 'groups', filters: { booking: bookings } })
                          choose([])
                        }}
                      >
                        Выбрать авторов из реестра
                      </Button>
                    </>
                  )}
                  <button className="textlink" type="button" onClick={() => choose([])}>
                    Скрыть предложение
                  </button>
                </div>
              )}
              <div className="chips">
                <button
                  type="button"
                  aria-pressed={draft.mode === 'all'}
                  onClick={() => set({ ...draft, mode: 'all', filters: {} })}
                >
                  Всем
                </button>
                <button
                  type="button"
                  aria-pressed={draft.mode === 'groups'}
                  onClick={() => set({ ...draft, mode: 'groups' })}
                >
                  По группам
                </button>
              </div>
              {draft.mode === 'all' && (
                <small>
                  Подтверждённые участники, принявшие действующие правила и имеющие доступ к приложению.
                </small>
              )}
              {draft.mode === 'groups' && (
                <Conditions
                  value={draft.filters}
                  options={opt.options}
                  edit={(filters) => set({ ...draft, filters })}
                />
              )}
            </fieldset>
            {error && <Notice tone="error">{error}</Notice>}
            <Submit disabled={!draft.mode || !draft.text.trim()}>Посмотреть получателей</Submit>
          </form>
          {!!opt.history.length && (
            <div className="panel stack">
              <h2>Последние рассылки</h2>
              {opt.history.map((x) => (
                <button
                  key={x.number}
                  className="tk-row"
                  type="button"
                  onClick={() => {
                    setOwnPreview(false)
                    open(x.number)
                  }}
                >
                  <small>
                    №{x.number} · {date(x.at)} ·{' '}
                    {x.sent ? 'Доставлено ' + x.delivered + ' из ' + x.count : 'Предпросмотр'}
                  </small>
                  <strong className="tk-truncate">{x.text}</strong>
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}
