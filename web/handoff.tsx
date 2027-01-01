import type { Person } from './types'
import { Button, date, Notice, Tag, useApp } from './ui'
import { kinds, period } from './bookingTypes'

type Target = number | null
export type Selection = { urgent: boolean; targets: Record<string, Target>; cancel: number[] }
export type Impact = {
  version: string
  check: number | null
  checkState: 'automatic' | 'manual' | null
  own: {
    number: number
    displayNo: number
    kind: keyof typeof kinds
    title: string
    start: string
    end: string
    status: string
    held: string[]
    problems: number
    canCancel: boolean
  }[]
  jobs: { key: string; title: string; at: string; private: boolean; route: string; except: number[] }[]
  team: { id: number; name: string; senior: boolean }[]
}
export function Responsibilities({ u }: { u: Person }) {
  const { b, go, send, busy } = useApp()
  const view = u.impact
  if (!view) return null
  return (
    <>
      {view.check && (
        <div className="subcard stack tight">
          {view.checkState === 'manual' ? (
            <>
              <Tag>Задача старшего</Tag>
              <b>Проверить служебные каналы</b>
              <p>
                {b.connected
                  ? 'Проверь членство во всех служебных каналах. Если права сняты, исключи бывшего администратора в Telegram. Подтверди проверку, когда доступ закрыт.'
                  : 'Проверь доступ сотрудника к служебным каналам. На тестовом стенде состав каналов имитируется.'}
              </p>
              <Button
                disabled={busy}
                kind="secondary"
                onClick={() =>
                  void send(
                    '/people/' + u.id + '/actions',
                    { version: u.version, action: 'channel_check', check: view.check },
                    { message: 'Проверка отмечена' },
                  )
                }
              >
                Отметить проверку
              </Button>
            </>
          ) : (
            <div role="status" className="stack tight">
              <b>Бот проверяет служебные каналы</b>
              <p>
                Отправка в каналы приостановлена. Если бот не сможет закрыть доступ, здесь появится задача
                для ручной проверки.
              </p>
            </div>
          )}
        </div>
      )}
      {view.jobs.length > 0 && (
        <details className="subcard">
          <summary>Встречи и переписки · {view.jobs.length}</summary>
          <div className="stack tight">
            {view.jobs.map((j) => (
              <Button kind="secondary" key={j.key} onClick={() => go(j.route)}>
                {j.title} · {date(j.at)}
              </Button>
            ))}
          </div>
        </details>
      )}
    </>
  )
}

export function TransferPlan({
  view,
  partial,
  release,
  personal,
  selection,
  change,
}: {
  view: Impact
  partial: boolean
  release: boolean
  personal: boolean
  selection: Selection
  change: (s: Selection) => void
}) {
  const jobs = view.jobs.filter((j) => release || (partial && j.private))
  const { targets, urgent, cancel } = selection
  const eligible = (j: Impact['jobs'][number], s: Impact['team'][number]) =>
    (!j.private || s.senior) && !j.except.includes(s.id)
  const common = view.team.filter((r) => jobs.every((j) => eligible(j, r)))
  const selected = jobs.map((j) => targets[j.key] || '')
  const all = selected.every((id) => id === selected[0]) ? selected[0] : 'split'
  return (
    <>
      {personal && (
        <div className="stack tight">
          <h3>Имущество и брони</h3>
          {!!view.own.length && (
            <p>
              Отметь только те будущие брони, которые нужно отменить. Остальные сохранятся. Перед выдачей
              доступ проверят ещё раз.
            </p>
          )}
          {!view.own.length && <small>Нет имущества на руках, активных броней и открытых проблем.</small>}
          {view.own.map((r) => (
            <div className="subcard stack tight" key={r.number}>
              <b>
                {kinds[r.kind]} №{r.displayNo} · {r.title}
              </b>
              <small>
                {period(r)} · {r.status}
              </small>
              {!!r.held.length && <p>На руках · {r.held.join(', ')}</p>}
              {!!r.problems && <Notice>Открытых проблем · {r.problems}</Notice>}
              {r.canCancel && (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={cancel.includes(r.number)}
                    onChange={(e) =>
                      change({
                        ...selection,
                        cancel: e.target.checked
                          ? [...cancel, r.number]
                          : cancel.filter((n) => n !== r.number),
                      })
                    }
                  />
                  <span>
                    Отменить · {kinds[r.kind]} №{r.displayNo}
                  </span>
                </label>
              )}
            </div>
          ))}
          {!!cancel.length && (
            <Notice tone="error">
              После сохранения отменятся выбранные брони.{' '}
              {view.own
                .filter((r) => cancel.includes(r.number))
                .map((r) => kinds[r.kind] + ' №' + r.displayNo)
                .join(', ')}
              .
            </Notice>
          )}
          <p>Сдача техники и начатой студии, история и связь с командой сохранятся.</p>
        </div>
      )}
      {(release || partial) && (
        <div className="stack">
          <h3>Передача задач</h3>
          {partial && (
            <p>Обычные встречи и переписки останутся у сотрудника. Закрытые обращения доступны старшим.</p>
          )}
          {jobs.length === 0 ? (
            <small>Нет незавершённых дел для передачи.</small>
          ) : (
            <>
              <label className="check">
                <input
                  type="checkbox"
                  checked={urgent}
                  onChange={(e) => change({ ...selection, urgent: e.target.checked, targets: {} })}
                />
                <span>Срочно снять права и вернуть дела в очередь</span>
              </label>
              {!urgent && (
                <label className="field">
                  Передать все задачи
                  <select
                    value={all}
                    onChange={(e) =>
                      change({
                        ...selection,
                        targets: Object.fromEntries(
                          jobs.map((j) => [j.key, Number(e.target.value) || null]),
                        ),
                      })
                    }
                  >
                    <option value="">В свободную очередь</option>
                    {all === 'split' && (
                      <option value="split" disabled>
                        Разные исполнители
                      </option>
                    )}
                    {common.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {jobs.map((j) => (
                <div className="subcard stack tight" key={j.key}>
                  <b>{j.title}</b>
                  <small>
                    {date(j.at, true)}
                    {j.private ? ' · Только старшие' : ''}
                  </small>
                  {!urgent && (
                    <select
                      aria-label={'Передать · ' + j.title}
                      value={targets[j.key] || ''}
                      onChange={(e) =>
                        change({
                          ...selection,
                          targets: { ...targets, [j.key]: Number(e.target.value) || null },
                        })
                      }
                    >
                      <option value="">В свободную очередь</option>
                      {view.team
                        .filter((r) => eligible(j, r))
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                    </select>
                  )}
                </div>
              ))}
            </>
          )}
          {release && (
            <Notice>
              После сохранения служебный доступ закроется. Старшему придёт задача проверить доступ к
              каналам. Прошлые выдачи сохранятся в истории.
            </Notice>
          )}
        </div>
      )}
    </>
  )
}
