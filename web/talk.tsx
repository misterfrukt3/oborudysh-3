import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Bot,
  ChevronRight,
  SlidersHorizontal,
  Inbox,
  Megaphone,
  MessageCircle,
  Plus,
  Search,
  Settings,
  Shield,
} from 'lucide-react'
import { Back, Button, date, Loading, Modal, useApp, useLoad } from './ui'
import { caption, day, time } from './bookingTypes'
import type { Card, TalkList } from './talk-shared'
import { local, readLocal, simulatedChat, topicLabel, usePen } from './talk-shared'
import Ask, { BotInbox } from './talk-ask'
import Thread from './talk-thread'
import TalkSettings from './talk-settings'
import Broadcast from './talk-broadcast'
import './talk.css'
import './talk227.css'

const filters = {
  tab: 'all',
  kind: '',
  topic: '',
  handler: '',
  anonymous: '',
  source: '',
  state: '',
  waiting: false,
  q: '',
}
type Filters = typeof filters
const labels: Record<string, string> = {
  all: 'Все',
  waiting: 'Ждут ответа',
  assigned: 'Мои',
  unassigned: 'Без ответственного',
  archive: 'Архив',
}
type Scope = 'mine' | 'personal' | 'work' | 'inbox'
const myScope = (mode: Scope) => mode === 'mine' || mode === 'personal'
function initial(mode: Scope) {
  return {
    ...filters,
    kind: mode === 'mine' || mode === 'inbox' ? 'appeal' : '',
    tab: mode === 'mine' ? 'active' : 'all',
  }
}
function visible(item: Card, f: Filters, mine: boolean, uid: number) {
  if (mine !== item.mine) return false
  if ((f.kind === 'booking' && !item.booking) || (f.kind === 'appeal' && item.booking)) return false
  if (f.topic && item.topic !== f.topic) return false
  if (f.handler && Number(f.handler) !== (item.handler?.id ?? 0)) return false
  if (f.anonymous && item.anonymous !== (f.anonymous === 'yes')) return false
  if (f.source && item.source !== f.source) return false
  if (f.state && !!item.closed !== (f.state === 'closed')) return false
  if (f.waiting && !item.waitingAt) return false
  if (f.tab === 'archive') return !!item.closed
  if (f.tab === 'active') return !item.closed
  if (f.tab === 'waiting') return !!item.waitingAt
  if (f.tab === 'assigned') return !item.closed && item.handler?.id === uid
  if (f.tab === 'unassigned') return !item.closed && !item.handler
  return true
}
function FilterDialog({
  f,
  apply,
  close,
  data,
  mode,
}: {
  f: Filters
  apply: (v: Filters) => void
  close: () => void
  data: TalkList
  mode: Scope
}) {
  const [v, set] = useState(f)
  const choose = (
    title: string,
    key: 'kind' | 'source' | 'topic' | 'state' | 'handler' | 'anonymous',
    options: [string, string][],
  ) => (
    <label className="field">
      {title}
      <select value={v[key]} onChange={(e) => set({ ...v, [key]: e.target.value })}>
        <option value="">Все</option>
        {options.map(([k, label]) => (
          <option key={k} value={k}>
            {label}
          </option>
        ))}
      </select>
    </label>
  )
  return (
    <Modal title="Фильтры" close={close}>
      {mode !== 'mine' &&
        choose('Тип', 'kind', [
          ['appeal', 'Обращения'],
          ['booking', 'Чаты броней'],
        ])}
      {choose(
        'Категория обращения',
        'topic',
        data.topics.map((t) => [t.key, t.title]),
      )}
      {mode !== 'mine' &&
        choose('Состояние', 'state', [
          ['open', 'Открытые'],
          ['closed', 'Закрытые'],
        ])}
      {choose('Как отправлено', 'source', [
        ['app', 'Mini App'],
        ['bot', 'Telegram'],
      ])}
      {choose('Автор', 'anonymous', [
        ['yes', 'Анонимно'],
        ['no', 'С именем'],
      ])}
      {!myScope(mode) && (
        <>
          {choose('Ответственный', 'handler', [
            ['0', 'Общая очередь'],
            ...data.team.map((x): [string, string] => [String(x.id), x.name]),
          ])}
          <label className="check">
            <input
              type="checkbox"
              checked={v.waiting}
              onChange={(e) => set({ ...v, waiting: e.target.checked })}
            />
            Только ждут ответа
          </label>
        </>
      )}
      <Button
        onClick={() => {
          apply(v)
          close()
        }}
      >
        Применить
      </Button>
      <Button
        kind="secondary"
        onClick={() => {
          apply(initial(mode))
          close()
        }}
      >
        Сбросить фильтры
      </Button>
    </Modal>
  )
}

