import { useState } from 'react'
import { BellRing, CheckCircle2, RefreshCw } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, Submit, Tag, useApp, useLoad } from './ui'
import { Check, Schedule, Screen, Select, Time } from './reports-common'
import { WorkChannels } from './workChannels'
import type { Config, Scheduled } from './reports-common'

const intervals = {
  pickup: 'Получение техники',
  returnDay: 'Возврат · первое',
  returnHour: 'Возврат · второе',
  studio: 'Начало студии',
  finish: 'Завершение студии',
  delay: 'После срока возврата',
}
type Channel = Scheduled &
  Record<keyof typeof intervals, number> & {
    compact: boolean
    monthly: boolean
    monthlyTime: string
    monthlyTarget: string
    overdue: boolean
    end: boolean
    instruction626: string
    instruction628: string
    template: string
  }
type Exchange = {
  kind: 'points' | 'final'
  last?: string
  sent: number
  waiting: number
  error: number
  errors: { id: string; message: string; bookingLabel?: string }[]
}
export type Exchanges = Exchange[]
type Problem = {
  state: string
  id: number
  mode: string
  part: number
  day: string
  attempts: number
  error: string
  until: string
}
type ReceiptCheck = {
  id: number
  state: 'failed' | 'check'
  label: string
  target: string
  error: string
  at: string
  attempts: number
  needsNumber: boolean
  retry: boolean
  discard: boolean
}
type Health = {
  app: boolean
  db: boolean
  table?: string
  last?: string
  error?: string
  sent: number
  waiting: number
  targets: { name: string; last?: string; waiting: number }[]
  problems: Problem[]
  transport: ReceiptCheck[]
  exchange: Exchanges
}

