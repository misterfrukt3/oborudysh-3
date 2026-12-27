import { useState } from 'react'
import { ArrowRight, MessageCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import { Button, Loading, Mascot, Notice, PageTitle, date, useApp, useLoad } from './ui'
import { Letter, type Message } from './reports-message'
import type { Receipt } from './types'
import './reports.css'

const commands = {
  start: '/start · Приветствие и ссылки',
  chatid: '/chatid · Номер чата',
  forward: 'Пересылка публикации',
  test: '/test · Пример уведомления',
  digest: '/digest · Общая сводка',
  checks: '/checks · Диагностика',
  backup: '/backup · Резервная копия',
  membersync: '/membersync · Сверка',
  scorestatus: '/scorestatus · Обмен',
  scoresync: '/scoresync · Повтор обмена',
}
type Command = keyof typeof commands
type Menu = { commands: Command[] }
type Exchange = {
  kind: 'points' | 'final'
  last: string | null
  waiting: number
  sent: number
  error: number
  lastError: string | null
  connection: 'local' | 'attention'
}
type Snapshot = { at: string; size: number; version: number }
type Result = Receipt & {
  snapshot?: Snapshot
  exchange?: Exchange[]
  sent?: number
  waiting?: number
  failed?: number
}
const stamp = (t: string | null) => (t ? date(t, true) : 'пока нет данных')

function Select({
  label,
  options,
  value,
  change,
}: {
  label: string
  options: Record<string, string>
  value: string
  change: (key: string) => void
}) {
  const { busy } = useApp()
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => change(e.target.value)} disabled={busy}>
        {Object.entries(options).map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    </label>
  )
}

function Rooms({ forward }: { forward: boolean }) {
  const { b } = useApp()
  const [room, choose] = useState(forward ? 'channel' : 'private')
  const options = { group: 'Учебная группа', channel: 'Учебный канал' }
  const q = useLoad<{ chatId?: string }>('/sim/' + (forward ? 'forward' : 'chatid') + '/' + room, b.me.id)
  return (
    <>
      <Select
        label={forward ? 'Откуда переслали в личный чат' : 'Где вызвали команду'}
        value={room}
        change={choose}
        options={forward ? { ...options, hidden: 'Источник скрыт' } : { private: 'Личный чат', ...options }}
      />
      {q.data ? (
        <div className="subcard stack tight" role="status">
          {q.data.chatId ? (
            <>
              <small>{forward ? 'Номер источника' : 'Номер чата'}</small>
              <h2>{q.data.chatId}</h2>
            </>
          ) : (
            <p>В пересылке нет сведений об источнике. Определить номер нельзя.</p>
          )}
        </div>
      ) : (
        <Loading error={q.error} retry={q.retry} />
      )}
      <small>Номера вымышлены. Настройки каналов не меняются, обращение не создаётся.</small>
    </>
  )
}

function Launch() {
  const { b, go } = useApp()
  const [kind, pick] = useState('entry')
  const [raw, setNumber] = useState('')
  const [target, check] = useState('')
  const options: Record<string, string> = { entry: 'Обычный запуск', talk: 'Обращение' }
  if (b.rights.member)
    Object.assign(options, {
      booking: 'Бронь',
      chat: 'Чат по брони',
      amend: 'Изменение заявки',
      work: 'Выдача или сдача',
      model: 'Модель техники',
      studio: 'Студия',
    })
  if (b.rights.admin) Object.assign(options, { people: 'Участник', problems: 'Проблемный возврат' })
  if (b.rights.senior) options.review = 'Проверка анкеты'
  const q = useLoad<{ route: string; message: string }>(
    kind === 'entry' ? '/sim/start' : target ? '/sim/start/' + target : null,
    b.revision,
  )
  return (
    <>
      <Select
        label="Куда ведёт ссылка"
        value={kind}
        change={(v) => {
          pick(v)
          setNumber(v === 'studio' ? '626' : '')
          check('')
        }}
        options={options}
      />
      {kind === 'entry' ? (
        <div className="row">
          <Mascot />
        </div>
      ) : (
        <>
          {kind === 'studio' ? (
            <Select
              label="Студия"
              options={{ 626: '626', 628: '628' }}
              value={raw}
              change={(v) => {
                check('')
                setNumber(v)
              }}
            />
          ) : (
            <label className="field">
              {['booking', 'chat', 'amend', 'work'].includes(kind) ? 'Число из ссылки' : 'Номер'}
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                maxLength={16}
                value={raw}
                onChange={(e) => {
                  check('')
                  setNumber(e.target.value.replace(/\D/g, ''))
                }}
              />
            </label>
          )}
          <Button
            kind="secondary"
            disabled={!/^[1-9][0-9]{0,15}$/.test(raw)}
            onClick={() => (target ? q.retry() : check(kind + '_' + raw))}
          >
            Проверить ссылку
          </Button>
        </>
      )}
      {q.data ? (
        <>
          <p>{q.data.message}</p>
          <Button arrow onClick={() => go(q.data!.route)}>
            Открыть Оборудыш
          </Button>
        </>
      ) : kind === 'entry' || target ? (
        <Loading error={q.error} retry={q.retry} />
      ) : null}
      <Button kind="secondary" onClick={() => go('ask')}>
        <MessageCircle size={18} />
        Задать вопрос
      </Button>
    </>
  )
}

