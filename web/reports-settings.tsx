import { useState } from 'react'
import { BellRing, CheckCircle2, RefreshCw } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, Submit, Tag, useApp, useLoad } from './ui'
import { Check, Schedule, Screen, Select, Time } from './reports-common'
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

export function Reminders() {
  const { b, go } = useApp()
  const q = useLoad<Config<Channel>>('/reports/reminders', b.revision)
  return (
    <Screen
      title="Общие уведомления"
      actions={
        <button type="button" className="textlink" onClick={() => go('digest')}>
          Мои напоминания
        </button>
      }
    >
      <Notice>Учебная доставка. Все публикации остаются в локальной базе.</Notice>
      {q.data ? <ConfigForm config={q.data} /> : <Loading error={q.error} retry={q.retry} />}
    </Screen>
  )
}
export function ExchangeStatus({ data }: { data: Exchanges }) {
  const { send, busy, go } = useApp()
  const [result, setResult] = useState('')
  const sync = async () => {
    const r = (await send('/reports/scoresync', {})) as
      { sent: number; waiting: number; failed: number } | undefined
    if (r) setResult('Передано · ' + r.sent + '. Осталось · ' + r.waiting + '. Ошибок · ' + r.failed + '.')
  }
  return (
    <section className="panel stack">
      <h2>Обмен с таблицами</h2>
      <small>Подключена локальная имитация таблиц.</small>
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
export function Deliveries() {
  const { b, send, go, busy } = useApp()
  const q = useLoad<Health>('/reports/deliveries', b.revision)
  const [selected, select] = useState<Problem>()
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
          <Notice>Состояние локального стенда. Проверка не запускает сводки и начисления.</Notice>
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
            {!x.problems.length && <small>Нет нерешённых сбоев доставки.</small>}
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
          {selected && (
            <Modal title="Проверка доставки" close={() => select(undefined)}>
              <div className="stack">
                <p>
                  {selected.mode} · {selected.day} · часть {selected.part}
                </p>
                <Notice>
                  Ответ от учебного транспорта потерян. Автоматический повтор остановлен. Укажи результат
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