function Row({
  item: x,
  choose,
  selected,
  personal,
}: {
  item: Card
  choose: () => void
  selected: boolean
  personal: boolean
}) {
  const { b } = useApp()
  const unread = !!x.unread && (
    <span className="tk-dot" aria-label={'Непрочитанных ' + x.unread}>
      {x.unread}
    </span>
  )
  const created = caption(x.created, {
    day: 'numeric',
    month: 'long',
    ...(day(x.created).slice(0, 4) !== day(b.now).slice(0, 4) ? { year: 'numeric' } : {}),
  })
  const preview = (
    <span className="tk-truncate">
      {x.match ? 'В истории · ' + x.match : (x.lastPrivate ? 'Внутри · ' : '') + x.preview}
    </span>
  )
  const author = x.anonymous ? 'Анонимно' : x.author?.name || 'Автор обращения'
  const stamp = (
    <time dateTime={x.last} title={date(x.last, true)}>
      {day(x.last) === day(b.now) ? time(x.last) : date(x.last).replace(' мск', '')}
    </time>
  )
  const status = <span className="tk-state">{topicLabel[x.status]}</span>
  return (
    <button
      type="button"
      className={'tk-row tk-wait-' + (x.priority || 0) + (personal ? ' tk-appeal' : '')}
      aria-current={selected}
      onClick={choose}
    >
      {personal ? (
        <>
          <span className="tk-row-head">
            <time dateTime={x.created} title={date(x.created, true)}>
              №{x.number} · {created}
            </time>
            {status}
          </span>
          <span className="tk-row-head">
            <strong>{x.title}</strong>
            {unread}
          </span>
          {preview}
          {(x.anonymous || x.confidential) && (
            <span className="tk-meta">
              <Shield size={14} aria-hidden="true" />
              {x.anonymous ? 'Анонимно' : ''} {x.confidential ? 'Только старшим' : ''}
            </span>
          )}
        </>
      ) : (
        <>
          <span className="tk-row-head">
            <strong>{x.booking ? x.event || x.title : author}</strong>
            {stamp}
          </span>
          <span className="tk-row-sub">
            <span>
              {x.booking ? x.title + (!x.mine ? ' · ' + author : '') : x.title + ' · №' + x.number}
            </span>
            {x.confidential && <Shield size={15} aria-label="Только старшим" />}
            {unread}
            <ChevronRight size={15} aria-hidden="true" />
          </span>
          {preview}
          <span className="tk-row-state">
            {!(x.mine && x.booking) && status}
            {x.waitingAt && <small>Ждёт {x.minutes} мин</small>}
            {!x.mine && <small>{x.handler?.name || 'Общая очередь'}</small>}
            {x.mine && x.closed && <small>Переписка завершена</small>}
          </span>
        </>
      )}
    </button>
  )
}
function Directory({ selected, mode }: { selected: string; mode: Scope }) {
  const { b, go } = useApp()
  const mine = myScope(mode)
  const onlyMine = mode === 'mine'
  const [saved, apply] = usePen('filter.' + mode, initial(mode))
  const f = onlyMine
    ? {
        ...saved,
        kind: 'appeal',
        state: '',
        tab: saved.tab === 'archive' || saved.state === 'closed' ? 'archive' : 'active',
      }
    : saved
  const [query, seek] = useState(f.q)
  const [more, setMore] = useState(false)
  const list = useRef<HTMLDivElement>(null)
  const id = b.me.id + '.offset.' + mode
  const [position, remember] = useState(() => readLocal(id, 0))
  const hex = Array.from(new TextEncoder().encode(query), (x) => x.toString(16).padStart(2, '0')).join('')
  const result = useLoad<TalkList>('/talk' + (hex ? '/find/' + hex : ''), b.revision)
  useEffect(() => {
    const t = setTimeout(() => seek(f.q), 220)
    return () => clearTimeout(t)
  }, [f.q])
  const matching = (result.data?.items || []).filter((row) =>
    visible(row, { ...f, tab: 'all' }, mine, b.me.id),
  )
  const rows = matching.filter((row) => visible(row, f, mine, b.me.id))
  if (f.tab === 'waiting') rows.sort((a, b) => a.waitingAt!.localeCompare(b.waitingAt!))
  const idKey = !!result.data
  useLayoutEffect(() => {
    if (list.current && idKey) list.current.scrollTop = position
  }, [idKey, selected, position])
  const change = (value: Filters) => {
    apply(value)
    remember(0)
    local(id, 0)
    if (list.current) list.current.scrollTop = 0
  }
  const open = (x: Card) => {
    const at = list.current?.scrollTop || 0
    remember(at)
    local(id, at)
    local(b.me.id + '.scope', mode)
    go(x.route, !!selected)
  }
  const hasFilters = Object.entries(f).some(
    ([k, v]) => k !== 'tab' && k !== 'q' && !(onlyMine && k === 'kind') && !!v,
  )
  const groups =
    onlyMine || f.tab === 'waiting'
      ? [rows]
      : [rows.filter((r) => r.booking), rows.filter((r) => !r.booking)]
  const [searching, startSearch] = useState(!!f.q)
  const showSearch = !onlyMine || searching || hasFilters
  return (
    <section className="tk-directory" aria-label={onlyMine ? 'Мои обращения' : 'Список переписок'}>
      {onlyMine && (
        <div className="tk-my-tools">
          <Button onClick={() => go('ask')}>
            <Plus size={18} aria-hidden="true" />
            Задать вопрос
          </Button>
          <button
            type="button"
            className="round"
            aria-label="Поиск и фильтры"
            title="Поиск и фильтры"
            aria-expanded={showSearch}
            onClick={() => {
              if (showSearch) {
                change({ ...initial(mode), tab: f.tab })
                startSearch(false)
              } else startSearch(true)
            }}
          >
            <Search size={18} aria-hidden="true" />
          </button>
        </div>
      )}
      {showSearch && (
        <div className="tk-find">
          <label>
            <Search size={17} />
            <input
              type="search"
              maxLength={100}
              aria-label="Поиск по истории"
              placeholder="Имя, номер или текст"
              value={f.q}
              onChange={(e) => change({ ...f, q: e.target.value })}
            />
          </label>
          <button
            className="round"
            type="button"
            aria-label="Фильтры"
            aria-pressed={hasFilters}
            onClick={() => setMore(true)}
          >
            <SlidersHorizontal size={18} />
          </button>
        </div>
      )}
      {onlyMine ? (
        <div className="tk-sections" role="group" aria-label="Состояние обращений">
          {(['active', 'archive'] as const).map((tab) => {
            const entries = matching.filter((item) => !!item.closed === (tab === 'archive'))
            const unread = entries.reduce((n, x) => n + x.unread, 0)
            return (
              <button
                key={tab}
                type="button"
                aria-pressed={f.tab === tab}
                onClick={() => change({ ...f, tab })}
              >
                {tab === 'active' ? 'Активные' : 'Архив'}
                {result.data ? ' · ' + entries.length : ''}
                {!!unread && (
                  <span className="tk-dot" aria-label={'Непрочитанных ' + unread}>
                    {unread}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      ) : (
        <div className="chips tk-tabs">
          {Object.entries(mine ? { all: 'Все', active: 'Активные', archive: 'Архив' } : labels).map(
            ([k, label]) => (
              <button
                type="button"
                key={k}
                aria-pressed={k === f.tab}
                onClick={() => change({ ...f, tab: k, state: '', waiting: false })}
              >
                {label}
                {k === 'waiting' && result.data && ' · ' + matching.filter((row) => row.waitingAt).length}
              </button>
            ),
          )}
        </div>
      )}
      {hasFilters && (
        <div className="tk-meta">
          <small>
            {f.kind === 'appeal' ? 'Обращения' : f.kind === 'booking' ? 'Чаты броней' : 'Фильтры'} ·{' '}
            {rows.length}
          </small>
          <button
            type="button"
            className="textlink"
            onClick={() => change({ ...filters, ...(onlyMine ? { kind: 'appeal', tab: f.tab } : {}) })}
          >
            Показать все
          </button>
        </div>
      )}
      {more && result.data && (
        <FilterDialog f={f} apply={change} close={() => setMore(false)} data={result.data} mode={mode} />
      )}
      <div ref={list} className="tk-list">
        {!result.data ? (
          <Loading error={result.error} retry={result.retry} />
        ) : rows.length ? (
          groups.map((group, i) =>
            !group.length ? null : (
              <section className="tk-group" key={i}>
                {groups.length === 2 && (
                  <h2>
                    {i ? 'Обращения' : 'Чаты по броням'} · {group.length}
                  </h2>
                )}
                <div className={onlyMine ? 'tk-personal-list' : 'tk-group-list'}>
                  {group.map((row) => (
                    <Row
                      key={row.route}
                      item={row}
                      selected={selected === row.route}
                      personal={onlyMine || (mine && !row.booking)}
                      choose={() => open(row)}
                    />
                  ))}
                </div>
              </section>
            ),
          )
        ) : (
          <div className="tk-blank">
            <Inbox size={29} />
            <b>
              {f.q || hasFilters
                ? 'Ничего не нашли'
                : f.tab === 'archive'
                  ? 'В архиве пока нет переписок'
                  : onlyMine
                    ? 'Здесь будут твои вопросы'
                    : 'В этой очереди пусто'}
            </b>
            {onlyMine && !f.q && !hasFilters && f.tab === 'active' && (
              <p>Когда команда ответит, сообщение появится здесь.</p>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

function Messenger() {
  const { route, b, go } = useApp()
  const [modal, open] = useState('')
  const [thread, identify] = useState<Pick<Card, 'mine' | 'booking' | 'route'>>()
  const selected = /^(?:talk|chat)\/\d+$/.test(route) ? route : ''
  const saved = selected ? readLocal<string>(b.me.id + '.scope', '') : ''
  const active = selected && thread?.route === selected ? thread : undefined
  const audience: Scope = b.rights.admin ? 'work' : 'personal'
  const mode: Scope =
    !b.rights.member || route === 'talk/mine'
      ? 'mine'
      : route === 'talk/inbox' && b.rights.admin
        ? 'inbox'
        : active
          ? active.mine
            ? active.booking || saved === 'personal'
              ? 'personal'
              : 'mine'
            : saved === 'inbox' && !active.booking && b.rights.admin
              ? 'inbox'
              : audience
          : selected && saved === 'mine'
            ? 'mine'
            : selected && saved === 'inbox' && b.rights.admin
              ? 'inbox'
              : audience
  const mine = myScope(mode)
  const onlyMine = mode === 'mine'
  const choose = (value: Scope) => {
    local(b.me.id + '.scope', value)
    go(value === 'inbox' || value === 'mine' ? 'talk/' + value : 'talk')
  }
  const title = onlyMine ? 'Мои обращения' : 'Переписки'
  const { data: count } = useLoad<{ waiting: number; staffUnread: number; personal: number }>(
    '/talk/counters',
    b.revision,
  )
  const unread = mine ? count?.personal : count?.staffUnread
  return (
    <div className={'tk tk-root wide stack ' + (selected ? 'tk-selected' : '')}>
      <div className="tk-top">
        <Back />
        <h1 tabIndex={-1}>
          {title}
          {!!unread && (
            <span className="tk-dot" aria-label={'Непрочитанных ' + unread}>
              {unread}
            </span>
          )}
        </h1>
        <div className="toolbar tk-top-actions">
          {b.rights.member && (onlyMine || (b.rights.admin && (mine || mode === 'inbox'))) && (
            <button
              type="button"
              className="round"
              title={b.rights.admin ? 'Рабочие переписки' : 'Переписки'}
              aria-label={b.rights.admin ? 'Рабочие переписки' : 'Переписки'}
              onClick={() => choose(audience)}
            >
              <MessageCircle size={19} />
            </button>
          )}
          {!onlyMine && (
            <button
              type="button"
              className="round"
              title="Мои обращения"
              aria-label="Мои обращения"
              onClick={() => choose('mine')}
            >
              <Inbox size={19} />
            </button>
          )}
          {mode === 'work' && (
            <button
              type="button"
              className="round"
              title="Обращения"
              aria-label="Обращения"
              onClick={() => choose('inbox')}
            >
              <MessageCircle size={19} />
            </button>
          )}
          {simulatedChat(b.connected) && (
            <button
              type="button"
              className="round"
              title="Личный чат с ботом"
              aria-label="Личный чат с ботом"
              onClick={() => open('bot')}
            >
              <Bot size={19} />
            </button>
          )}
          {b.rights.senior && !mine && (
            <>
              <button
                type="button"
                title="Настройки переписок"
                className="round"
                aria-label="Настройки переписок"
                onClick={() => open('settings')}
              >
                <Settings size={19} />
              </button>
              <button
                type="button"
                title="Рассылки"
                className="round"
                aria-label="Рассылки"
                onClick={() => go('broadcasts')}
              >
                <Megaphone size={18} />
              </button>
            </>
          )}
          {!onlyMine && (
            <button
              className="round tk-new"
              type="button"
              title="Задать вопрос"
              aria-label="Задать вопрос"
              onClick={() => go('ask')}
            >
              <Plus size={19} />
            </button>
          )}
        </div>
      </div>
      <div className="tk-layout">
        <Directory mode={mode} selected={selected} key={mode} />
        <div className="tk-reader">
          {selected ? (
            <Thread
              key={selected}
              path={selected.startsWith('chat/') ? selected : selected.slice(5)}
              identify={identify}
            />
          ) : (
            <div className="tk-blank">
              <MessageCircle size={34} />
              <h2>Выбери диалог</h2>
              <p>Здесь появятся сообщения и детали вопроса.</p>
            </div>
          )}
        </div>
      </div>
      {simulatedChat(b.connected) && modal === 'bot' && (
        <Modal title="Сообщения бота" close={() => open('')}>
          <BotInbox close={() => open('')} />
        </Modal>
      )}
      {modal === 'settings' && b.rights.senior && <TalkSettings close={() => open('')} />}
    </div>
  )
}
export default function Talk() {
  const { route, b } = useApp()
  if (route === 'broadcasts') return b.rights.senior ? <Broadcast /> : null
  if (route === 'ask' || route.startsWith('ask/'))
    return <Ask key={route} linked={Number(route.split('/')[1] || 0)} />
  return <Messenger key={[b.me.id, b.rights.admin, b.rights.senior].join('.')} />
}