function Outcome({ status, published = false }: { status?: string; published?: boolean }) {
  const { go } = useApp()
  if (!status) return null
  if (status !== 'sent')
    return (
      <Notice>
        {status === 'waiting'
          ? 'Ожидает повторной доставки.'
          : status === 'check'
            ? 'Потребуется проверка доставки.'
            : 'Отправка пропущена.'}
      </Notice>
    )
  return (
    <Notice tone="success">
      {published ? 'Опубликовано в учебном канале.' : 'Доставлено только тебе.'}
      <button type="button" className="textlink" onClick={() => go(published ? 'deliveries' : 'inbox')}>
        {published ? 'Диагностика доставки' : 'Открыть уведомления'}
        <ArrowRight size={16} />
      </button>
    </Notice>
  )
}

function Example() {
  const { b, busy, send } = useApp()
  const [sample, choose] = useState('new')
  const [status, setStatus] = useState<string>()
  const q = useLoad<{ examples: Record<string, string> }>('/sim/test', b.me.id)
  if (!q.data) return <Loading error={q.error} retry={q.retry} />
  return (
    <>
      <Select
        label="Уведомление"
        value={sample}
        change={(v) => {
          choose(v)
          setStatus(undefined)
        }}
        options={q.data.examples}
      />
      <p>Пример попадёт только в твои уведомления. Заявки, расписание и баллы останутся без изменений.</p>
      <Button
        disabled={busy}
        onClick={async () => {
          setStatus(undefined)
          setStatus((await send('/sim/test', { sample }))?.status)
        }}
      >
        Отправить себе пример
      </Button>
      <Outcome status={status} />
    </>
  )
}

function Digest() {
  const { b, busy, send, toast } = useApp()
  const [view, choose] = useState('today')
  const [day, pick] = useState('')
  const [status, finish] = useState<string>()
  const [confirm, approve] = useState('')
  const [posted, publish] = useState(false)
  const period = view === 'date' ? day : view
  const q = useLoad<Message>(period ? '/sim/digest/' + period : null, b.revision)
  function clear() {
    finish(undefined)
    approve('')
  }
  async function submit(channel: boolean) {
    const token = confirm
    clear()
    publish(channel)
    const result = await send(
      channel ? '/sim/publish' : '/sim/digest',
      channel ? { period, token, confirm: true } : { period },
      {
        onError: (e) => {
          toast(e.message)
          q.retry()
        },
      },
    )
    finish(result?.status)
  }
  return (
    <>
      <Select
        label="Период или очередь"
        options={{
          today: 'Сегодня',
          tomorrow: 'Завтра',
          date: 'Выбрать дату',
          open: 'Незавершённые задачи',
          late: 'Просроченные возвраты',
          unclaimed: 'Без ответственного',
        }}
        value={view}
        change={(v) => {
          clear()
          choose(v)
        }}
      />
      {view === 'date' && (
        <label className="field">
          Дата по Москве
          <input
            type="date"
            min="2000-01-01"
            max="2099-12-31"
            disabled={busy}
            value={day}
            onChange={(e) => {
              clear()
              pick(e.target.value)
            }}
          />
        </label>
      )}
      {q.data ? (
        <>
          <small>Предпросмотр виден только тебе</small>
          <Letter body={q.data} staff />
          {confirm ? (
            <div className="subcard stack tight">
              <p>Опубликовать общую сводку в учебном канале?</p>
              <Button disabled={busy || confirm !== q.data.token} onClick={() => void submit(true)}>
                Подтвердить публикацию
              </Button>
              {confirm !== q.data.token && <Notice>Сводка изменилась. Проверь её заново.</Notice>}
              <Button disabled={busy} kind="secondary" onClick={clear}>
                Отмена
              </Button>
            </div>
          ) : (
            <>
              <Button disabled={busy} onClick={() => void submit(false)}>
                Отправить себе
              </Button>
              {b.rights.senior && (
                <Button
                  disabled={busy || !q.data.token}
                  kind="secondary"
                  onClick={() => {
                    finish(undefined)
                    approve(q.data!.token!)
                  }}
                >
                  Опубликовать в канал
                </Button>
              )}
            </>
          )}
          <Outcome status={status} published={posted} />
        </>
      ) : period ? (
        <Loading error={q.error} retry={q.retry} />
      ) : (
        <p>Выбери дату.</p>
      )}
    </>
  )
}

