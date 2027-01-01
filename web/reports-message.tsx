import { useState } from 'react'
import { ChevronRight, Clock3, Mail, TriangleAlert } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, Submit, Tag, useApp, useLoad } from './ui'
import { asError, read, tg } from './api'
import { openOrderCounter } from './fields'
import { Choices, day, dayText, Restore, Screen, useSelection } from './reports-common'

export type Item = {
  key: string
  group: string
  text: string
  number?: number
  route: string
  version?: number
  employee?: string
  schedule?: string
  urgent?: boolean
  detail?: string
  chat?: string
  arrival?: boolean
  delay?: boolean
  dispute?: boolean
  rules?: string
  submit?: boolean
}
export type Message = {
  title: string
  day: string
  route: string
  label: string
  items: Item[]
  empty?: boolean
  skip?: boolean
  message?: string
  when?: string
  enabled?: boolean
  decisionRoute?: string
  token?: string
}
type Sent = { id: number; at: string; type: string; part: number; body: Message }
type Card = {
  telegram?: string
  number: number
  version: number
  current?: boolean
  generation: number
  updated: string
  body: {
    title: string
    next: string
    status: string
    lines: string[]
    warnings: string[]
    tags?: string
    route: string
    work: string
    chat: string
  }
}
type History = { event: string; number: number; label: string; tags: string; photo?: number; at: string }
type ChannelData = { cards: Card[]; history: History[]; messages: Sent[] }