function ConfigForm({ config }: { config: Config<Channel> }) {
  const { send, go, busy } = useApp()
  const [draft, setDraft] = useState<Channel>()
  const [error, setError] = useState('')
  const [version, setVersion] = useState(config.version)
  const [example, show] = useState('')
  const x = draft || config.data
  const change = (delta: Partial<Channel>) => {
    if (!draft) setVersion(config.version)
    setDraft({ ...x, ...delta })
    setError('')
    show('')
  }
  const stale = draft && version !== config.version
  const sendTest = async () => {
    const r = await send(
      '/reports/template',
      { data: x },
      { onError: (e) => setError(Object.values(e.fields)[0] || e.message) },
    )
    if (r) show(r.status === 'sent' ? 'Пример доставлен в твои уведомления.' : 'Пример пока не доставлен.')
  }
  const placeholders: Record<string, string> = {
    имя: 'Анна',
    номер: 'Техника №42',
    время: '14:00 мск',
    куратор: 'Мария',
  }
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault()
        const result = await send(
          '/reports/reminders',
          { version, data: x },
          {
            method: 'PUT',
            message: 'Общие параметры сохранены',
            onError: (e) => setError(Object.values(e.fields)[0] || e.message),
          },
        )
        if (result) setDraft(undefined)
      }}
    >
      <section className="panel stack">
        <h2>Сводки рабочего канала</h2>
        <p>Общий план для всей команды. Личные расписания администраторов задаются отдельно.</p>
        <Schedule config={x} edit={change} channel />
        <Check
          value={x.compact}
          change={(compact) => change({ compact })}
          label="Вечером показывать план в числах"
        />
        <Check
          value={x.monthly}
          change={(monthly) => change({ monthly })}
          label="Отчёт за прошлый месяц в первый день следующего"
        />
        {x.monthly && (
          <div className="rp-grid">
            <Time
              value={x.monthlyTime}
              change={(monthlyTime) => change({ monthlyTime })}
              label="Время отчёта, мск"
            />
            <Select
              label="Кому отправить"
              options={{ senior: 'Лично старшим', channel: 'В рабочий канал' }}
              value={x.monthlyTarget}
              change={(monthlyTarget) => change({ monthlyTarget })}
            />
          </div>
        )}
      </section>
      <section className="panel stack">
        <h2>Напоминания заявителям</h2>
        <p>
          Укажи число минут до визита. Ноль отключает напоминание. Для сообщения после срока ноль означает
          отправку сразу.
        </p>
        <div className="rp-grid">
          {(Object.keys(intervals) as (keyof typeof intervals)[]).map((k) => (
            <label key={k} className="field">
              {intervals[k]}
              <input
                type="number"
                inputMode="numeric"
                min={0}
                max={10080}
                required
                value={Number.isFinite(x[k]) ? x[k] : ''}
                onChange={(e) => change({ [k]: e.target.valueAsNumber })}
              />
            </label>
          ))}
        </div>
        <Check
          label="Один раз уточнить время при просрочке"
          value={x.overdue}
          change={(overdue) => change({ overdue })}
        />
        <Check
          label="Напомнить о фотографиях в конце брони студии"
          value={x.end}
          change={(end) => change({ end })}
        />
        {(['instruction626', 'instruction628'] as const).map((k) => (
          <label className="field" key={k}>
            Сдача студии {k.slice(-3)}
            <textarea
              maxLength={500}
              required
              rows={3}
              value={x[k]}
              onChange={(e) => change({ [k]: e.target.value })}
            />
          </label>
        ))}
      </section>
      <section className="panel stack">
        <h2>Шаблон напоминания</h2>
        <label className="field">
          Начало сообщения
          <textarea
            required
            maxLength={350}
            rows={3}
            value={x.template}
            onChange={(e) => change({ template: e.target.value })}
          />
        </label>
        <small>
          Доступны подстановки{' '}
          {Object.keys(placeholders)
            .map((k) => '{' + k + '}')
            .join(' · ')}
        </small>
        <div className="subcard stack compact">
          <strong>Предпросмотр</strong>
          <p>{x.template.replace(/{([^{}]+)}/g, (token, key: string) => placeholders[key] ?? token)}</p>
        </div>
        <Button disabled={busy} kind="secondary" onClick={sendTest}>
          Отправить тест себе
        </Button>
        {example && (
          <Notice tone="success">
            {example}{' '}
            <button type="button" className="textlink" onClick={() => go('inbox')}>
              Открыть
            </button>
          </Notice>
        )}
      </section>
      {error && <Notice tone="error">{error}</Notice>}
      {stale && <Notice>Параметры изменены другим старшим. Загрузи актуальные значения.</Notice>}
      <Submit disabled={!draft || !!stale}>Сохранить общие параметры</Submit>
      {draft && (
        <Button kind="secondary" onClick={() => setDraft(undefined)}>
          {stale ? 'Загрузить актуальные' : 'Отменить правки'}
        </Button>
      )}
    </form>
  )
}

type AlertData = { enabled: boolean; channelHours: number; seniorHours: number; recipients: number[] }
type Alerts = {
  data: AlertData
  version: number
  decisionHours: number
  team: { id: number; name: string }[]
}