type Health = {
  app: boolean
  db: boolean
  table: string | null
  tableAvailable: boolean
  tableError: string | null
  last: string | null
  waiting: number
  targets: { name: string; last: string | null; waiting: number; retrying: boolean }[]
}
function Checks() {
  const { b, go } = useApp()
  const q = useLoad<Health>('/sim/checks', b.revision)
  const d = q.data
  if (!d) return <Loading error={q.error} retry={q.retry} />
  return (
    <>
      <Notice tone={d.app && d.db ? 'success' : 'error'}>
        Mini App и база {d.app && d.db ? 'доступны' : 'требуют проверки'}.
      </Notice>
      <div className="subcard stack tight">
        <b>Таблица организаций</b>
        <span>{d.tableAvailable ? 'Доступна' : d.tableError}</span>
        <small>Последняя сверка · {stamp(d.table)}</small>
      </div>
      {d.targets.map((t) => (
        <div key={t.name} className="subcard stack tight">
          <b>{t.name}</b>
          <span>
            {t.retrying ? 'Повтор после сбоя' : 'Учебный канал доступен'} · в очереди {t.waiting}
          </span>
          <small>Последняя доставка · {stamp(t.last)}</small>
        </div>
      ))}
      <p>Проверка напоминаний · {stamp(d.last)}</p>
      <p>Неотправленные уведомления · {d.waiting}</p>
      <Button kind="secondary" onClick={q.retry}>
        <RefreshCw size={17} />
        Обновить
      </Button>
      <Button arrow onClick={() => go('deliveries')}>
        Диагностика доставки
      </Button>
    </>
  )
}

