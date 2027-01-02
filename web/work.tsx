import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import { day, kinds, time } from './bookingTypes'
import { ArrowRight, ChevronRight, MessageCircle, Settings2, ShieldCheck } from 'lucide-react'
import { Button, Loading, Modal, Notice, PageTitle, Tag, date, useApp, useLoad } from './ui'
import {
  Compatibility,
  Note,
  Surface,
  type Props,
  type Send,
  type Card,
  type CaseDetail,
  type Case,
  type Log,
  type Config,
} from './work-common'
import { Photos, Photo } from './work-media'
import { Assembly, Issue } from './work-issue'
import { Accessory, ETA, Held, Permit, Receive, Studio, SubmitReturn } from './work-return'
import './work.css'

const states: Record<string, string> = {
  pending: 'На согласовании',
  approved: 'Согласовано',
  issued: 'На руках',
  returned: 'Ожидает приёма',
  problem: 'На проверке',
  closed: 'Завершено',
  cancelled: 'Отменено',
  correction: 'На исправлении',
  declined: 'Отклонено',
  expired: 'Срок истёк',
}
function Review({ entry, save }: { entry: Log; save: Send }) {
  const { busy } = useApp()
  const [reason, setReason] = useState('')
  return (
    <article className="panel stack">
      <h2>Проверить изменения</h2>
      <p>{entry.summary}</p>
      <small>
        {entry.actor} · {date(entry.at)}
      </small>
      <Note
        label="Основание решения"
        limit={400}
        value={reason}
        onChange={setReason}
        placeholder="Для отказа укажи причину"
      />
      <div className="toolbar">
        <Button
          disabled={busy}
          onClick={() =>
            void save('review', { event: entry.id, accept: true, reason }, 'Состав согласован')
          }
        >
          Согласовать
        </Button>
        <Button
          disabled={busy || !reason.trim()}
          kind="danger"
          onClick={() =>
            void save('review', { event: entry.id, accept: false, reason }, 'Решение записано')
          }
        >
          Отклонить
        </Button>
      </div>
    </article>
  )
}
function Proposal({ card, save }: Props) {
  const { busy } = useApp()
  if (!card.proposal) return null
  return (
    <article className="panel stack">
      <h2>Замена модели</h2>
      <div className="wk-compare">
        {(['before', 'after'] as const).map((key) => (
          <div className="subcard stack tight" key={key}>
            <strong>{key === 'before' ? 'Согласовано' : 'Предложено'}</strong>
            {card.proposal![key].map((x, i) => (
              <div className="wk-preview" key={i}>
                <Surface src={modelPhoto(x)} />
                <p>
                  {x.name} × {x.quantity}
                </p>
              </div>
            ))}
          </div>
        ))}
      </div>
      <Compatibility models={card.proposal.after} own={card.own} />
      {card.actions.includes('accept') && (
        <>
          <Button disabled={busy} onClick={() => void save('accept', {}, 'Замена согласована')}>
            Подходит, заменить
          </Button>
          <Button
            kind="secondary"
            disabled={busy}
            onClick={() => void save('refuse', {}, 'Исходный состав сохранён')}
          >
            Оставить исходный состав
          </Button>
        </>
      )}
      {card.actions.includes('withdraw') && (
        <Button
          kind="secondary"
          disabled={busy}
          onClick={() => void save('withdraw', {}, 'Предложение отозвано')}
        >
          Отозвать предложение
        </Button>
      )}
    </article>
  )
}
function CasesList({ card, save }: Props) {
  const { go } = useApp()
  return (
    <div className="panel stack">
      <h2>Проблемы</h2>
      {card.issues.map((x) => (
        <div key={x.id} className="subcard stack tight">
          <strong>{x.item}</strong>
          <p>
            {x.title} · {x.result}
          </p>
          <Button kind="plain" onClick={() => go('problems/' + x.id)}>
            Случай №{x.id}
            <ChevronRight size={17} />
          </Button>
          {x.kind === 'incomplete' && !x.complete && !x.resolved && card.actions.includes('part') && (
            <Accessory card={card} save={save} caseId={x.id} />
          )}
        </div>
      ))}
    </div>
  )
}
function Events({ card }: { card: Card }) {
  return (
    <details className="panel wk-more">
      <summary>История передач · {card.log.length}</summary>
      <div className="stack">
        {card.log.map((x) => (
          <div className="wk-log" key={x.id}>
            <strong>{x.event}</strong>
            <small>
              {date(x.at)} · {x.actor}
            </small>
            {x.summary && <p>{x.summary}</p>}
            {x.note && <p>{x.note}</p>}
            <Photos booking={card.number} ids={x.photos} />
            {x.photosExpired && (
              <small>
                {x.photos.length
                  ? 'Срок хранения части фотографий истёк.'
                  : 'Срок хранения фотографий истёк.'}
              </small>
            )}
            <small>{x.tag}</small>
          </div>
        ))}
      </div>
    </details>
  )
}
type Mode = 'issue' | 'extra' | 'exchange'
function Session({
  card,
  retry,
  invalidate,
  confirm,
}: {
  card: Card
  retry: () => void
  invalidate: () => void
  confirm: (s: string) => void
}) {
  const { go, busy, send } = useApp()
  const [error, setError] = useState('')
  const [mode, setMode] = useState<Mode | null>(null)
  const [old, setOld] = useState<number>()
  const room = card.kind !== 'equipment',
    number = card.number,
    previous = card.previousStudio,
    has = (s: string) => card.actions.includes(s)
  const save: Send = async (action, details = {}, message = 'Готово') => {
    setError('')
    confirm('')
    const r = await send(
      '/work/' + number,
      { action, version: card.version, ...details },
      {
        onError: (e) => {
          setError(e.message)
          retry()
        },
      },
    )
    if (r) {
      confirm(message)
      invalidate()
      document.querySelector<HTMLElement>('.work')?.scrollTo({ top: 0 })
      return true
    }
    return false
  }
  const props = { card, save }
  const studioWaiting =
    room && ['approved', 'issued'].includes(card.status) && Date.parse(card.now) >= Date.parse(card.start)
  const opens = mode && has(mode)
  const issuing = opens && mode === 'issue'
  const receiving = !opens && has('receive')
  const handling = issuing || receiving
  const heading = issuing
    ? 'Выдача техники'
    : receiving
      ? 'Приём техники'
      : kinds[card.kind] + ' №' + card.displayNo
  const status = card.originalStudioClosed ? (
    <Tag tone="negative">Студия закрыта</Tag>
  ) : (
    <Tag>{room && card.status === 'issued' ? 'Студия передана' : states[card.status] || 'Проверка'}</Tag>
  )
  const overview = (
    <section className="panel stack tight">
      {handling ? (
        <div className="row wrap">
          <h2>
            {kinds[card.kind]} №{card.displayNo}
          </h2>
          {status}
        </div>
      ) : (
        <h2>{card.title}</h2>
      )}
      {handling && <p>{card.title}</p>}
      <p>{card.holder}</p>
      <div className="wk-time">
        <div>
          <small>Начало</small>
          <strong>{date(card.start)}</strong>
        </div>
        <div>
          <small>{room ? 'Окончание' : 'Вернуть до'}</small>
          <strong>{date(card.end)}</strong>
        </div>
      </div>
      {room && card.needs.length > 0 && (
        <div className="tags">
          {card.needs.map((s) => (
            <Tag key={s}>{s}</Tag>
          ))}
        </div>
      )}
      {room && <small>Открытие · {card.openerName || 'Нет назначения'}</small>}
      <small>Приём · {card.responsible || 'Нет назначения'}</small>
      <div className="toolbar">
        <Button kind="secondary" onClick={() => go('booking/' + number)}>
          К брони
        </Button>
        <Button kind="plain" onClick={() => go('chat/' + number)}>
          <MessageCircle size={17} />
          {card.owner && !room && card.held.length ? 'Сообщить о расхождении' : 'Чат брони'}
        </Button>
      </div>
    </section>
  )
  return (
    <div className={handling ? 'stack wk-handling' : 'stack'} data-step={opens ? mode : card.status}>
      <PageTitle title={heading} back share={'work/' + number}>
        {!handling && status}
      </PageTitle>
      {card.originalStudioClosed && (
        <Notice tone="error">
          На выбранное время студия закрыта. Уточни дальнейшие действия в чате брони.
        </Notice>
      )}
      {card.mismatches.map((m, i) => (
        <Notice key={i}>
          <strong>Различие номеров · {m.name}</strong>
          <p>
            Ожидался №{m.expected}, принесли №{m.presented}. Сообщи в чате, если нашёл вещь.
          </p>
        </Notice>
      ))}
      {card.toReturn.map((request, i) => (
        <Notice key={i} tone="error">
          <strong>
            Верни до {date(card.end)} · {request.items}
          </strong>
          <p>{request.reason}</p>
        </Notice>
      ))}
      {!handling && overview}
      {issuing && (
        <section className="panel wk-borrower">
          <div>
            <strong>{card.holder}</strong>
            <small>
              №{card.displayNo} · {card.title}
            </small>
          </div>
          <div>
            <small>Вернуть до</small>
            <strong title={date(card.end)}>
              {day(card.now) === day(card.end) ? time(card.end) : date(card.end)}
            </strong>
          </div>
        </section>
      )}
      {error && (
        <div className="wk-alert">
          <Notice tone="error">{error}</Notice>
        </div>
      )}
      {card.proposal && <Proposal {...props} />}
      {card.reviewPending && (
        <Notice>Изменение состава проверяется. Возврат вещей доступен до решения.</Notice>
      )}
      {has('review') && card.reviews.map((x) => <Review key={x.id} entry={x} save={save} />)}
      {!opens && <Assembly card={card} />}
      {has('issue') && !opens && (
        <Button
          onClick={() => {
            setMode('issue')
            document.querySelector<HTMLElement>('.work')?.scrollTo({ top: 0 })
          }}
        >
          Сверить и выдать <ArrowRight size={19} />
        </Button>
      )}
      {!room && card.admin && card.status === 'approved' && !has('issue') && (
        <Notice>{card.hints.issue || 'Передаёт назначенный сотрудник или старший.'}</Notice>
      )}
      {room && card.admin && card.status === 'approved' && !has('open') && card.hints.open && (
        <div className="stack tight">
          <Notice>{card.hints.open}</Notice>
          <div className="toolbar">
            {previous && (
              <Button kind="secondary" onClick={() => go('booking/' + previous.number)}>
                Предыдущая бронь №{previous.displayNo}
              </Button>
            )}
            <Button
              kind="plain"
              disabled={busy}
              onClick={() => {
                setError('')
                retry()
              }}
            >
              Проверить ещё раз
            </Button>
          </div>
        </div>
      )}
      {room && has('open') && (
        <Button
          kind="secondary"
          disabled={busy}
          onClick={() => void save('open', {}, 'Передача помещения записана')}
        >
          Отметить передачу студии
        </Button>
      )}
      {studioWaiting && !card.owner && !previous && (
        <Notice>Ожидаем фото от автора брони. После отправки можно будет принять помещение.</Notice>
      )}
      {room && card.owner && card.status === 'approved' && !studioWaiting && !card.originalStudioClosed && (
        <Notice>
          Снимки можно отправить с начала брони. Даже если сотрудник рядом, заверши съёмку со своего
          аккаунта.
        </Notice>
      )}
      {opens && mode ? (
        <Issue
          {...props}
          mode={mode}
          old={old}
          close={(refresh) => {
            setMode(null)
            if (refresh) invalidate()
          }}
        />
      ) : (
        <>
          {card.submitted && card.status === 'returned' && (
            <section className="panel stack tight">
              <h2>Фото от автора</h2>
              <small>{date(card.submitted)}</small>
              <Photos booking={number} ids={card.submittedPhotos} />
              {card.submissionNote && <p>{card.submissionNote}</p>}
              <Notice>
                Материалы получены. Сотрудник должен проверить {room ? 'помещение' : 'комплект'} и
                подтвердить приём.
              </Notice>
            </section>
          )}
          {receiving && <Receive {...props} />}
          {card.held.length > 0 && (
            <section className="panel stack tight">
              <div className="row wrap">
                <h2>Сейчас на руках</h2>
                <Tag>{card.held.length} шт.</Tag>
              </div>
              {card.held.map((p) => (
                <div key={p.unit} className="stack compact">
                  <Held
                    piece={p}
                    exchange={
                      has('exchange')
                        ? () => {
                            setOld(p.unit)
                            setMode('exchange')
                          }
                        : undefined
                    }
                  />
                  <Photos booking={number} ids={p.photos} />
                </div>
              ))}
              {has('extra') && (
                <Button kind="secondary" onClick={() => setMode('extra')}>
                  Выдать ещё
                </Button>
              )}
            </section>
          )}
          {card.handovers.map((h) => (
            <div className="panel stack tight" key={h.id}>
              <h2>Сверь номер на наклейке</h2>
              <p>
                {h.name} №{h.number}
              </p>
              <p>
                Если эта вещь у тебя, она войдёт в твою заявку. Верни до {date(card.end)}. Если номер
                другой, напиши в чате.
              </p>
              <Button
                disabled={busy}
                onClick={() => void save('handover', { case: h.id }, 'Номер подтверждён')}
              >
                Подтверждаю, №{h.number} у меня
              </Button>
            </div>
          ))}
          {has('submit') && <SubmitReturn {...props} />}
          {!room && card.owner && card.status === 'issued' && !has('submit') && (
            <Notice>
              {card.permit ? (
                <>
                  <strong>
                    {card.permit.place} · до {date(card.permit.until)}
                  </strong>
                  <p>{card.hints.submit}</p>
                </>
              ) : (
                'Передай вещи сотруднику лично. Для сдачи без встречи запроси разрешение в чате.'
              )}
            </Notice>
          )}
          {has('eta') && <ETA {...props} />}
          {has('permit') && <Permit {...props} />}
          {has('studio') && <Studio {...props} />}
          {!room && card.admin && ['issued', 'returned'].includes(card.status) && !has('receive') && (
            <Notice>
              {card.hints.receive || 'Приём доступен ответственному сотруднику или старшему.'}
            </Notice>
          )}
          {card.received && <Notice tone="success">Осмотр помещения записан {date(card.received)}.</Notice>}
          {card.status === 'problem' && (
            <Notice>Для завершения нужно решение старшего. Связаться с командой можно в чате брони.</Notice>
          )}
          {card.status === 'closed' && <Notice tone="success">Проверка завершена. Бронь закрыта.</Notice>}
          {card.issues.length > 0 && <CasesList {...props} />}
          {card.log.length > 0 && <Events card={card} />}
        </>
      )}
      {handling && overview}
    </div>
  )
}
function Problems({ items }: { items: Case[] }) {
  const { go, b } = useApp()
  const [archive, setArchive] = useState(false)
  const visible = items.filter((x) => !!x.resolved === archive)
  return (
    <div className="stack">
      <PageTitle title="Проблемы" back />
      <div className="wk-choices" data-motion-track="">
        {['На проверке', 'Решённые'].map((title, i) => (
          <Button
            key={title}
            aria-pressed={archive === !!i}
            kind={archive === !!i ? 'primary' : 'secondary'}
            onClick={() => setArchive(!!i)}
          >
            {title} · {items.filter((x) => !!x.resolved === !!i).length}
          </Button>
        ))}
      </div>
      {!visible.length && (
        <div className="panel">
          <p>{archive ? 'Решений пока нет.' : 'Все случаи разобраны.'}</p>
        </div>
      )}
      {visible.map((x) => (
        <button type="button" className="panel wk-case" key={x.id} onClick={() => go('problems/' + x.id)}>
          <div className="stack compact">
            <small>
              Случай №{x.id} · {date(x.at)} · {kinds[x.bookingKind]} №{x.displayNo}
            </small>
            <strong>{x.item}</strong>
            <p>
              {x.title} · {x.result}
            </p>
          </div>
          <ChevronRight size={21} />
        </button>
      ))}
      {b.rights.senior && (
        <Button kind="plain" onClick={() => go('work-settings')}>
          <Settings2 size={18} /> Условия сдачи
        </Button>
      )}
    </div>
  )
}
function Problem({ item: x, retry }: { item: CaseDetail; retry: () => void }) {
  const { send, go, busy, b } = useApp()
  const [reason, setReason] = useState('')
  const [choice, choose] = useState('')
  const options: Record<string, string> = {
    clear: 'Проблема не подтвердилась',
    minor: 'Не мешает работе',
    inspect: 'Дополнительная проверка',
  }
  if (x.kind !== 'studio') {
    options.repair = 'Передать в ремонт'
    options.wait = 'Ждём недостающую часть'
    if (['missing', 'mismatch'].includes(x.kind)) options.lost = 'Потеряно'
  }
  const decide = async () => {
    const r = await send(
      '/work/' + x.booking,
      {
        version: x.version,
        action: x.resolved ? 'reopen' : 'resolve',
        case: x.id,
        revision: x.revision,
        verdict: x.resolved ? 'reopen' : choice,
        reason,
      },
      { message: 'Решение записано' },
    )
    if (r) retry()
  }
  return (
    <div className="stack" data-step={x.resolved ? 'resolved' : 'open'}>
      <PageTitle title={'Проблема №' + x.id} back share={'problems/' + x.id} />
      <section className="panel stack tight">
        <div className="tags">
          <Tag>{x.title}</Tag>
          <Tag>{x.result}</Tag>
        </div>
        <h2>{x.item}</h2>
        {x.otherNumber && <p>Второй номер · №{x.otherNumber}</p>}
        <p>{x.description}</p>
        {x.location && <p>Место · {x.location}</p>}
        {x.effect && !x.resolved && (
          <Notice>
            {x.effect === 'room'
              ? 'Помещение временно закрыто'
              : x.effect === 'feature'
                ? 'Временно недоступно · ' + x.feature
                : 'Студия доступна'}
          </Notice>
        )}
        <small>Заявитель · {x.owner}</small>
        <small>Куратор · {x.curator || 'Нет назначения'}</small>
        <small>
          Записал · {x.reporter} · {date(x.at)}
        </small>
        <div className="wk-strip">
          {x.photos.map((p) => (
            <Photo key={p.id} booking={p.booking} id={p.id} />
          ))}
        </div>
        <div className="toolbar">
          <Button kind="secondary" onClick={() => go('work/' + x.booking)}>
            Передача · {kinds[x.bookingKind]} №{x.displayNo}
          </Button>
          <Button kind="plain" onClick={() => go('chat/' + x.booking)}>
            Переписка
          </Button>
          {x.model && x.unit && (
            <Button kind="plain" onClick={() => go('inventory/' + x.model + '/' + x.unit)}>
              Паспорт
            </Button>
          )}
          {x.related && (
            <Button kind="plain" onClick={() => go('problems/' + x.related)}>
              Связанный случай №{x.related}
            </Button>
          )}
        </div>
      </section>
      {x.affected.length > 0 && (
        <section className="panel stack tight">
          <h2>{x.model ? 'Следующие брони модели' : 'Затронутые брони'}</h2>
          <p>
            {x.model ? 'Проверь, хватит ли исправных экземпляров на эти даты.' : 'Свяжись с участниками.'}{' '}
            Брони сохраняются до отдельного решения.
          </p>
          {x.affected.map((a) => (
            <Button kind="secondary" key={a.id} onClick={() => go('booking/' + a.id)}>
              {kinds[a.kind]} №{a.displayNo} · {a.title} · {date(a.start)}
            </Button>
          ))}
        </section>
      )}
      {x.visits.length > 0 && (
        <details className="panel wk-more">
          <summary>История выдач · {x.visits.length}</summary>
          {x.visits.map((v, i) => (
            <Button key={i} kind="plain" onClick={() => go('booking/' + v.id)}>
              {kinds[v.kind]} №{v.displayNo} · {date(v.issued)} →{' '}
              {v.received ? date(v.received) : 'на руках'}
            </Button>
          ))}
        </details>
      )}
      {x.decisions.length > 0 && (
        <section className="panel stack tight">
          <h2>Решения</h2>
          {x.decisions.map((d, i) => (
            <div className="wk-log" key={i}>
              <strong>{d.verdict}</strong>
              <p>{d.reason}</p>
              <small>
                {d.actor} · {date(d.at)}
              </small>
            </div>
          ))}
        </section>
      )}
      {b.rights.senior && (
        <section className="panel stack">
          <h2>{x.resolved ? 'Новые обстоятельства' : 'Решение старшего'}</h2>
          {!x.resolved && (
            <label className="field">
              Результат
              <select value={choice} onChange={(e) => choose(e.target.value)}>
                <option value="">Выбери решение</option>
                {Object.entries(options).map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Note label="Пояснение" value={reason} onChange={setReason} placeholder="Укажи основание" />
          <Button
            disabled={busy || (!x.resolved && !choice) || !reason.trim()}
            onClick={() => void decide()}
          >
            <ShieldCheck size={18} />
            {x.resolved ? 'Открыть случай заново' : 'Записать решение'}
          </Button>
        </section>
      )}
    </div>
  )
}
function Settings({ initial, retry }: { initial: Config; retry: () => void }) {
  const { send, busy } = useApp()
  const [edit, setEdit] = useState<{ base: Config; value: Config }>()
  const [confirming, confirm] = useState(false)
  const changed =
    !!edit &&
    (edit.base.maximum !== edit.value.maximum ||
      edit.base.retentionMonths !== edit.value.retentionMonths ||
      edit.base.places.length !== edit.value.places.length ||
      edit.value.places.some(
        ({ place, instruction }, i) =>
          place.trim() !== edit.base.places[i].place ||
          instruction.trim() !== edit.base.places[i].instruction,
      ))
  // Keep the draft tied to the version the staff member actually saw.
  const current = changed || edit?.base.version === initial.version ? edit : undefined
  const base = current?.base ?? initial
  const value = current?.value ?? initial
  const { maximum: limit, places, retentionMonths } = value
  const stale = base.version !== initial.version
  const validTerm = Number.isInteger(retentionMonths) && retentionMonths >= 1 && retentionMonths <= 120
  const shortening = retentionMonths < base.retentionMonths
  const disabled = busy || stale || !changed || !validTerm || places.some((p) => !p.place.trim())
  const save = async (confirmed = false) => {
    if (disabled) return
    if (shortening && !confirmed) {
      confirm(true)
      return
    }
    const body = shortening ? { ...value, confirmShortening: true } : value
    confirm(false)
    if (await send('/work/settings', body, { message: 'Условия сохранены', method: 'PUT' })) retry()
  }
  const update = (patch: Partial<Config>) => {
    confirm(false)
    setEdit({ base, value: { ...value, ...patch } })
  }
  const setPlaces = (next: Config['places']) => update({ places: next })
  const changePlace = (i: number, patch: Partial<Config['places'][number]>) =>
    setPlaces(places.map((p, j) => (i === j ? { ...p, ...patch } : p)))
  return (
    <div className="stack" data-step="work-settings" data-unsaved={changed || undefined} inert={busy}>
      <PageTitle title="Условия сдачи" back />
      {stale && (
        <Notice>
          <strong>Условия уже изменились</strong>
          <p>Твои правки остались в форме. Сравни их с действующими условиями перед повторным вводом.</p>
          <p>Снимков за одну сдачу сейчас · {initial.maximum}</p>
          <p>Срок хранения фото сейчас · {initial.retentionMonths} мес.</p>
          {initial.places.map((p) => (
            <div className="subcard stack tight" key={p.place}>
              <b>{p.place}</b>
              {p.instruction && <p>{p.instruction}</p>}
            </div>
          ))}
          <Button
            kind="secondary"
            onClick={() => {
              confirm(false)
              setEdit(undefined)
            }}
          >
            Отбросить мои правки
          </Button>
        </Notice>
      )}
      <div className="panel stack">
        <label className="field">
          Снимков за одну сдачу
          <select value={limit} onChange={(e) => update({ maximum: +e.target.value })}>
            {Array.from({ length: 10 }, (_, i) => (
              <option key={i}>{i + 1}</option>
            ))}
          </select>
        </label>
        <small>
          Если при передаче техники нужно больше фото, сотрудник сможет добавить все обязательные кадры.
          Например, при личном приёме двух повреждённых вещей нужны общий снимок и два крупных плана.
        </small>
      </div>
      <section className="panel stack tight">
        <label className="field">
          Хранить фото сдачи, мес.
          <input
            type="number"
            inputMode="numeric"
            min={1}
            max={120}
            step={1}
            value={retentionMonths || ''}
            aria-invalid={!validTerm}
            aria-describedby="work-term-hint"
            onChange={(e) => update({ retentionMonths: Number(e.target.value) })}
          />
        </label>
        <small id="work-term-hint">От 1 до 120 месяцев. По умолчанию — 12.</small>
        <p>Для техники и студий 626 и 628 срок идёт с момента сдачи. У каждой части возврата свой срок.</p>
        <small>
          Пока сотрудник не проверил сдачу или открыта проблема, снимки остаются доступны. После истечения
          срока в приложении останется запись о сдаче. Копии в закрытом канале Telegram сохраняются
          независимо от этого срока.
        </small>
      </section>
      <h2>Места и инструкции</h2>
      {places.map((p, i) => (
        <div className="panel stack tight" key={i}>
          <label className="field">
            Место {i + 1}
            <input
              maxLength={120}
              value={p.place}
              onChange={(e) => changePlace(i, { place: e.target.value })}
            />
          </label>
          <Note
            label="Инструкция"
            value={p.instruction}
            onChange={(s) => changePlace(i, { instruction: s })}
          />
          <Button
            kind="danger"
            disabled={places.length === 1}
            onClick={() => setPlaces(places.filter((_, idx) => idx !== i))}
          >
            Убрать место
          </Button>
        </div>
      ))}
      <Button
        kind="secondary"
        disabled={places.length >= 25}
        onClick={() => setPlaces([...places, { place: '', instruction: '' }])}
      >
        Ещё место
      </Button>
      <Button disabled={disabled} onClick={() => void save()}>
        Сохранить
      </Button>
      {confirming && shortening && !stale && (
        <Modal title="Сократить срок хранения?" close={() => confirm(false)}>
          <div className="stack">
            <p>
              Срок изменится с {base.retentionMonths} до {retentionMonths} мес. для новых и прошлых сдач.
              Старые фото с истёкшим сроком сразу станут недоступны. После очистки их нельзя восстановить
              увеличением срока.
            </p>
            <small>
              Снимки непроверенных сдач и открытых проблем сохранятся. В Telegram ничего не изменится.
            </small>
            <Button kind="secondary" onClick={() => confirm(false)}>
              Отмена
            </Button>
            <Button kind="danger" disabled={disabled} onClick={() => void save(true)}>
              Сократить до {retentionMonths} мес.
            </Button>
          </div>
        </Modal>
      )}
    </div>
  )
}

export default function Work() {
  const { route, b } = useApp()
  const [notice, confirm] = useState('')
  const target =
    route === 'work-settings'
      ? '/work/settings'
      : route.startsWith('problems')
        ? '/work/' + route
        : '/' + route
  const { data, error, retry, invalidate } = useLoad<Card | CaseDetail | { items: Case[] } | Config>(
    target,
    b.revision,
  )
  return (
    <div className={data || notice ? 'wk' : undefined}>
      {notice && (
        <div className="wk-confirm">
          <Notice tone="success">{notice}</Notice>
        </div>
      )}
      {!data ? (
        <Loading error={error} retry={retry} />
      ) : route === 'problems' ? (
        <Problems items={(data as { items: Case[] }).items} />
      ) : route.startsWith('problems/') ? (
        <Problem
          key={route + ':' + (data as CaseDetail).revision}
          item={data as CaseDetail}
          retry={invalidate}
        />
      ) : route === 'work-settings' ? (
        <Settings initial={data as Config} retry={invalidate} />
      ) : (
        <Session
          confirm={confirm}
          key={route + ':' + (data as Card).version}
          card={data as Card}
          retry={retry}
          invalidate={invalidate}
        />
      )}
    </div>
  )
}
