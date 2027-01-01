import { Fragment, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  ArrowRight,
  ArrowUp,
  UserRound,
  Zap,
  ChevronDown,
  ChevronUp,
  CornerUpLeft,
  LockKeyhole,
  MessageSquare,
  Shield,
  X,
} from 'lucide-react'
import { appVisible, command, watchActivity } from './api'
import { playMotion } from './motion227'
import { OfflinePhotos, usePhotos, type DraftPhoto } from './talk-photos'
import { Back, Button, date, Loading, Modal, Notice, ObjectLink, Submit, Tag, useApp, useLoad } from './ui'
import { caption, day, time } from './bookingTypes'
import { bookLabel, delivery, Photo, simulatedChat, TextBox, topicLabel, usePen } from './talk-shared'
import type { Booking, Conversation, Message, Person } from './talk-shared'

function Contact({ who, label }: { who?: Person | null; label: string }) {
  return (
    <p className="tk-detail">
      <small>{label}</small>
      <span>
        {who ? who.name : 'Команда Оборудыша'}
        {who?.username && <small> · @{who.username}</small>}
      </span>
    </p>
  )
}
function AboutBooking({ booking: v }: { booking: Booking }) {
  const { go } = useApp()
  return (
    <div className="stack tight">
      <b>
        {bookLabel(v.kind)} №{v.displayNo} · {v.title}
      </b>
      <p>
        {date(v.starts)} — {date(v.ends)}
      </p>
      <Contact label={v.kind === 'equipment' ? 'Выдача' : 'Открытие'} who={v.opener} />
      <Contact label="Приём" who={v.receiver} />
      <div className="toolbar">
        <Button kind="secondary" onClick={() => go('booking/' + v.number)}>
          Открыть бронь
        </Button>
        {v.linked && (
          <Button kind="plain" onClick={() => go('chat/' + v.linked)}>
            Связанный чат · {v.linkedLabel}
            <ArrowRight size={17} />
          </Button>
        )}
      </div>
    </div>
  )
}
function ThreadHeader({ d }: { d: Conversation }) {
  const { go } = useApp()
  const [expanded, toggle] = useState(() => matchMedia('(min-width:1160px)').matches)
  const person = d.mine
    ? d.handler?.name || 'Команда Оборудыша'
    : d.anonymous
      ? 'Анонимно'
      : d.author?.name || 'Заявитель'
  return (
    <div className="tk-context stack tight">
      <Back />
      <details key={d.route} open={expanded} onToggle={(e) => toggle(e.currentTarget.open)}>
        <summary className="row tk-summary">
          <span className="tk-avatar" aria-hidden="true">
            {d.anonymous ? (
              <Shield size={20} />
            ) : d.mine && !d.handler ? (
              <MessageSquare size={19} />
            ) : (
              <UserRound size={20} />
            )}
          </span>
          <span>
            <b>{person}</b>
            <small>
              {!d.closed && (!d.handler ? 'Общая очередь · ' : !d.mine ? d.handler.name + ' · ' : '')}
              {d.title}
              {!d.booking && ' · №' + d.number}
            </small>
            {(d.event || d.about?.title) && <span className="tk-block">{d.event || d.about?.title}</span>}
            {d.about && (
              <small>
                {date(d.about.starts)} — {date(d.about.ends)}
              </small>
            )}
          </span>
          <ChevronDown size={18} />
        </summary>
        <div className="stack tight subcard">
          {!d.booking && (
            <small>
              {date(d.created)} · {d.source === 'bot' ? 'Telegram' : 'Mini App'}
            </small>
          )}
          {!d.closed && (
            <Contact who={d.handler} label={d.mine ? 'Получит сообщение' : 'Ведёт переписку'} />
          )}
          {!d.mine && (
            <p>
              {d.anonymous ? 'Анонимное обращение' : d.author?.name}
              {d.author?.username && ' · @' + d.author.username}
            </p>
          )}
          <ObjectLink route={d.route} />
          {d.subject && <p>Жалоба на администратора · {d.subject.name}</p>}
          {d.about && <AboutBooking booking={d.about} />}
          {d.related && <AboutBooking booking={d.related} />}
          {d.mine && d.booking && (
            <Button kind="secondary" onClick={() => go('ask/' + d.booking)}>
              Задать вопрос о брони
            </Button>
          )}
        </div>
      </details>
      <div className="tags">
        {!!d.number && !(d.mine && d.booking) && (
          <Tag tone={d.waitingAt ? 'attention' : 'accent'}>{topicLabel[d.status]}</Tag>
        )}
        {d.anonymous && (
          <Tag>
            <Shield size={15} /> Анонимно
          </Tag>
        )}
        {d.confidential && <Tag>Только старшим</Tag>}
        {d.waitingAt && <small>Ожидание с {date(d.waitingAt)}</small>}
      </div>
      {d.closed && <small>Закрыто · {date(d.closed)}</small>}
    </div>
  )
}
function Manage({ d, act }: { d: Conversation; act: (v: object) => Promise<boolean> }) {
  const { busy } = useApp()
  const [target, to] = useState(String(d.handler?.id || 0))
  const [topic, choose] = useState(d.topic)
  const [confirm, review] = useState(false)
  if (d.mine || d.closed || !d.number) return null
  const disabled = busy || Number(target) === (d.handler?.id ?? 0)
  return (
    <details className="tk-manage">
      <summary>
        Действия сотрудника <ChevronDown size={16} />
      </summary>
      <div className="stack tight">
        {d.waitingAt && (
          <div className="toolbar">
            <Button disabled={busy} kind="secondary" onClick={() => void act({ action: 'work' })}>
              Взять в работу
            </Button>
            <Button disabled={busy} kind="plain" onClick={() => void act({ action: 'skip' })}>
              Ответ не требуется
            </Button>
          </div>
        )}
        <label className="field">
          {d.anonymous ? 'Кого пригласить' : 'Ответственный за переписку'}
          <select value={target} disabled={busy} onChange={(e) => to(e.target.value)}>
            <option value="0">{d.booking ? 'По назначению в брони' : 'Общая очередь'}</option>
            {d.team
              ?.filter((x) => x.id !== d.author?.id)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
          </select>
        </label>
        {d.anonymous && (
          <small>Обращение останется в общей очереди, пока сотрудник не примет его или не ответит.</small>
        )}
        {d.booking && <small>Передача диалога не меняет назначений на выдачу, открытие и приём.</small>}
        <Button
          disabled={disabled}
          kind="secondary"
          onClick={() => void act({ action: 'transfer', to: Number(target) || null })}
        >
          {d.anonymous && Number(target) ? 'Пригласить в диалог' : 'Передать диалог'}
        </Button>
        {!d.booking && (
          <>
            <label className="field">
              Категория
              <select value={topic} disabled={busy} onChange={(e) => choose(e.target.value)}>
                {d.topics?.map((x) => (
                  <option value={x.key} key={x.key}>
                    {x.title}
                  </option>
                ))}
              </select>
            </label>
            {d.confidential && <small>После изменения жалоба останется доступна только старшим.</small>}
            <Button
              disabled={busy || topic === d.topic}
              kind="secondary"
              onClick={() => void act({ action: 'category', topic })}
            >
              Изменить категорию
            </Button>
            <Button kind="plain" disabled={busy} onClick={() => review(true)}>
              Закрыть обращение
            </Button>
            {confirm && (
              <Modal
                title={'Закрыть обращение №' + d.number + '?'}
                close={() => {
                  if (!busy) review(false)
                }}
              >
                <p>
                  Вопрос уйдёт из очереди. Автор сможет оценить ответ или продолжить обсуждение под тем же
                  номером.
                </p>
                <Button disabled={busy} onClick={() => void act({ action: 'close' })}>
                  Закрыть обращение
                </Button>
                <Button kind="plain" disabled={busy} onClick={() => review(false)}>
                  Отмена
                </Button>
              </Modal>
            )}
          </>
        )}
      </div>
    </details>
  )
}
function Rating({ d, act }: { d: Conversation; act: (o: object) => Promise<boolean> }) {
  const { busy } = useApp()
  const [solved, set] = useState<boolean>()
  const [comment, write] = useState('')
  if (d.rating)
    return (
      <Notice>
        Спасибо за ответ.{' '}
        {d.rating.solved ? 'Вопрос решён.' : 'Если помощь ещё нужна, продолжи обсуждение.'}
      </Notice>
    )
  return (
    <div className="subcard stack tight tk-rating">
      <b>Удалось решить вопрос?</b>
      <div className="chips">
        {[true, false].map((v) => (
          <button
            type="button"
            disabled={busy}
            key={String(v)}
            aria-pressed={solved === v}
            onClick={() => set(v)}
          >
            {v ? 'Да' : 'Нет'}
          </button>
        ))}
      </div>
      {solved === false && (
        <TextBox
          title="Что осталось решить? · необязательно"
          value={comment}
          set={write}
          limit={400}
          rows={2}
          disabled={busy}
        />
      )}
      {solved !== undefined && (
        <Button
          kind="secondary"
          disabled={busy}
          onClick={() => void act({ action: 'rate', solved, comment: solved ? '' : comment })}
        >
          Отправить оценку
        </Button>
      )}
      <small>Оценка необязательна и не открывает обращение заново.</small>
    </div>
  )
}

function locateMessage(root: HTMLElement | null, id: number) {
  return root?.querySelector<HTMLElement>('.tk-msg[data-mid="' + id + '"]')
}

function showSource(root: HTMLElement | null, id: number) {
  const node = locateMessage(root, id)
  if (!node) return false
  // Move straight to the quoted message. Scrolling past other unread messages
  // could mark them as read before the user has seen them.
  node.focus({ preventScroll: true })
  node.scrollIntoView({ block: 'center', behavior: 'instant' })
  const color = getComputedStyle(node).color
  playMotion(
    node,
    'quoted',
    [
      { boxShadow: 'inset 0 0 0 2px ' + color, offset: 0 },
      { boxShadow: 'inset 0 0 0 2px ' + color, offset: 0.35 },
      { boxShadow: 'inset 0 0 0 2px transparent' },
    ],
    1000,
    { easing: 'ease-out' },
  )
  return true
}

function Bubble({
  item: m,
  onReply,
  onQuote,
}: {
  item: Message
  onReply?: (m: Message) => void
  onQuote: (id: number) => void
}) {
  const { b } = useApp()
  return (
    <article
      className={'tk-msg ' + (m.self ? 'tk-self ' : '') + (m.private ? 'tk-note ' : '')}
      data-unread={m.unread ? m.id : undefined}
      data-mid={m.id}
      tabIndex={-1}
    >
      <header className="tk-metaline">
        <strong>{m.name}</strong>
        <small>{m.role}</small>
        {m.private && (
          <span className="tk-lock">
            <LockKeyhole size={13} />
            Внутренний комментарий
          </span>
        )}
      </header>
      {m.reply && (
        <blockquote className="tk-reference">
          <button
            type="button"
            className="tk-source"
            onClick={() => onQuote(m.reply!.id)}
            title="Перейти к сообщению"
          >
            <b>{m.reply.name}</b> {m.reply.text}
          </button>
        </blockquote>
      )}
      {m.text && <p className="tk-copy">{m.text}</p>}
      {!!m.photos.length && (
        <div className="tk-pics">
          {m.photos.map((x) => (
            <Photo key={x.id} item={x} />
          ))}
        </div>
      )}
      <footer className="row wrap compact">
        <small>
          <time dateTime={m.at} title={date(m.at, true)}>
            {time(m.at)}
          </time>
          {m.source === 'bot' ? ' · Telegram' : ''}
        </small>
        {m.delivery && (
          <small>
            {b.connected && m.delivery === 'sent' ? 'Уведомление доставлено' : delivery[m.delivery]}
          </small>
        )}
        {onReply && (
          <button
            type="button"
            className="textlink"
            title="Ответить"
            aria-label="Ответить"
            onClick={() => onReply(m)}
          >
            <CornerUpLeft size={17} />
          </button>
        )}
      </footer>
    </article>
  )
}

// A read is personal, and only follows a rendered message that actually entered the viewport.
function History({
  d,
  base,
  nav,
  reply,
}: {
  d: Conversation
  base: string
  nav: (page: string) => void
  reply: (m: Message) => void
}) {
  const { b, refresh } = useApp()
  const box = useRef<HTMLDivElement>(null)
  const foreground = useSyncExternalStore(watchActivity, appVisible)
  const [retry, again] = useState(false)
  const visible = d.messages
  const first = visible[0],
    last = visible.at(-1)
  const unread = visible.find((m) => m.unread)
  const latest = useRef<number | null | undefined>(undefined)
  useLayoutEffect(() => {
    const node = box.current
    const previous = latest.current
    latest.current = last?.id ?? null
    if (!node || !last) return
    if (!d.later && previous !== last.id) {
      const marker = node.querySelector<HTMLElement>('.tk-unread')
      if (marker && !last.self) node.scrollTop = marker.offsetTop - 8
      else node.scrollTop = node.scrollHeight
      if (previous === null || visible.some((m) => m.id === previous)) {
        playMotion(
          locateMessage(node, last.id),
          'message',
          [
            { opacity: 0.35, transform: 'translateY(7px) scale(.975)' },
            { opacity: 1, transform: 'none' },
          ],
          210,
        )
      }
    }
  }, [last?.id, d.later])
  const signature = visible
    .filter((x) => x.unread)
    .map((x) => x.id)
    .join('-')
  useEffect(() => {
    if (!box.current || !signature || retry || !foreground) return
    const ids = new Set<number>()
    let timer = 0,
      active = true
    const observer = new IntersectionObserver((events) => {
      if (!active || !appVisible()) return
      for (const e of events)
        if (e.isIntersecting) {
          ids.add(Number((e.target as HTMLElement).dataset.unread))
          observer.unobserve(e.target)
        }
      if (ids.size) {
        window.clearTimeout(timer)
        timer = window.setTimeout(async () => {
          if (!active || !appVisible()) return
          const seen = Array.from(ids)
          ids.clear()
          try {
            await command(base, { action: 'read', ids: seen })
            if (active) await refresh()
          } catch {
            if (active) again(true)
          }
        }, 240)
      }
    })
    for (const node of box.current.querySelectorAll('[data-unread]')) observer.observe(node)
    return () => {
      active = false
      observer.disconnect()
      window.clearTimeout(timer)
    }
  }, [base, signature, refresh, retry, foreground])
  return (
    <div className="tk-log stack tight" ref={box} aria-label="Сообщения">
      {!!d.unread && (
        <Button
          kind="secondary"
          onClick={() => {
            if (!unread || (d.unread > visible.filter((x) => x.unread).length && d.earlier)) nav('unread')
            else box.current?.querySelector('[data-unread]')?.scrollIntoView({ block: 'center' })
          }}
        >
          К первому непрочитанному · {d.unread}
        </Button>
      )}
      {retry && (
        <Button kind="plain" onClick={() => again(false)}>
          Повторить отметку о прочтении
        </Button>
      )}
      {first && d.earlier && (
        <Button kind="plain" onClick={() => nav('before/' + first.id)}>
          <ChevronUp size={16} />
          Ранее
        </Button>
      )}
      {!first && (
        <div className="tk-blank">
          <MessageSquare size={28} />
          <b>Начни переписку</b>
          <p>Здесь можно уточнить детали брони до согласования и назначения ответственного.</p>
        </div>
      )}
      {visible.map((x, i) => (
        <Fragment key={x.id}>
          {(!i || day(visible[i - 1].at) !== day(x.at)) && (
            <time className="tk-day" dateTime={day(x.at)}>
              {day(x.at) === day(b.now)
                ? 'Сегодня'
                : caption(x.at, {
                    day: 'numeric',
                    month: 'long',
                    ...(day(x.at).slice(0, 4) !== day(b.now).slice(0, 4) ? { year: 'numeric' } : {}),
                  })}
            </time>
          )}
          {unread?.id === x.id && <div className="tk-unread">Непрочитанные</div>}
          <Bubble
            key={x.id}
            item={x}
            onReply={d.closed ? undefined : reply}
            onQuote={(id) => {
              if (!showSource(box.current, id)) nav('at/' + id)
            }}
          />
        </Fragment>
      ))}
      {last && d.later && (
        <div className="toolbar">
          <Button kind="plain" onClick={() => nav('after/' + last.id)}>
            Далее <ChevronDown size={16} />
          </Button>
          <Button kind="secondary" onClick={() => nav('')}>
            К последним
          </Button>
        </div>
      )}
    </div>
  )
}
const blank = { text: '', photos: [] as DraftPhoto[] }
function LiveDialog({
  d,
  base,
  nav,
  paging,
}: {
  d: Conversation
  base: string
  nav: (page: string) => void
  paging: boolean
}) {
  const { b, go, send, busy, toast } = useApp()
  const [publicText, change, clear] = usePen('answer.' + d.route, blank)
  const [privateText, annotate, drop] = usePen('note.' + d.route, blank)
  const [privateMode, mode] = useState(false)
  const [quote, setQuote] = useState<Message>()
  const [error, fail] = useState('')
  const [reopen, setOpen] = useState(false)
  const [simulate, channel] = useState(d.mine && !d.booking && d.source === 'bot')
  const bot = simulatedChat(b.connected) && simulate
  const editor = useRef<HTMLFormElement>(null)
  const internal = privateMode && !d.mine
  const { text, photos } = internal ? privateText : publicText
  const update = (patch: Partial<typeof blank>) => {
    const replace = internal ? annotate : change
    replace({ text, photos, ...patch })
    fail('')
  }
  const uploads = usePhotos(photos, (next) => update({ photos: next }), {
    ...(d.booking ? { booking: d.booking } : { thread: d.number }),
    private: internal,
  })
  const act = async (data: object) => {
    if (busy) return false
    fail('')
    const r = await send(
      base,
      { ...data, version: d.version },
      { onError: (e) => fail(Object.values(e.fields)[0] || e.message) },
    )
    if (r) {
      toast('Изменения сохранены')
      return true
    }
    return false
  }
  const submit = async () => {
    if (uploads.blocked) return
    if (!text.trim() && !(d.photosEnabled && photos.length)) {
      fail('Напиши сообщение.')
      return
    }
    fail('')
    const body = {
      text,
      photos: d.photosEnabled ? photos : [],
      version: d.version,
      ...(quote ? { reply: quote.id } : {}),
    }
    const r = await send(
      bot ? '/talk/bot' : base,
      bot
        ? { ...body, action: 'reply', number: d.number, confirm: true }
        : { ...body, action: internal ? 'note' : d.closed ? 'continue' : 'send' },
      { onError: (e) => fail(Object.values(e.fields)[0] || e.message) },
    )
    if (r) {
      if (internal) drop()
      else clear()
      setQuote(undefined)
      setOpen(false)
      nav('')
      toast(internal ? 'Комментарий виден только сотрудникам' : 'Сообщение отправлено')
      requestAnimationFrame(() => editor.current?.scrollIntoView({ block: 'end' }))
    }
  }
  const reply = (m: Message) => {
    if (uploads.blocked) return
    setQuote(m)
    mode(m.private)
    requestAnimationFrame(() => editor.current?.querySelector('textarea')?.focus())
  }
  const limit = d.booking ? 1000 : 1600
  const authorCanContinue = d.mine && d.closed && !d.booking
  if (!d.mine && !b.rights.admin) return <Notice>Эта переписка больше недоступна.</Notice>
  return (
    <div className="tk-detail-wrap">
      <div className="tk-side stack tight">
        <ThreadHeader d={d} />
        {!!d.booking && !d.closed && (d.photosEnabled ? uploads.panel : <OfflinePhotos />)}
        <Manage d={d} key={d.version} act={act} />
        {error && <Notice tone="error">{error}</Notice>}
      </div>
      <div className="tk-thread stack">
        {paging ? <Loading /> : <History d={d} base={base} nav={nav} reply={reply} />}
        {d.closed && d.booking && (
          <>
            <div className="tk-complete">
              <b>Переписка завершена</b>
              <small>Бронь завершена. Переписка сохранена для чтения.</small>
            </div>
            {d.mine && <Button onClick={() => go('ask/' + d.booking)}>Задать вопрос об этой брони</Button>}
          </>
        )}
        {authorCanContinue && (
          <>
            <Rating d={d} act={act} />
            {!reopen && <Button onClick={() => setOpen(true)}>Продолжить обсуждение</Button>}
          </>
        )}
        {(!d.closed || (authorCanContinue && reopen)) && (
          <form
            className={
              'tk-compose stack tight ' + (internal ? 'tk-note' : '') + (reopen ? ' tk-reply-more' : '')
            }
            ref={editor}
            onKeyDown={(e) => {
              if (
                e.key !== 'Enter' ||
                d.closed ||
                !(e.target instanceof HTMLTextAreaElement) ||
                e.nativeEvent.isComposing ||
                e.nativeEvent.keyCode === 229 ||
                e.shiftKey ||
                e.ctrlKey ||
                e.altKey ||
                e.metaKey ||
                !matchMedia('(pointer: fine)').matches
              )
                return
              e.preventDefault()
              if (!busy && !e.repeat) e.currentTarget.requestSubmit()
            }}
            onSubmit={(e) => {
              e.preventDefault()
              void submit()
            }}
          >
            <fieldset disabled={uploads.blocked} className="tk-fields stack tight">
              {!d.mine && (
                <div className="chips">
                  <button
                    type="button"
                    aria-pressed={!internal}
                    onClick={() => {
                      mode(false)
                      setQuote(undefined)
                      fail('')
                    }}
                  >
                    Ответить пользователю
                  </button>
                  <button
                    type="button"
                    aria-pressed={internal}
                    disabled={!d.number}
                    onClick={() => {
                      mode(true)
                      setQuote(undefined)
                      fail('')
                    }}
                  >
                    <LockKeyhole size={15} />
                    Внутренний комментарий
                  </button>
                </div>
              )}
              {internal && (
                <small>Только для сотрудников с доступом к диалогу. Автор этого сообщения не увидит.</small>
              )}
              {d.mine && d.anonymous && (
                <small>Команда не видит твоего аккаунта. Не указывай имя или контакты в тексте.</small>
              )}
              {quote && (
                <div className="row tk-quote" key={quote.id}>
                  <blockquote className="text-four">
                    <b>{quote.name}</b> {quote.text || 'Фото'}
                  </blockquote>
                  <button
                    type="button"
                    className="round"
                    aria-label="Убрать цитату"
                    onClick={() => setQuote(undefined)}
                  >
                    <X size={15} />
                  </button>
                </div>
              )}
              <div className="tk-inputbar">
                {!d.mine && !internal && !!d.templates?.length && (
                  <label className="tk-template" title="Быстрые ответы">
                    <Zap size={19} aria-hidden="true" />
                    <select
                      aria-label="Быстрые ответы"
                      value=""
                      onChange={(e) => {
                        const value = [text, e.target.value].filter(Boolean).join('\n')
                        if (value.length > limit) {
                          fail('Для этого шаблона не хватает места. Сократи сообщение.')
                          return
                        }
                        update({ text: value })
                        editor.current?.querySelector('textarea')?.focus()
                      }}
                    >
                      <option value="">Вставить шаблон</option>
                      {d.templates.map((v, i) => (
                        <option key={i} value={v}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <TextBox
                  title={internal ? 'Комментарий коллегам' : d.mine ? 'Сообщение' : 'Ответ пользователю'}
                  value={text}
                  set={(v) => update({ text: v })}
                  limit={limit}
                  placeholder={internal ? 'Комментарий коллегам' : 'Сообщение'}
                  rows={1}
                />
                {!internal && !d.closed && (
                  <button
                    className="round tk-new"
                    aria-label={d.mine ? 'Отправить' : 'Отправить ответ'}
                    title={d.mine ? 'Отправить' : 'Отправить ответ'}
                    type="submit"
                    disabled={busy}
                    aria-busy={busy}
                  >
                    <ArrowUp size={21} />
                  </button>
                )}
              </div>
              {!d.closed && <small className="tk-hint">Enter отправит · Shift+Enter для переноса</small>}
              {!d.anonymous && !d.booking && (d.photosEnabled ? uploads.panel : <OfflinePhotos />)}
              {d.booking && d.photosEnabled && photos.length > 0 && (
                <small>Выбрано фотографий · {photos.length}. Изменить можно вверху чата.</small>
              )}
              {simulatedChat(b.connected) && d.mine && !d.booking && (
                <label className="check">
                  <input type="checkbox" checked={bot} onChange={(e) => channel(e.target.checked)} />
                  Ответить через тестовый бот
                </label>
              )}
            </fieldset>
            {error && <span className="error">{error}</span>}
            {(internal || d.closed) && (
              <Submit disabled={uploads.blocked}>
                {internal ? 'Сохранить комментарий' : 'Отправить и открыть снова'}
              </Submit>
            )}
          </form>
        )}
      </div>
    </div>
  )
}

export default function Thread({
  path,
  identify,
}: {
  path: string
  identify: (x: Pick<Conversation, 'route' | 'mine' | 'booking'>) => void
}) {
  const { b } = useApp()
  const base = '/talk/' + path
  const scope = JSON.stringify([base, b.me.id, b.stage, b.phoneRole, b.rights, b.training?.generation])
  const [{ page, editor }, show] = useState<{
    page: string
    editor?: { scope: string; data: Conversation }
  }>({ page: '' })
  const load = useLoad<Conversation>(base + (page ? '/' + page : ''), b.revision)
  const root = useRef<HTMLDivElement>(null)
  const jump = useRef<number | null>(null)
  const current = load.data
  const nav = (next: string) => {
    if (!current || next === page) return
    jump.current = next.startsWith('at/') ? Number(next.slice(3)) : null
    // Keep the composer (including a private reply and an upload in progress)
    // mounted only within this conversation and access scope. Drop old rows.
    show({ page: next, editor: { scope, data: { ...current, messages: [] } } })
    if (next) root.current?.scrollIntoView({ block: 'start' })
  }
  const display = current || (!load.error && editor?.scope === scope ? editor.data : undefined)
  useLayoutEffect(() => {
    if (editor && (current || load.error || editor.scope !== scope)) show({ page })
    if (load.error || (editor && editor.scope !== scope)) jump.current = null
    if (jump.current !== null && current && showSource(root.current, jump.current)) jump.current = null
  }, [current, editor, load.error, page, scope])
  useEffect(() => {
    if (current) identify({ route: current.route, mine: current.mine, booking: current.booking })
  }, [current?.route, current?.mine, current?.booking, identify])
  if (!display) return <Loading error={load.error} retry={load.retry} />
  return (
    <div ref={root} className="tk-dialog" inert={!current} aria-busy={!current}>
      <LiveDialog key={scope} d={display} base={base} nav={nav} paging={!current} />
    </div>
  )
}