function ExchangeState({ rows }: { rows: Exchange[] }) {
  return (
    <>
      {rows.map((x) => (
        <div key={x.kind} className="subcard stack tight">
          <b>{x.kind === 'points' ? 'Начисления' : 'Итоги заявок'}</b>
          <small>
            {x.connection === 'attention' ? 'Проверь обмен с таблицей' : 'Учебная таблица подключена'}
          </small>
          <p>
            Ожидают · {x.waiting}
            <br />
            Передано · {x.sent}
            <br />
            Ошибки · {x.error}
          </p>
          <small>Последний успех · {stamp(x.last)}</small>
          {x.lastError && <Notice tone="error">{x.lastError}</Notice>}
        </div>
      ))}
    </>
  )
}
function Jobs({ task }: { task: 'backup' | 'scorestatus' | 'scoresync' | 'membersync' }) {
  const { b, busy, go, send } = useApp()
  const [result, done] = useState<Result>()
  const [error, warn] = useState('')
  const copy = task === 'backup'
  const sync = task === 'membersync'
  const status = task === 'scorestatus'
  const q = useLoad<{ manual?: Snapshot; available?: boolean; exchange?: Exchange[] }>(
    sync ? null : copy ? '/sim/backup' : '/sim/scorestatus',
    b.revision,
  )
  const run = async () => {
    done(undefined)
    warn('')
    const receipt = (await send('/sim/' + task, {}, { onError: (e) => warn(e.message) })) as
      Result | undefined
    if (receipt) {
      done(receipt)
      q.retry()
    }
  }
  if (!sync && !q.data) return <Loading error={q.error} retry={q.retry} />
  const snap = result?.snapshot || q.data?.manual
  const rows = result?.exchange || q.data?.exchange
  return (
    <>
      {copy ? (
        <>
          <p>
            Каждый запуск сохраняет отдельную копию учебной базы и проверяет её. Сам файл остаётся на
            компьютере.
          </p>
          {!q.data?.available ? (
            <Notice>Копирование доступно в именованном локальном стенде.</Notice>
          ) : snap ? (
            <div className="subcard stack tight">
              <b>Последняя проверенная копия</b>
              <span>{stamp(snap.at)}</span>
              <small>
                {Math.ceil(snap.size / 1024)} КБ · версия базы {snap.version}
              </small>
            </div>
          ) : (
            <p>Ручных копий пока нет.</p>
          )}
        </>
      ) : sync ? (
        <p>
          Сверяем учебные профили с локальной таблицей организаций. По надёжным совпадениям данные обновятся
          сразу.
        </p>
      ) : (
        <>
          <p>
            Обмен с учебной таблицей.{' '}
            {status ? 'Просмотр не запускает обмен.' : 'Повторяем только ожидающие и ошибочные записи.'}
          </p>
          {rows && <ExchangeState rows={rows} />}
        </>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {result && (
        <div role="status" className="stack tight">
          <b>Задание №{result.number}</b>
          {result.error ? (
            <Notice tone="error">{result.error}</Notice>
          ) : copy ? (
            <Notice tone="success">Копия сохранена и проверена.</Notice>
          ) : sync ? (
            <p>
              Изменения · {result.changed}
              <br />
              Расхождения · {result.issues}
            </p>
          ) : (
            <p>
              Передано · {result.sent}
              <br />
              Осталось · {result.waiting}
              <br />
              Ошибки · {result.failed}
            </p>
          )}
        </div>
      )}
      {status ? (
        <Button kind="secondary" onClick={q.retry}>
          <RefreshCw size={17} />
          Обновить
        </Button>
      ) : (
        (!copy || q.data?.available) && (
          <Button disabled={busy} onClick={() => void run()}>
            {busy ? 'Выполняем…' : copy ? 'Создать копию' : sync ? 'Запустить сверку' : 'Повторить обмен'}
          </Button>
        )
      )}
      {!copy && (
        <Button kind="secondary" arrow onClick={() => go(sync ? 'sync' : 'scores')}>
          {sync ? 'Полный отчёт' : 'Журнал баллов'}
        </Button>
      )}
    </>
  )
}

function Panel({ menu }: { menu: Menu }) {
  const { busy, back } = useApp()
  const [command, pick] = useState<Command>('start')
  const options = Object.fromEntries(menu.commands.map((key) => [key, commands[key]]))
  return (
    <>
      <Select label="Действие" options={options} value={command} change={(k) => pick(k as Command)} />
      <div className="panel stack" key={command}>
        {command === 'start' ? (
          <Launch />
        ) : command === 'chatid' || command === 'forward' ? (
          <Rooms forward={command === 'forward'} />
        ) : command === 'test' ? (
          <Example />
        ) : command === 'digest' ? (
          <Digest />
        ) : command === 'checks' ? (
          <Checks />
        ) : (
          <Jobs task={command} />
        )}
      </div>
      <Button kind="secondary" disabled={busy} onClick={back}>
        Закрыть
      </Button>
    </>
  )
}
function Commands() {
  const { b } = useApp()
  const q = useLoad<Menu>('/sim', b.revision)
  return (
    <div className="narrow stack rp">
      <PageTitle title="Команды бота" back />
      <div className="row">
        <ShieldCheck size={19} />
        <small>Учебный режим. Все действия остаются на этом стенде.</small>
      </div>
      {q.data ? <Panel menu={q.data} /> : <Loading error={q.error} retry={q.retry} />}
    </div>
  )
}
export default function SimCommands() {
  const { b } = useApp()
  return <Commands key={[b.me.id, b.stage, b.rights.member, b.rights.admin, b.rights.senior].join('.')} />
}
