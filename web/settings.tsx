import { useState } from 'react'
import { ChevronRight, Plus, Trash2 } from 'lucide-react'
import type { Config, Contact, Mode, Person, Rule, Settings as Schema } from './types'
import { Log } from './people'
import { Choices, Field } from './forms'
import { SectionNav } from './sectionNav'
import {
  Button,
  date,
  fullName,
  labels,
  levelName,
  Loading,
  Modal,
  Notice,
  PageTitle,
  Submit,
  useApp,
  useLoad,
} from './ui'
import './settings227.css'

const sections = [
  'Режим работы',
  'Регистрация',
  'Правила',
  'Контакты',
  'Проверка анкет',
  'Сверка с таблицей',
  'Ограничения',
  'Помощь',
  'История',
]
function Rules({ list }: { list: Rule[] }) {
  const { send } = useApp()
  const [selected, setSelected] = useState('equipment')
  const [editing, set] = useState<Rule>()
  const [error, setError] = useState('')
  const versions = list.filter((d) => d.id === selected)
  const doc = versions[0]
  if (!doc) return null
  return (
    <div className="stack">
      <div className="tab-strip">
        {['equipment', '626', '628'].map((key, i) => (
          <button type="button" key={key} aria-pressed={selected === key} onClick={() => setSelected(key)}>
            {['Техника', '626', '628'][i]}
          </button>
        ))}
      </div>
      <h3>
        {doc.title} · редакция {doc.version}
      </h3>
      <p>{doc.summary}</p>
      <p>{doc.body}</p>
      <Button
        kind="secondary"
        onClick={() => {
          set({ ...doc, required: false })
          setError('')
        }}
      >
        Новая редакция
      </Button>
      <h3>Все редакции</h3>
      {versions.map((r) => (
        <details className="question" key={r.version}>
          <summary>
            Редакция {r.version} · {date(r.at)}
            <ChevronRight />
          </summary>
          <p>
            {r.author || 'Стартовая редакция'} ·{' '}
            {r.required ? 'Требует согласия' : 'Без повторного согласия'}
          </p>
          <p>{r.summary}</p>
          <p>{r.body}</p>
        </details>
      ))}
      {editing && (
        <Modal title={'Новая редакция · ' + editing.title} close={() => set(undefined)}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              const { summary, body, required, version } = editing
              void send(
                '/settings/rules/' + editing.id,
                { summary, body, required, version },
                {
                  message: 'Правила обновлены',
                  onError: (err) => setError(Object.values(err.fields)[0] || err.message),
                },
              ).then((r) => {
                if (r) set(undefined)
              })
            }}
          >
            <label className="field">
              Краткое положение
              <textarea
                rows={2}
                maxLength={260}
                value={editing.summary}
                onChange={(e) => set({ ...editing, summary: e.target.value })}
              />
            </label>
            <label className="field">
              Полный текст
              <textarea
                rows={6}
                maxLength={6000}
                value={editing.body}
                onChange={(e) => set({ ...editing, body: e.target.value })}
              />
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={editing.required}
                onChange={(e) => set({ ...editing, required: e.target.checked })}
              />
              Запросить повторное согласие
            </label>
            {editing.required && (
              <Notice>
                Все участники, в том числе старшие, увидят правила при следующей проверке доступа.
              </Notice>
            )}
            {error && <Notice tone="error">{error}</Notice>}
            <Submit>Опубликовать на стенде</Submit>
          </form>
        </Modal>
      )}
    </div>
  )
}
function ContactEditor({
  person,
  change,
  remove,
}: {
  person: Contact
  change: (v: Contact) => void
  remove?: () => void
}) {
  return (
    <div className="subcard stack tight">
      <label className="field">
        Имя
        <input
          maxLength={80}
          value={person.name}
          onChange={(e) => change({ ...person, name: e.target.value })}
        />
      </label>
      <label className="field">
        Ник без @
        <input
          maxLength={32}
          value={person.username}
          onChange={(e) => change({ ...person, username: e.target.value.replace(/^@/, '') })}
        />
      </label>
      {remove && (
        <Button kind="plain" onClick={remove}>
          <Trash2 />
          Убрать контакт
        </Button>
      )}
    </div>
  )
}
function Lines({
  value,
  onChange,
  label,
}: {
  value: string[]
  onChange: (v: string[]) => void
  label: string
}) {
  const [text, set] = useState(value.join('\n'))
  return (
    <label className="field">
      {label}
      <small>Каждый вариант с новой строки</small>
      <textarea
        maxLength={7260}
        rows={Math.min(7, Math.max(3, value.length + 1))}
        value={text}
        onChange={(e) => {
          set(e.target.value)
          onChange(
            e.target.value
              .split('\n')
              .map((s) => s.trim())
              .filter(Boolean),
          )
        }}
      />
    </label>
  )
}
export const moscowLocal = (t: string | null) =>
  t ? new Date(Date.parse(t) + 10800000).toISOString().slice(0, 16) : ''
