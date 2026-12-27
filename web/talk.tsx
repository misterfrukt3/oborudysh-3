import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Bot,
  ChevronRight,
  Filter,
  Inbox,
  Megaphone,
  MessageCircle,
  Plus,
  Search,
  Settings,
  Shield,
} from 'lucide-react'
import { Button, date, Loading, Modal, PageTitle, Tag, useApp, useLoad } from './ui'
import type { Card, TalkList } from './talk-shared'
import { clipped, local, readLocal, topicLabel, usePen } from './talk-shared'
import Ask, { BotInbox } from './talk-ask'
import Thread from './talk-thread'
import TalkSettings from './talk-settings'
import Broadcast from './talk-broadcast'
import './talk.css'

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
  waiting: 'Ждут ответа',
  assigned: 'Мои',
  unassigned: 'Без ответственного',
  all: 'Все',
  archive: 'Архив',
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
  mine,
}: {
  f: Filters
  apply: (v: Filters) => void
  close: () => void
  data: TalkList
  mine: boolean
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
      {choose('Тип', 'kind', [
        ['appeal', 'Обращения'],
        ['booking', 'Чаты броней'],
      ])}
      {choose(
        'Категория обращения',
        'topic',
        data.topics.map((t) => [t.key, t.title]),
      )}
      {choose('Состояние', 'state', [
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
      {!mine && (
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
          apply(filters)
          close()
        }}
      >
        Сбросить фильтры
      </Button>
    </Modal>
  )
}

function Row({ item: x, choose, selected }: { item: Card; choose: () => void; selected: boolean }) {
  return (
    <button
      type="button"
      className={'tk-row tk-wait-' + (x.priority || 0)}
      onClick={choose}
      aria-current={selected}
    >
      <span className="row wrap compact">
        <strong>
          {x.title}
          {!x.booking && ' №' + x.number}
        </strong>
        {!!x.unread && (
          <span className="tk-dot" aria-label={'Непрочитанных ' + x.unread}>
            {x.unread}
          </span>
        )}
      </span>
      {x.event && <span className="tk-truncate">{x.event}</span>}
      <span className="tk-meta">
        {!x.mine && <span>{x.author?.name || 'Анонимно'}</span>}
        {x.mine && x.anonymous && <span>Анонимно</span>}
        <small>{date(x.last)}</small>
      </span>
      <span className="tk-truncate">
        {x.match ? 'В истории · ' + x.match : (x.lastPrivate ? 'Внутри · ' : '') + x.preview}
      </span>
      <span className="row wrap compact">
        {!(x.mine && x.booking) && <span className="tk-state">{topicLabel[x.status]}</span>}
        {x.waitingAt && <small>Ждёт {x.minutes} мин</small>}
        {x.confidential && <Shield size={15} />}
        <ChevronRight size={16} />
      </span>
      {!x.mine && <small>{x.handler?.name || 'Общая очередь'}</small>}
      {x.mine && !x.booking && <small>Создано · {date(x.created)}</small>}
    </button>
  )
}
function Directory({ selected, mine, inbox }: { selected: string; mine: boolean; inbox: boolean }) {
  const { b, go } = useApp()
  const mode = mine ? 'mine' : inbox ? 'inbox' : 'work'
  const [f, apply] = usePen('filter.' + mode, { ...filters, kind: mode === 'work' ? '' : 'appeal' })
  const [query, seek] = useState(f.q)
  const [more, setMore] = useState(false)
  const list = useRef<HTMLDivElement>(null)
  const id = b.me.id + '.offset.' + mode
  const [position, remember] = useState(() => readLocal(id, 0))
  const hex = Array.from(new TextEncoder().encode(query.trim()), (x) =>
    x.toString(16).padStart(2, '0'),
  ).join('')
  const result = useLoad<TalkList>('/talk' + (hex ? '/find/' + hex : ''), b.revision)
  useEffect(() => {
    const t = setTimeout(() => seek(f.q), 220)
    return () => clearTimeout(t)
  }, [f.q])
  const rows = (result.data?.items || []).filter((row) => visible(row, f, mine, b.me.id))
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
  const hasFilters = Object.entries(f).some(([k, v]) => k !== 'tab' && k !== 'q' && !!v)
  return (
    <section className="panel tk-directory">
      <div className="tk-find">
        <label>
          <Search size={17} />
          <input
            type="search"
            maxLength={100}
            aria-label="Поиск по истории"
            placeholder="Поиск по истории"
            value={f.q}
            onChange={(e) => change({ ...f, q: clipped(e.target.value, 100) })}
          />
        </label>
        <button
          className="round"
          type="button"
          aria-label="Фильтры"
          aria-pressed={hasFilters}
          onClick={() => setMore(true)}
        >
          <Filter size={17} />
        </button>
      </div>
      {!mine && (
        <div className="chips tk-tabs">
          {Object.entries(labels).map(([k, label]) => (
            <button
              type="button"
              key={k}
              aria-pressed={k === f.tab}
              onClick={() => change({ ...f, tab: k, state: '', waiting: false })}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {hasFilters && (
        <div className="tk-meta">
          <small>
            {f.kind === 'appeal' ? 'Обращения' : f.kind === 'booking' ? 'Чаты броней' : 'Фильтры'} ·{' '}
            {rows.length}
          </small>
          <button type="button" className="textlink" onClick={() => change(filters)}>
            Показать все
          </button>
        </div>
      )}
      {more && result.data && (
        <FilterDialog f={f} apply={change} close={() => setMore(false)} data={result.data} mine={mine} />
      )}
      <div ref={list} className="tk-list">
        {!result.data ? (
          <Loading error={result.error} retry={result.retry} />
        ) : rows.length ? (
          rows.map((row) => (
            <Row key={row.route} item={row} selected={selected === row.route} choose={() => open(row)} />
          ))
        ) : (
          <div className="tk-blank">
            <Inbox size={29} />
            <b>{f.q ? 'Ничего не нашли' : mine ? 'Здесь будут твои вопросы' : 'В этой очереди пусто'}</b>
            {mine && (
              <Button kind="plain" onClick={() => go('ask')}>
                Задать вопрос
              </Button>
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
  const selected = /^(?:talk|chat)\/\d+$/.test(route) ? route : ''
  const scope = selected ? readLocal<string>(b.me.id + '.scope', 'work') : route.split('/')[1]
  const mine = !b.rights.admin || scope === 'mine'
  const inbox = !mine && scope === 'inbox'
  const choose = (value: string) => {
    local(b.me.id + '.scope', value)
    go(value === 'work' ? 'talk' : 'talk/' + value)
  }
  const title = mine ? 'Мои обращения' : inbox ? 'Обращения' : 'Переписки'
  const count = useLoad<{ waiting: number; staffUnread: number; personal: number }>(
    '/talk/counters',
    b.revision,
  )
  return (
    <div className={'tk tk-root wide stack ' + (selected ? 'tk-selected' : '')}>
      <div className="tk-top">
        <PageTitle title={title} back>
          {count.data && (
            <Tag>{mine ? count.data.personal + ' непрочитанных' : count.data.waiting + ' ждут ответа'}</Tag>
          )}
        </PageTitle>
        <div className="toolbar tk-top-actions">
          {b.rights.admin && (
            <Button kind="secondary" onClick={() => choose(mine ? 'work' : 'mine')}>
              {mine ? 'Рабочие переписки' : 'Мои обращения'}
            </Button>
          )}
          {!mine && (
            <button
              className="round"
              type="button"
              title="Обращения"
              aria-label="Обращения"
              onClick={() => choose('inbox')}
            >
              <MessageCircle size={18} />
            </button>
          )}
          <button
            type="button"
            className="round"
            title="Личный чат с ботом"
            aria-label="Личный чат с ботом"
            onClick={() => open('bot')}
          >
            <Bot size={19} />
          </button>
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
          <Button onClick={() => go('ask')}>
            <Plus size={16} />
            Задать вопрос
          </Button>
        </div>
      </div>
      <div className="tk-layout">
        <Directory mine={mine} inbox={inbox} selected={selected} key={String(mine) + String(inbox)} />
        <div className="tk-reader panel">
          {selected ? (
            <Thread key={selected} path={selected.startsWith('chat/') ? selected : selected.slice(5)} />
          ) : (
            <div className="tk-blank">
              <MessageCircle size={34} />
              <h2>Выбери диалог</h2>
              <p>Здесь появятся сообщения и детали вопроса.</p>
              {mine && (
                <Button kind="secondary" onClick={() => go('ask')}>
                  Задать вопрос
                </Button>
              )}
            </div>
          )}
        </div>
      </div>
      {modal === 'bot' && (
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
