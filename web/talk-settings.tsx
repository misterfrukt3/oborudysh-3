import { useState } from 'react'
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { Button, Loading, Modal, Notice, Submit, useApp, useLoad } from './ui'
import { TextBox } from './talk-shared'
import type { Person, Topic } from './talk-shared'

type Settings = {
  version: number
  categories: (Topic & { recipients: number[] })[]
  templates: string[]
  warnMinutes: number
  urgentMinutes: number
  chatMonths: number
  appealMonths: number
}
type Data = Settings & { team: Person[] }
function Feedback() {
  const { b } = useApp()
  const s = useLoad<{ yes: number; no: number; comments: string[] }>('/talk/stats', b.revision)
  if (!s.data) return <Loading error={s.error} retry={s.retry} />
  return (
    <div className="stack tight">
      <h3>Удалось решить вопрос?</h3>
      <div className="tk-results">
        <div>
          <strong>{s.data.yes}</strong>Да
        </div>
        <div>
          <strong>{s.data.no}</strong>Нет
        </div>
      </div>
      <small>Здесь собраны добровольные ответы. Сотрудники и авторы не указаны.</small>
      {s.data.comments.map((x, i) => (
        <p key={i} className="subcard tk-copy">
          {x}
        </p>
      ))}
    </div>
  )
}
function Editor({ base, close }: { base: Data; close: () => void }) {
  const { busy, send } = useApp()
  const { team, ...initial } = base
  const [v, set] = useState<Settings>(initial)
  const [tab, open] = useState(0)
  const [error, fail] = useState('')
  const update = (patch: Partial<Settings>) => {
    set({ ...v, ...patch })
    fail('')
  }
  const revise = (i: number, patch: Partial<Settings['categories'][number]>) =>
    update({ categories: v.categories.map((x, k) => (k === i ? { ...x, ...patch } : x)) })
  const move = (i: number, j: number) => {
    const categories = [...v.categories]
    categories.splice(j, 0, ...categories.splice(i, 1))
    update({ categories })
  }
  const stale = base.version !== v.version
  const times = [
    ['warnMinutes', 'Выделить ожидание через, мин'],
    ['urgentMinutes', 'Срочное ожидание через, мин'],
    ['chatMonths', 'Снимки чатов после закрытия, мес.'],
    ['appealMonths', 'Снимки обращений после закрытия, мес.'],
  ] as const
  return (
    <form
      className="tk stack"
      onSubmit={async (e) => {
        e.preventDefault()
        if (stale || busy) return
        const r = await send('/talk/settings', v, {
          method: 'PUT',
          message: 'Настройки переписок сохранены',
          onError: (err) => fail(Object.values(err.fields)[0] || err.message),
        })
        if (r) close()
      }}
    >
      <fieldset className="tk-fields stack" disabled={busy}>
        <div className="chips">
          {['Категории', 'Быстрые ответы', 'Сроки', 'Отзывы о помощи'].map((x, i) => (
            <button type="button" key={x} aria-pressed={i === tab} onClick={() => open(i)}>
              {x}
            </button>
          ))}
        </div>
        {tab === 0 && (
          <>
            <p>
              Открой категорию, чтобы изменить название и получателей уведомлений. Жалобы всегда доступны
              только старшим.
            </p>
            {v.categories.map((x, i) => (
              <details key={x.key} className="tk-picker">
                <summary>
                  {i + 1}. {x.title || 'Новая категория'}
                </summary>
                <div className="stack tight">
                  <label className="field">
                    Название
                    <input
                      value={x.title}
                      maxLength={80}
                      onChange={(e) => revise(i, { title: e.target.value })}
                    />
                  </label>
                  <div className="row wrap">
                    <button
                      type="button"
                      className="round"
                      disabled={i === 0}
                      onClick={() => move(i, i - 1)}
                      aria-label="Поднять"
                    >
                      <ArrowUp size={16} />
                    </button>
                    <button
                      type="button"
                      className="round"
                      disabled={i === v.categories.length - 1}
                      onClick={() => move(i, i + 1)}
                      aria-label="Опустить"
                    >
                      <ArrowDown size={16} />
                    </button>
                    {!['complaint', 'other'].includes(x.key) && (
                      <Button
                        kind="danger"
                        onClick={() => update({ categories: v.categories.filter((v) => v.key !== x.key) })}
                      >
                        Убрать
                      </Button>
                    )}
                  </div>
                  <b>Кому сообщать</b>
                  <small>Без отметок уведомления получают все сотрудники с доступом к категории.</small>
                  {team
                    .filter((u) => x.key !== 'complaint' || u.role === 'senior')
                    .map((u) => (
                      <label key={u.id} className="check">
                        <input
                          type="checkbox"
                          checked={x.recipients.includes(u.id)}
                          onChange={(e) =>
                            revise(i, {
                              recipients: e.target.checked
                                ? [...x.recipients, u.id]
                                : x.recipients.filter((id) => id !== u.id),
                            })
                          }
                        />
                        {u.name}
                      </label>
                    ))}
                  {x.recipients.some(
                    (id) =>
                      !team.some((u) => u.id === id && (x.key !== 'complaint' || u.role === 'senior')),
                  ) && (
                    <Button
                      kind="plain"
                      onClick={() =>
                        revise(i, {
                          recipients: x.recipients.filter((id) =>
                            team.some((u) => u.id === id && (x.key !== 'complaint' || u.role === 'senior')),
                          ),
                        })
                      }
                    >
                      Убрать недоступных получателей
                    </Button>
                  )}
                </div>
              </details>
            ))}
            <Button
              kind="secondary"
              onClick={() =>
                update({
                  categories: [...v.categories, { key: 'topic-' + Date.now(), title: '', recipients: [] }],
                })
              }
            >
              <Plus size={16} />
              Добавить категорию
            </Button>
          </>
        )}
        {tab === 1 && (
          <>
            {v.templates.map((value, i) => (
              <div className="subcard stack tight" key={i}>
                <TextBox
                  title={'Ответ ' + (i + 1)}
                  value={value}
                  set={(text) => update({ templates: v.templates.map((x, k) => (i === k ? text : x)) })}
                  rows={2}
                  limit={1000}
                />
                <Button
                  kind="plain"
                  onClick={() => update({ templates: v.templates.filter((_, k) => k !== i) })}
                >
                  <Trash2 size={16} />
                  Удалить ответ
                </Button>
              </div>
            ))}
            <Button kind="secondary" onClick={() => update({ templates: [...v.templates, ''] })}>
              Добавить ответ
            </Button>
          </>
        )}
        {tab === 2 && (
          <>
            {times.map(([key, label]) => (
              <label key={key} className="field">
                {label}
                <input
                  type="number"
                  min={1}
                  max={key.endsWith('Months') ? 120 : 43200}
                  value={v[key] || ''}
                  onChange={(e) => update({ [key]: Number(e.target.value) })}
                />
              </label>
            ))}
            <small>
              Сроки для снимков не затрагивают текст сообщений и фотографии возврата. Материалы открытых
              проблем сохраняются.
            </small>
          </>
        )}
        {tab === 3 && <Feedback />}
      </fieldset>
      {error && <Notice tone="error">{error}</Notice>}
      {stale && <Notice>Настройки изменились. Проверь актуальную версию перед сохранением.</Notice>}
      {tab !== 3 && <Submit disabled={stale}>Сохранить настройки</Submit>}
    </form>
  )
}
export default function TalkSettings({ close }: { close: () => void }) {
  const { b, busy } = useApp()
  const base = useLoad<Data>('/talk/settings', b.revision)
  return (
    <Modal
      title="Настройки переписок"
      close={() => {
        if (!busy) close()
      }}
    >
      {base.data ? (
        <Editor base={base.data} close={close} />
      ) : (
        <Loading error={base.error} retry={base.retry} />
      )}
    </Modal>
  )
}