function ModeEditor({
  m,
  label,
  change,
  admin,
}: {
  m: Mode
  label: string
  change: (m: Mode) => void
  admin?: boolean
}) {
  return (
    <div className="stack subcard">
      <label className="field">
        {label}
        <select value={m.mode} onChange={(e) => change({ ...m, mode: e.target.value as Mode['mode'] })}>
          <option value="open">Открыто</option>
          <option value="pause">{admin ? 'Пауза новых броней' : 'Пауза регистрации'}</option>
          {admin && <option value="admin">Только администрация</option>}
        </select>
      </label>
      {m.mode !== 'open' && (
        <>
          <label className="field">
            Причина и сообщение участникам
            <textarea
              maxLength={500}
              value={m.reason}
              onChange={(e) => change({ ...m, reason: e.target.value })}
            />
          </label>
          {(['from', 'until'] as const).map((k) => (
            <label key={k} className="field">
              {k === 'from' ? 'Начало, мск' : 'Возобновить, мск'}
              <small>
                {k === 'from'
                  ? 'Оставь пустым для немедленного начала'
                  : 'Без даты ограничение действует до ручной отмены'}
              </small>
              <input
                type="datetime-local"
                value={moscowLocal(m[k])}
                onChange={(e) =>
                  change({ ...m, [k]: e.target.value ? e.target.value + ':00+03:00' : null })
                }
              />
            </label>
          ))}
        </>
      )}
    </div>
  )
}