function CardBody({ card: x, stale }: { card: Card; stale?: boolean }) {
  const { go } = useApp()
  return (
    <div className="stack tight">
      <div className="row wrap">
        <Tag>{x.body.status}</Tag>
        <strong>{x.body.next}</strong>
      </div>
      {(stale || x.current === false) && (
        <Notice>Сведения менялись. Проверь актуальную карточку перед действием.</Notice>
      )}
      {x.body.lines.map((s, i) => (
        <p key={i}>{s}</p>
      ))}
      {x.body.tags && <small>{x.body.tags}</small>}
      {x.body.warnings.map((x) => (
        <Notice key={x}>{x}</Notice>
      ))}
      <div className="rp-actions">
        {x.telegram && tg?.openTelegramLink && (
          <Button kind="secondary" onClick={() => tg?.openTelegramLink?.(x.telegram!)}>
            В рабочем канале
          </Button>
        )}
        <Button onClick={() => go(x.body.route)}>Открыть заявку</Button>
        <Button kind="secondary" onClick={() => go(x.body.work)}>
          Выдача и приём
        </Button>
        <Button kind="secondary" onClick={() => go(x.body.chat)}>
          Переписка
        </Button>
      </div>
    </div>
  )
}
export function Arrival({ n, close, expected }: { n: number; close: () => void; expected?: number }) {
  const { b, send } = useApp()
  const q = useLoad<{
    starts: string
    ends: string
    version: number
    label: string
    available: boolean
    arrival?: string
  }>('/reports/arrival/' + n, b.revision)
  const [at, setAt] = useState('')
  const [error, fail] = useState('')
  const x = q.data
  return (
    <Modal title={q.data ? 'Опаздываю · ' + q.data.label : 'Опаздываю'} close={close}>
      {!x ? (
        <Loading error={q.error} retry={q.retry} />
      ) : expected != null && x.version !== expected ? (
        <Notice>Заявка изменилась. Открой актуальную бронь.</Notice>
      ) : !x.available || Date.parse(x.ends) <= Date.parse(b.now) ? (
        <Notice>Приём прогноза по этой брони завершён.</Notice>
      ) : (
        <form
          className="stack tight"
          onSubmit={async (e) => {
            e.preventDefault()
            fail('')
            const receipt = await send(
              '/reports/arrival',
              { number: n, version: x.version, arrival: at + ':00+03:00' },
              { message: 'Время передано ответственному', onError: (e) => fail(e.message) },
            )
            if (receipt) close()
          }}
        >
          <p>Плановое начало · {date(x.starts)}. Прогноз не меняет время брони.</p>
          {x.arrival && <p>Предыдущий прогноз · {date(x.arrival)}</p>}
          <label className="field">
            Когда будешь, мск
            <input
              required
              type="datetime-local"
              value={at}
              min={day(x.starts) + 'T00:00'}
              max={day(x.ends) + 'T23:59'}
              onChange={(e) => setAt(e.target.value)}
            />
          </label>
          {error && <Notice tone="error">{error}</Notice>}
          <Submit disabled={!at}>Сообщить время</Submit>
        </form>
      )}
    </Modal>
  )
}
export function Letter({ body: x, staff = false }: { body: Message; staff?: boolean }) {
  const { go, toast } = useApp()
  const [selected, select] = useState<Card>()
  const [arrival, setArrival] = useState(0)
  const [stale, flag] = useState(false)
  const [loading, setLoading] = useState(false)
  const open = async (i: Item) => {
    if (!i.route || loading) return
    if (!i.number || !staff) {
      openOrderCounter(i.route, go)
      return
    }
    setLoading(true)
    try {
      const c = await read<Card>('/reports/card/' + i.number)
      flag(!!i.version && i.version !== c.version)
      select(c)
    } catch (e) {
      const error = asError(e)
      if (error.status === 404) {
        toast('Карточка канала недоступна. Открыта заявка.')
        go(i.route)
      } else toast(error.message)
    } finally {
      setLoading(false)
    }
  }
  return (
    <div className="stack tight rp-letter">
      <div className="row wrap">
        <h3>{x.title}</h3>
        {x.day && <small>{dayText(x.day)}</small>}
      </div>
      {x.empty && (
        <Notice>
          {x.message} {x.skip && 'Отправку пропустим.'}
        </Notice>
      )}
      {x.items.map((i, idx) => (
        <div key={i.key} className="stack compact">
          {i.group && x.items[idx - 1]?.group !== i.group && <h4 className="rp-group">{i.group}</h4>}
          <div className={'rp-msg' + (i.urgent ? ' rp-urgent' : '')}>
            {i.route ? (
              <button type="button" disabled={loading} onClick={() => open(i)}>
                {i.urgent && <TriangleAlert size={16} />}
                {i.text}
                <ChevronRight size={17} />
              </button>
            ) : (
              <p>{i.text}</p>
            )}
            {i.employee && i.schedule && (
              <button type="button" className="textlink" onClick={() => go(i.schedule!)}>
                {i.employee}
              </button>
            )}
            {(i.chat || i.detail || i.arrival || i.rules) && (
              <div className="rp-actions">
                {i.chat && (
                  <button
                    type="button"
                    className="textlink"
                    onClick={() =>
                      go(
                        i.dispute && i.number && i.version
                          ? `visit/${i.number}/dispute/${i.version}`
                          : i.chat!,
                      )
                    }
                  >
                    {i.dispute ? 'Сообщить о расхождении' : 'Связаться'}
                  </button>
                )}
                {i.detail && i.delay && (
                  <button type="button" className="textlink" onClick={() => go(i.detail!)}>
                    Перейти к возврату
                  </button>
                )}
                {i.detail && (
                  <button
                    type="button"
                    className="textlink"
                    onClick={() =>
                      go(
                        (i.delay || i.submit) && i.number && i.version
                          ? `visit/${i.number}/${i.submit ? 'submit' : 'delay'}/${i.version}`
                          : i.detail!,
                      )
                    }
                  >
                    {i.submit ? 'Сдать студию' : i.delay ? 'Задерживаюсь' : 'Открыть действие'}
                  </button>
                )}
                {i.arrival && i.number && (
                  <button
                    type="button"
                    className="textlink"
                    onClick={() =>
                      i.version ? go(`visit/${i.number}/arrival/${i.version}`) : setArrival(i.number!)
                    }
                  >
                    Опаздываю
                  </button>
                )}
                {i.rules && (
                  <button
                    type="button"
                    className="textlink"
                    onClick={() =>
                      go(i.number && i.version ? `visit/${i.number}/rules/${i.version}` : 'rules')
                    }
                  >
                    Правила студии {i.rules}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      ))}
      {!!x.route && (
        <Button kind="secondary" onClick={() => openOrderCounter(x.route, go)}>
          {x.label}
        </Button>
      )}
      {x.decisionRoute && (
        <Button kind="secondary" onClick={() => go(x.decisionRoute!)}>
          Открыть очередь
        </Button>
      )}
      {selected && (
        <Modal title={selected.body.title} close={() => select(undefined)}>
          <CardBody card={selected} stale={stale} />
        </Modal>
      )}
      {!!arrival && <Arrival n={arrival} close={() => setArrival(0)} />}
    </div>
  )
}
export function Messages({ messages }: { messages: Sent[] }) {
  const { b } = useApp()
  return (
    <div className="stack">
      {!messages.length ? (
        <div className="panel stack">
          <Mail />
          <h2>Пока нет сообщений</h2>
          <p>Здесь появятся доставленные уведомления.</p>
        </div>
      ) : (
        messages.map((m) => (
          <article key={m.id} className="panel stack tight">
            <div className="row wrap">
              <Tag>
                {m.type}
                {m.part > 1 ? ' · часть ' + m.part : ''}
              </Tag>
              <small>{date(m.at)}</small>
            </div>
            <Letter body={m.body} staff={b.rights.admin && m.type !== 'Заявителю'} />
          </article>
        ))
      )}
    </div>
  )
}
export function Inbox() {
  const { b, go } = useApp()
  const q = useLoad<{ messages: Sent[] }>('/reports/inbox', b.revision)
  return (
    <Screen
      title="Напоминания о встречах"
      actions={
        b.rights.admin ? (
          <button type="button" className="textlink" onClick={() => go('digest')}>
            Мои напоминания
          </button>
        ) : null
      }
    >
      <p className="muted">
        {b.connected
          ? 'Уведомления, доставленные в Telegram.'
          : 'Личный чат учебного бота. Все сообщения остаются на стенде.'}
      </p>
      {q.data ? (
        <Restore name="inbox">
          <Messages messages={q.data.messages} />
        </Restore>
      ) : (
        <Loading error={q.error} retry={q.retry} />
      )}
    </Screen>
  )
}
export function Channel() {
  const { b, go } = useApp()
  const q = useLoad<ChannelData>('/reports/channel', b.revision)
  const [view, setView] = useSelection('channel', 'messages')
  return (
    <>
      <Choices
        label="Рабочий канал"
        options={{ messages: 'Сводки', cards: 'Карточки', history: 'История' }}
        value={view}
        change={setView}
      />
      {!q.data ? (
        <Loading error={q.error} retry={q.retry} />
      ) : (
        <Restore name={'channel-' + view}>
          {view === 'messages' ? (
            <Messages messages={q.data.messages} />
          ) : view === 'cards' ? (
            q.data.cards.length ? (
              q.data.cards.map((x) => (
                <details className="panel" key={x.number}>
                  <summary>
                    {x.body.title} · {x.body.status}
                  </summary>
                  <CardBody card={x} />
                </details>
              ))
            ) : (
              <p>Карточек пока нет.</p>
            )
          ) : q.data.history.length ? (
            q.data.history.map((h, i) => (
              <article className="panel stack compact" key={i}>
                <strong>
                  {h.photo ? 'Фотография · ' : ''}
                  {h.event}
                </strong>
                <small>
                  {date(h.at)} · {h.tags}
                </small>
                <Button kind="secondary" onClick={() => go((h.photo ? 'work/' : 'booking/') + h.number)}>
                  Открыть · {h.label}
                </Button>
              </article>
            ))
          ) : (
            <p>Событий пока нет.</p>
          )}
        </Restore>
      )}
    </>
  )
}
export function DeliveryTime({ body }: { body: Message }) {
  return body.when ? (
    <p className="rp-time">
      <Clock3 size={16} />
      {body.enabled ? 'По расписанию' : 'Расписание выключено'} · {date(body.when)}
    </p>
  ) : null
}
