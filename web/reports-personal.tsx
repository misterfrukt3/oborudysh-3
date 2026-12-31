import { useState } from 'react'
import { Bell, CalendarClock, Mail, Plus, RotateCcw, Send, X } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, useApp, useLoad } from './ui'
import { Channel, DeliveryTime, Letter } from './reports-message'
import type { Message } from './reports-message'
import {
  Check,
  Choices,
  day,
  events,
  Restore,
  Schedule,
  Screen,
  sections,
  Select,
  Time,
  toggle,
  useSelection,
} from './reports-common'
import type { Config, Scheduled } from './reports-common'

type Visit = 'issue' | 'return' | 'open' | 'receive'
type Rule = string | number
type Personal = Scheduled & {
  sections: string[]
  group: boolean
  events: string[]
  visits: Record<Visit, Rule[]>
}
type Data = Config<Personal> & {
  examples: Record<string, string>
  next: { kind: Visit; title: string; at: string; times: string[] }[]
}
const tabs = {
  personal: 'Личная сводка',
  visits: 'Визиты и события',
  team: 'Общая сводка',
  channel: 'Рабочий канал',
  test: 'Примеры',
}
const periods = { morning: 'Сегодня', evening: 'Завтра' }
const team = {
  today: 'Сегодня',
  tomorrow: 'Завтра',
  date: 'Выбрать дату',
  open: 'Незавершённые',
  late: 'Просроченные возвраты',
  unclaimed: 'Без ответственного',
}
const minuteText = (n: Rule) =>
  typeof n === 'number'
    ? 'За ' + n + ' мин'
    : (n[0] === '1' ? 'Накануне в ' : 'В этот день в ') + n.slice(2)