function CuratorAlerts({ config }: { config: Alerts }) {
  const { send } = useApp()
  const [draft, setDraft] = useState<AlertData>()
  const [version, setVersion] = useState(config.version)
  const [error, setError] = useState('')
  const stale = !!draft && version !== config.version
  const x = draft || config.data
  const recipients = x.recipients.filter((id) => config.team.some((p) => p.id === id))
  const changed = recipients.length !== x.recipients.length
  const update = (patch: Partial<AlertData>) => {
    setError('')
    if (!draft) setVersion(config.version)
    setDraft({ ...x, recipients, ...patch })
  }
  return (
    <form
      className="panel stack"
      onSubmit={async (e) => {
        e.preventDefault()
        if (stale || (!draft && !changed)) return
        const result = await send(
          '/reports/alerts',
          { version: draft ? version : config.version, data: { ...x, recipients } },
          {
            method: 'PUT',
            message: 'Параметры поиска куратора сохранены',
            onError: (err) => setError(err.message),
          },
        )
        if (result) {
          setDraft(undefined)
          setError('')
        }
      }}
    >
      <h2>Срочные выдачи</h2>
      <p>
        Если до выдачи меньше {config.decisionHours} ч и решения ещё нет, в карточке появится
        предупреждение. Когда ждём исправления от автора, предупреждение снимается.
      </p>
      <Check
        value={x.enabled}
        label="Искать куратора согласованной заявки"
        change={(enabled) => update({ enabled })}
      />
      {x.enabled && (
        <>
          <div className="rp-grid">
            <label className="field">
              Метка в рабочем канале за, ч
              <input
                type="number"
                inputMode="numeric"
                min={1}
                max={720}
                step={1}
                required
                value={Number.isFinite(x.channelHours) ? x.channelHours : ''}
                onChange={(e) => update({ channelHours: e.target.valueAsNumber })}
              />
            </label>
            <label className="field">
              Сообщить старшим за, ч
              <input
                type="number"
                inputMode="numeric"
                min={1}
                max={x.channelHours || 720}
                step={1}
                required
                value={Number.isFinite(x.seniorHours) ? x.seniorHours : ''}
                onChange={(e) => update({ seniorHours: e.target.valueAsNumber })}
              />
            </label>
          </div>
          <strong>Кому написать в личный чат</strong>
          {config.team.map((p) => (
            <Check
              key={p.id}
              label={p.name}
              value={recipients.includes(p.id)}
              change={(yes) =>
                update({ recipients: yes ? [...recipients, p.id] : recipients.filter((id) => id !== p.id) })
              }
            />
          ))}
          <small>
            {recipients.length
              ? 'Каждому выбранному старшему придёт одно напоминание, если к этому времени выдачу никто не взял.'
              : 'Без получателей останется только метка в рабочем канале.'}
          </small>
        </>
      )}
      {changed && (
        <Notice>Состав команды изменился. При сохранении останутся только действующие старшие.</Notice>
      )}
      {stale && <Notice>Параметры уже изменили. Загрузи актуальные значения.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      <Submit disabled={stale || (!draft && !changed)}>Сохранить поиск куратора</Submit>
      {draft && (
        <Button
          kind="secondary"
          onClick={() => {
            setDraft(undefined)
            setError('')
          }}
        >
          {stale ? 'Загрузить актуальные' : 'Отменить правки'}
        </Button>
      )}
    </form>
  )
}

export function Reminders() {
  const { b, go } = useApp()
  const q = useLoad<Config<Channel> & { alerts: Alerts }>('/reports/reminders', b.revision)
  return (
    <Screen
      title="Общие уведомления"
      actions={
        <button type="button" className="textlink" onClick={() => go('digest')}>
          Мои напоминания
        </button>
      }
    >
      <Notice>
        {b.connected
          ? b.integrations?.work
            ? 'Публикации будут видны в рабочем канале.'
            : 'Рабочий канал не подключён.'
          : 'Учебная доставка. Все публикации остаются в локальной базе.'}
      </Notice>
      <WorkChannels />
      {q.data ? <ConfigForm config={q.data} /> : <Loading error={q.error} retry={q.retry} />}
      {q.data?.alerts && <CuratorAlerts config={q.data.alerts} />}
    </Screen>
  )
}
export function ExchangeStatus({ data }: { data: Exchanges }) {
  const { b, send, busy, go } = useApp()
  const [result, setResult] = useState('')
  const sync = async () => {
    const r = (await send('/reports/scoresync', {})) as
      { sent: number; waiting: number; failed: number; job?: number } | undefined
    if (r)
      setResult(
        r.job
          ? 'Выгрузка №' + r.job + ' в очереди. Итог придёт в Telegram.'
          : 'Передано · ' + r.sent + '. Осталось · ' + r.waiting + '. Ошибок · ' + r.failed + '.',
      )
  }
  return (
    <section className="panel stack">
      <h2>Обмен с таблицами</h2>
      <small>
        {b.connected
          ? b.integrations?.reports
            ? 'Настроена выгрузка в Google Таблицы.'
            : 'Внешняя выгрузка отключена.'
          : 'Подключена локальная имитация таблиц.'}
      </small>
      <div className="rp-grid">
        {data.map((e) => (
          <div key={e.kind} className="subcard stack tight">
            <strong>{e.kind === 'points' ? 'Начисления' : 'Итоги заявок'}</strong>
            <p>{e.last ? 'Последний успех · ' + date(e.last) : 'Успешных отправок пока нет'}</p>
            <div className="row wrap">
              <Tag>Ожидают · {e.waiting}</Tag>
              <Tag>Отправлены · {e.sent}</Tag>
              <Tag>Ошибки · {e.error}</Tag>
            </div>
            {e.errors.length > 0 && (
              <details>
                <summary>Посмотреть ошибки</summary>
                {e.errors.map((r) => (
                  <p key={r.id}>
                    <button
                      className="textlink"
                      type="button"
                      onClick={() => go(e.kind === 'points' ? 'scores' : 'booking/' + r.id)}
                    >
                      {r.bookingLabel || r.id}
                    </button>{' '}
                    · {r.message}
                  </p>
                ))}
              </details>
            )}
          </div>
        ))}
      </div>
      <Button kind="secondary" disabled={busy} onClick={sync}>
        <RefreshCw size={17} />
        Повторить обмен
      </Button>
      {result && <Notice>{result}</Notice>}
    </section>
  )
}
function CheckTelegram({ item, close }: { item: ReceiptCheck; close: () => void }) {
  const { send, busy } = useApp()
  const [message, setMessage] = useState('')
  const [again, confirm] = useState(false)
  const uncertain = item.state === 'check'
  async function apply(action: 'received' | 'retry' | 'discard') {
    const r = await send(
      '/reports/transport/' + item.id,
      {
        action,
        attempts: item.attempts,
        ...(action === 'received' && item.needsNumber ? { message: Number(message) } : {}),
      },
      { message: action === 'retry' ? 'Повтор поставлен в очередь' : 'Результат сохранён' },
    )
    if (r) close()
  }
  return (
    <Modal title="Сверить отправку" close={close}>
      <div className="stack">
        <strong>{item.label}</strong>
        <p>
          {item.target} · {date(item.at)}
        </p>
        <Notice>
          {uncertain
            ? 'Ответ Telegram потерян. Проверь, появилось ли сообщение. Автоматический повтор остановлен.'
            : item.error}
        </Notice>
        {uncertain && item.needsNumber && (
          <label>
            Номер сообщения из ссылки в этом канале
            <input
              value={message}
              type="text"
              inputMode="numeric"
              autoComplete="off"
              maxLength={10}
              placeholder="Последнее число в ссылке"
              onChange={(e) => {
                if (/^\d{0,10}$/.test(e.target.value)) setMessage(e.target.value)
              }}
            />
          </label>
        )}
        {uncertain && (
          <Button
            disabled={
              busy ||
              (item.needsNumber && (!/^[1-9]\d{0,9}$/.test(message) || Number(message) > 2147483647))
            }
            onClick={() => apply('received')}
          >
            Подтвердить доставку
          </Button>
        )}
        {item.retry &&
          (!again ? (
            <Button kind="secondary" disabled={busy} onClick={() => confirm(true)}>
              Повторить отправку
            </Button>
          ) : (
            <div className="subcard stack">
              <p>Если первая попытка прошла, получатель увидит сообщение дважды.</p>
              <Button disabled={busy} onClick={() => apply('retry')}>
                Проверил, можно повторить
              </Button>
            </div>
          ))}
        {item.discard && (
          <Button disabled={busy} kind="secondary" onClick={() => apply('discard')}>
            Закрыть без повтора
          </Button>
        )}
      </div>
    </Modal>
  )
}

export function Deliveries() {
  const { b, send, go, busy } = useApp()
  const q = useLoad<Health>('/reports/deliveries', b.revision)
  const [selected, select] = useState<Problem>()
  const [check, setCheck] = useState<ReceiptCheck>()
  const verify = async (delivered: boolean) => {
    if (!selected) return
    const r = await send(
      '/reports/deliveries/' + selected.id,
      { delivered },
      { message: 'Результат сохранён' },
    )
    if (r) select(undefined)
  }
  const x = q.data
  return (
    <Screen
      title="Диагностика"
      actions={
        <button type="button" className="textlink" onClick={() => q.retry()}>
          Обновить
        </button>
      }
    >
      {x ? (
        <>
          <Notice>Проверка не запускает сводки и начисления.</Notice>
          <section className="panel stack">
            <h2>Сервисы</h2>
            <p className="rp-time">
              <CheckCircle2 size={19} />
              Приложение и база доступны
            </p>
            <p>Таблица организаций · {x.table ? date(x.table) : 'данных пока нет'}</p>
            {x.error && <Notice tone="error">{x.error}</Notice>}
            <p>Проверка напоминаний · {x.last ? date(x.last) : 'ещё не запускалась'}</p>
            {x.targets.map((t) => (
              <p key={t.name}>
                {t.name} · {t.last ? date(t.last) : 'нет сообщений'} · в очереди {t.waiting}
              </p>
            ))}
            <Button kind="secondary" onClick={() => go('reminders')}>
              <BellRing size={17} />
              Общие уведомления
            </Button>
          </section>
          <section className="panel stack">
            <h2>Доставка</h2>
            <p>
              Частей доставлено сегодня · {x.sent}. В очереди · {x.waiting}.
            </p>
            {!x.problems.length && !x.transport?.length && <small>Нет нерешённых сбоев доставки.</small>}
            {x.transport?.map((item) => (
              <div key={'tg-' + item.id} className="subcard stack tight">
                <strong>
                  {item.label} · №{item.id}
                </strong>
                <p>
                  {item.target} · {date(item.at)}
                </p>
                <small>{item.error}</small>
                <Button kind="secondary" onClick={() => setCheck(item)}>
                  Сверить отправку
                </Button>
              </div>
            ))}
            {x.problems.map((p) => (
              <div className="subcard stack tight" key={p.id}>
                <strong>
                  {p.mode} · {p.day} · часть {p.part}
                </strong>
                <p>
                  {p.error} · попыток {p.attempts}
                </p>
                <small>Окно до {date(p.until)}</small>
                {p.state === 'check' && (
                  <Button kind="secondary" onClick={() => select(p)}>
                    Проверить результат
                  </Button>
                )}
              </div>
            ))}
          </section>
          <ExchangeStatus data={x.exchange} />
          {check &&
            x.transport?.some(
              (i) => i.id === check.id && i.attempts === check.attempts && i.state === check.state,
            ) && <CheckTelegram item={check} close={() => setCheck(undefined)} />}
          {selected && (
            <Modal title="Проверка доставки" close={() => select(undefined)}>
              <div className="stack">
                <p>
                  {selected.mode} · {selected.day} · часть {selected.part}
                </p>
                <Notice>
                  Подтверждение доставки потеряно. Автоматический повтор остановлен. Укажи результат
                  проверки.
                </Notice>
                <Button disabled={busy} onClick={() => verify(true)}>
                  Доставка подтверждена
                </Button>
                <Button disabled={busy} kind="secondary" onClick={() => verify(false)}>
                  Не доставлено
                </Button>
              </div>
            </Modal>
          )}
        </>
      ) : (
        <Loading error={q.error} retry={q.retry} />
      )}
    </Screen>
  )
}