function Edit({ schema: s, refetch }: { schema: Schema; refetch: () => void }) {
  const { b, send, route, busy, switchRole } = useApp()
  const [i, section] = useState(route === 'settings/sync' ? 5 : 0)
  const [cfg, set] = useState<Config>(s.data),
    [version, saveVersion] = useState(s.version)
  const [error, setError] = useState(''),
    [dirty, mark] = useState(false)
  const people = useLoad<{ items: Person[] }>('/people', b.revision)
  const update = (patch: Partial<Config>) => {
    set({ ...cfg, ...patch })
    mark(true)
    setError('')
  }
  const sync = (patch: Partial<Config['sync']>) => update({ sync: { ...cfg.sync, ...patch } })
  const mappings = {
    ...cfg.sync.columns,
    faculty: cfg.sync.columns.faculty || '',
    squad: cfg.sync.columns.squad || '',
  }
  const linkColumn = (key: string, value: string) => {
    const columns = { ...cfg.sync.columns }
    if (value) columns[key] = value
    else delete columns[key]
    sync({ columns })
  }
  const contact = (x: Contact, j: number) =>
    update({ contacts: cfg.contacts.map((v, k) => (k === j ? x : v)) })
  const save = () => {
    void send(
      '/settings',
      { version, data: cfg },
      {
        method: 'PUT',
        message: 'Настройки сохранены',
        onError: (e) => setError(Object.values(e.fields).join(' ') || e.message),
      },
    ).then((r) => {
      if (r) {
        mark(false)
        saveVersion(r.version!)
        refetch()
      }
    })
  }
  const numeric = (label: string, value: number, set: (n: number) => void) => (
    <label className="field">
      {label}
      <input
        type="number"
        inputMode="numeric"
        min="1"
        value={value || ''}
        onChange={(e) => set(Number(e.target.value))}
      />
    </label>
  )
  const reviewers = people.data?.items.filter((p) => p.staff === 'senior') || []
  return (
    <div className="config" data-unsaved={dirty || undefined} inert={busy}>
      <SectionNav
        className="panel config-menu"
        label="Разделы настроек"
        active={String(i)}
        options={sections.map((title, k) => ({ key: String(k), title }))}
        onSelect={(key) => {
          section(Number(key))
          document.querySelector('.work')?.scrollTo(0, 0)
        }}
      />
      <section className="panel stack">
        <h2>{sections[i]}</h2>
        {version !== s.version && (
          <Notice tone="error">
            Настройки обновил другой сотрудник. Новая версия доступна после перезагрузки.
            <Button
              kind="plain"
              onClick={() => (b.phoneRole ? void switchRole(b.phoneRole, route) : location.reload())}
            >
              Обновить
            </Button>
          </Notice>
        )}
        {i === 0 && (
          <>
            <ModeEditor
              m={cfg.modes.service}
              label="Всё приложение"
              admin
              change={(v) => update({ modes: { ...cfg.modes, service: v } })}
            />
            <ModeEditor
              m={cfg.modes.registration}
              label="Регистрация"
              change={(v) => update({ modes: { ...cfg.modes, registration: v } })}
            />
            <small>
              Пауза новых броней сохраняет доступ к профилю. Бронирование на этом стенде закрыто.
            </small>
          </>
        )}
        {i === 1 && (
          <>
            <Lines
              value={cfg.organizations}
              onChange={(organizations) => update({ organizations })}
              label="Организации"
            />
            <Field name="disabledOrgs" errors={{}} title="Приостановить регистрацию для организаций" group>
              <Choices
                items={cfg.organizations}
                value={cfg.disabledOrgs}
                onChange={(disabledOrgs) => update({ disabledOrgs })}
              />
            </Field>
            <Lines
              value={cfg.departments}
              onChange={(departments) => update({ departments })}
              label="Отделы Media BMSTU"
            />
            <Lines
              value={cfg.faculties}
              onChange={(faculties) => update({ faculties })}
              label="Факультеты ССФ"
            />
            <Lines value={cfg.squads} onChange={(squads) => update({ squads })} label="Отряды ССО" />
            <small>Организации и отделы в анкете не дают дополнительных прав.</small>
            <Field name="levels" errors={{}} title="Доступные уровни" group>
              <Choices
                items={['СО/ССФ', 'Стажёр', 'Активист']}
                format={levelName}
                value={cfg.levels}
                onChange={(levels) => update({ levels })}
              />
            </Field>
            <label className="check">
              <input
                type="checkbox"
                checked={cfg.requireNote}
                onChange={(e) => update({ requireNote: e.target.checked })}
              />
              Комментарий обязателен
            </label>
          </>
        )}
        {i === 2 && <Rules list={s.documents} />}
        {i === 3 && (
          <>
            <p>
              Один список для регистрации и проверки профиля. При пустом списке покажем резервный контакт.
            </p>
            {cfg.contacts.map((x, j) => (
              <ContactEditor
                key={j}
                person={x}
                change={(p) => contact(p, j)}
                remove={() => update({ contacts: cfg.contacts.filter((_, k) => k !== j) })}
              />
            ))}
            <Button
              kind="secondary"
              onClick={() => update({ contacts: [...cfg.contacts, { name: '', username: '' }] })}
            >
              <Plus />
              Добавить ответственного
            </Button>
            <h3>Резервная связь</h3>
            <ContactEditor person={cfg.fallback} change={(fallback) => update({ fallback })} />
          </>
        )}
        {i === 4 && (
          <>
            <Lines
              label="Шаблоны для исправления и отказа"
              value={cfg.reasons}
              onChange={(reasons) => update({ reasons })}
            />
            <h3>Если прошло 12 часов</h3>
            {numeric('Повтор напоминания, минут', cfg.reminderMinutes, (reminderMinutes) =>
              update({ reminderMinutes }),
            )}
            <label className="field">
              Текст напоминания
              <textarea
                maxLength={500}
                value={cfg.reminderText}
                onChange={(e) => update({ reminderText: e.target.value })}
              />
            </label>
          </>
        )}
        {i === 5 && (
          <>
            <p>
              Одна тестовая таблица для всех организаций. Настрой соответствие её столбцов полям профиля.
            </p>
            {numeric('Интервал проверок, минут', cfg.sync.interval, (interval) => sync({ interval }))}
            {numeric('Остановить сверку, если исчезло не меньше, %', cfg.sync.threshold, (threshold) =>
              sync({ threshold }),
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={cfg.sync.notify}
                onChange={(e) => sync({ notify: e.target.checked })}
              />
              Сводка при изменениях
            </label>
            {numeric('Интервал сводок, минут', cfg.sync.summaryMinutes, (summaryMinutes) =>
              sync({ summaryMinutes }),
            )}
            <Field
              name="recipients"
              group
              title="Получатели"
              hint="При пустом выборе сводку получат все действующие старшие."
              errors={{}}
            >
              {reviewers.map((u) => (
                <label className="check" key={u.id}>
                  <input
                    type="checkbox"
                    checked={cfg.sync.recipients.includes(u.id)}
                    onChange={(e) =>
                      sync({
                        recipients: e.target.checked
                          ? [...cfg.sync.recipients, u.id]
                          : cfg.sync.recipients.filter((k) => k !== u.id),
                      })
                    }
                  />
                  {fullName(u.profile)}
                </label>
              ))}
            </Field>
            <div className="grid2">
              {Object.entries(mappings).map(([k, v]) => {
                const optional = k === 'faculty' || k === 'squad'
                const missing = v && !s.columns.includes(v)
                return (
                  <label key={k} className="field">
                    {labels[k] ||
                      ({ telegram: 'Telegram ID', id: 'Ключ строки' } as Record<string, string>)[k]}
                    <select value={v} onChange={(e) => linkColumn(k, e.target.value)}>
                      {optional && <option value="">Не использовать</option>}
                      {missing && (
                        <option value={v} disabled>
                          {v} · столбец отсутствует
                        </option>
                      )}
                      {s.columns.map((t) => (
                        <option key={t} value={t}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </label>
                )
              })}
            </div>
          </>
        )}
        {i === 6 && (
          <>
            <Lines
              label="Причины ограничения"
              value={cfg.restrictionReasons}
              onChange={(restrictionReasons) => update({ restrictionReasons })}
            />
            <Lines
              label="Типовые сроки в часах"
              value={cfg.terms.map(String)}
              onChange={(v) => update({ terms: v.map(Number) })}
            />
          </>
        )}
        {i === 7 && (
          <>
            {cfg.help.map((item, j) => (
              <div className="subcard stack tight" key={j}>
                {(['category', 'question', 'answer'] as const).map((k, l) => {
                  const setVal = (v: string) =>
                    update({ help: cfg.help.map((h, m) => (j === m ? { ...h, [k]: v } : h)) })
                  return (
                    <label className="field" key={k}>
                      {['Категория', 'Вопрос', 'Ответ'][l]}
                      {l === 2 ? (
                        <textarea
                          maxLength={1500}
                          value={item[k]}
                          onChange={(e) => setVal(e.target.value)}
                        />
                      ) : (
                        <input maxLength={1500} value={item[k]} onChange={(e) => setVal(e.target.value)} />
                      )}
                    </label>
                  )
                })}
                <Button kind="plain" onClick={() => update({ help: cfg.help.filter((_, k) => k !== j) })}>
                  Убрать вопрос
                </Button>
              </div>
            ))}
            <Button
              kind="secondary"
              onClick={() => update({ help: [...cfg.help, { question: '', category: '', answer: '' }] })}
            >
              Добавить вопрос
            </Button>
          </>
        )}
        {i === 8 && <Log items={s.history} />}
        {(dirty || ![2, 8].includes(i)) && (
          <form
            className="sticky-action stack tight"
            onSubmit={(e) => {
              e.preventDefault()
              save()
            }}
          >
            {error && <Notice tone="error">{error}</Notice>}
            <Submit disabled={!dirty || s.version !== version}>Сохранить настройки</Submit>
          </form>
        )}
      </section>
    </div>
  )
}
export default function Settings() {
  const { b } = useApp()
  const info = useLoad<Schema>('/settings', b.revision)
  return (
    <div className="wide stack settings-227">
      <PageTitle title="Настройки" back />
      {info.data ? (
        <Edit schema={info.data} refetch={info.retry} />
      ) : (
        <Loading error={info.error} retry={info.retry} />
      )}
    </div>
  )
}