function VisitSettings({
  id,
  rules,
  edit,
  next,
}: {
  id: Visit
  rules: Rule[]
  edit: (r: Rule[]) => void
  next?: Data['next'][number]
}) {
  const [mode, pick] = useState('relative')
  const [minutes, change] = useState('30')
  const [time, setTime] = useState('09:00')
  const value = mode === 'relative' ? Number(minutes) : mode + '@' + time
  const ok = typeof value === 'number' ? Number.isInteger(value) && value >= 1 && value <= 10080 : !!time
  return (
    <details className="subcard rp-visit">
      <summary>
        {sections[id]}
        <small>{rules.length ? rules.map(minuteText).join(' · ') : 'Выключено'}</small>
      </summary>
      <div className="stack tight">
        <div className="chips">
          {rules.map((rule) => (
            <button
              type="button"
              key={rule}
              aria-label={'Убрать · ' + minuteText(rule)}
              onClick={() => edit(rules.filter((x) => x !== rule))}
            >
              {minuteText(rule)}
              <X size={15} />
            </button>
          ))}
        </div>
        <Select
          label="Когда напомнить"
          value={mode}
          change={pick}
          options={{ relative: 'За несколько минут', '0': 'В день визита', '1': 'Накануне' }}
        />
        {mode === 'relative' ? (
          <label className="field">
            Минут до визита
            <input
              type="number"
              min={1}
              max={10080}
              inputMode="numeric"
              value={minutes}
              onChange={(e) => change(e.target.value)}
            />
          </label>
        ) : (
          <Time label="Время, мск" value={time} change={setTime} />
        )}
        <Button
          kind="secondary"
          disabled={!ok || rules.includes(value) || rules.length >= 24}
          onClick={() => edit([...rules, value])}
        >
          <Plus size={18} />
          Добавить напоминание
        </Button>
        {next ? (
          <div className="stack compact">
            <strong>Ближайшее назначение</strong>
            <p>
              {next.title} · {date(next.at)}
            </p>
            <small>
              По сохранённому расписанию ·{' '}
              {next.times.map((t) => date(t)).join(', ') || 'до визита напоминаний нет'}
            </small>
          </div>
        ) : (
          <small>Пока нет будущих назначений.</small>
        )}
      </div>
    </details>
  )
}
function Receipt({ status }: { status: string }) {
  const { b, go } = useApp()
  if (!status) return null
  if (b.connected && status === 'waiting')
    return <Notice>Сообщение в очереди на отправку в Telegram.</Notice>
  if (status === 'skipped') return <Notice>В выбранных разделах задач нет. Сводка пропущена.</Notice>
  if (status !== 'sent')
    return (
      <Notice>
        {status === 'check' ? 'Ответ о доставке потерян. Нужна проверка.' : 'Сообщение пока не доставлено.'}
      </Notice>
    )
  return (
    <Notice tone="success">
      {b.connected
        ? 'Сообщение доставлено в Telegram.'
        : 'Сообщение появилось в личном чате учебного бота.'}{' '}
      <button className="textlink" type="button" onClick={() => go('inbox')}>
        Открыть уведомления
      </button>
    </Notice>
  )
}
function Preview({ personal, dirty = false }: { personal: boolean; dirty?: boolean }) {
  const { b, send, busy, toast } = useApp()
  const [selection, choose] = useSelection(
    personal ? 'personal.period' : 'common.period',
    personal ? 'morning' : 'today',
  )
  const [dateValue, setDate] = useSelection('common.date', day(b.now))
  const [status, setStatus] = useState('')
  const [confirm, approve] = useState<Message>()
  const period = selection === 'date' ? dateValue : selection
  const path = '/reports/' + (personal ? 'personal' : 'summary')
  const result = useLoad<Message>(period ? path + '/' + period : null, b.revision)
  const request = async () => {
    setStatus('')
    const r = await send(path, { period })
    if (r) setStatus(r.status || '')
  }
  const publish = async () => {
    if (!confirm) return
    const r = await send(
      '/reports/publish',
      { period, token: confirm.token, confirm: true },
      {
        onError: (e) => {
          toast(e.message)
          result.retry()
        },
      },
    )
    if (r)
      toast(
        b.connected && r.status === 'waiting'
          ? 'Сводка в очереди на публикацию'
          : r.status === 'sent'
            ? 'Опубликовано в учебном канале'
            : 'Проверь результат доставки',
      )
    approve(undefined)
  }
  const x = result.data
  return (
    <div className="panel stack">
      <div className="row wrap">
        <CalendarClock size={20} />
        <h2>{personal ? 'Предпросмотр' : 'Общая сводка'}</h2>
      </div>
      {!personal && (
        <p className="muted">План всей команды. Ручной выпуск не влияет на расписание и баллы.</p>
      )}
      <Choices
        label="Период сводки"
        options={personal ? periods : team}
        value={selection}
        change={(v) => {
          choose(v)
          setStatus('')
        }}
      />
      {selection === 'date' && (
        <label className="field">
          Дата по Москве
          <input
            type="date"
            value={dateValue}
            onChange={(e) => {
              setDate(e.target.value)
              setStatus('')
            }}
          />
        </label>
      )}
      {dirty && <Notice>Показаны сохранённые настройки. Чтобы увидеть изменения, сохрани их.</Notice>}
      {!period ? (
        <p>Выбери дату.</p>
      ) : x ? (
        <Restore name={'preview-' + (personal ? 'personal' : 'common') + '-' + period}>
          {personal && <DeliveryTime body={x} />}
          <Letter body={x} staff />
          <Button disabled={busy || dirty} onClick={request}>
            <Send size={17} />
            {personal ? 'Получить сводку сейчас' : 'Отправить себе'}
          </Button>
          <Receipt status={status} />
          {!personal && b.rights.senior && (!b.connected || b.integrations?.work) && (
            <Button disabled={busy} kind="secondary" onClick={() => approve(x)}>
              Опубликовать в канал
            </Button>
          )}
        </Restore>
      ) : (
        <Loading error={result.error} retry={result.retry} />
      )}
      {confirm && (
        <Modal title="Опубликовать общую сводку?" close={() => approve(undefined)}>
          <div className="stack">
            <Notice>
              {b.connected
                ? 'Сводку увидят участники рабочего канала Telegram.'
                : 'Все администраторы увидят выпуск в учебном канале.'}
            </Notice>
            <Letter body={confirm} staff />
            <Button disabled={busy} onClick={publish}>
              Подтвердить публикацию
            </Button>
            <Button kind="secondary" onClick={() => approve(undefined)}>
              Отмена
            </Button>
          </div>
        </Modal>
      )}
    </div>
  )
}
function Example({ samples }: { samples: Record<string, string> }) {
  const { busy, send } = useApp()
  const [sample, choose] = useState('new')
  const [status, setStatus] = useState('')
  return (
    <div className="panel stack">
      <h2>Проверить уведомление</h2>
      <p>Пример с вымышленными данными увидишь только ты. Заявки и баллы сохранятся без изменений.</p>
      <Select
        label="Пример"
        options={samples}
        value={sample}
        change={(v) => {
          choose(v)
          setStatus('')
        }}
      />
      <Button
        disabled={busy}
        onClick={async () => {
          const r = await send('/reports/test', { sample })
          if (r) setStatus(r.status || '')
        }}
      >
        Отправить тест себе
      </Button>
      <Receipt status={status} />
    </div>
  )
}
function Edit({ config, section }: { config: Data; section: string }) {
  const { send, busy } = useApp()
  const [draft, setDraft] = useState<Personal>()
  const [error, setError] = useState('')
  const [version, setVersion] = useState(config.version)
  const x = draft || config.data
  const dirty = !!draft
  const stale = dirty && version !== config.version
  const edit = (delta: Partial<Personal>) => {
    if (!dirty) setVersion(config.version)
    setDraft({ ...x, ...delta })
    setError('')
  }
  const save = async () => {
    const r = await send(
      '/reports/personal',
      { version, data: x },
      {
        method: 'PUT',
        message: 'Напоминания сохранены на всех устройствах',
        onError: (e) => setError(Object.values(e.fields)[0] || e.message),
      },
    )
    if (r) {
      setDraft(undefined)
      setError('')
    }
  }
  const personal = section === 'personal'
  return (
    <>
      {!!dirty && !personal && section !== 'visits' && (
        <Notice>Есть несохранённые изменения в личных настройках.</Notice>
      )}
      {section === 'team' ? (
        <Preview personal={false} />
      ) : section === 'channel' ? (
        <Channel />
      ) : section === 'test' ? (
        <Example samples={config.examples} />
      ) : (
        <>
          <section className="panel stack">
            <div className="row wrap">
              <Bell size={20} />
              <h2>{personal ? 'Личная сводка' : 'Визиты и события'}</h2>
            </div>
            {personal ? (
              <>
                <p>Только твои назначения и срочные дела. Настройки действуют на всех твоих устройствах.</p>
                <Schedule config={x} edit={edit} />
                <fieldset className="field">
                  <legend>Что включить</legend>
                  <div className="rp-grid compact">
                    {Object.entries(sections)
                      .filter(([k]) => config.defaults.sections.includes(k))
                      .map(([key, label]) => (
                        <Check
                          key={key}
                          label={label}
                          value={x.sections.includes(key)}
                          change={() => edit({ sections: toggle(x.sections, key) })}
                        />
                      ))}
                  </div>
                </fieldset>
                {x.sections.includes('decide') && (
                  <small>Решения старших выводятся отдельным блоком общей очереди.</small>
                )}
              </>
            ) : (
              <>
                <p>
                  Для каждого визита можно задать несколько напоминаний. Чтобы отключить их, убери все
                  времена из списка.
                </p>
                {(['issue', 'return', 'open', 'receive'] as const).map((id) => (
                  <VisitSettings
                    key={id}
                    id={id}
                    rules={x.visits[id]}
                    edit={(v) => edit({ visits: { ...x.visits, [id]: v } })}
                    next={config.next.find((r) => r.kind === id)}
                  />
                ))}
                <Check
                  label="Объединять одновременные напоминания"
                  value={x.group}
                  change={(group) => edit({ group })}
                />
                <fieldset className="field">
                  <legend>Сообщать сразу</legend>
                  {Object.entries(events).map(([k, label]) => (
                    <Check
                      label={label}
                      key={k}
                      value={x.events.includes(k)}
                      change={() => edit({ events: toggle(x.events, k) })}
                    />
                  ))}
                </fieldset>
              </>
            )}
            {stale && (
              <Notice>Настройки уже изменились на другом устройстве. Загрузи актуальные значения.</Notice>
            )}
            {error && <Notice tone="error">{error}</Notice>}
            <Button disabled={!dirty || stale || busy} onClick={save}>
              Сохранить настройки
            </Button>
            <div className="rp-actions">
              {dirty && (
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
              <Button kind="secondary" onClick={() => edit(config.defaults)}>
                <RotateCcw size={16} />
                Вернуть исходные настройки
              </Button>
            </div>
          </section>
          {personal && <Preview personal dirty={dirty} />}
        </>
      )}
    </>
  )
}
export default function Personal() {
  const { b, go } = useApp()
  const config = useLoad<Data>('/reports/personal', b.revision)
  const [section, choose] = useSelection('tab', 'personal')
  return (
    <Screen
      title="Мои напоминания"
      actions={
        <button type="button" className="textlink" onClick={() => go('inbox')}>
          <Mail size={17} /> Уведомления
        </button>
      }
    >
      <Choices label="Мои напоминания" options={tabs} value={section} change={choose} />
      {config.data ? (
        <Edit config={config.data} section={section} />
      ) : (
        <Loading error={config.error} retry={config.retry} />
      )}
    </Screen>
  )
}
