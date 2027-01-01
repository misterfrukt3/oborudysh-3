import { useEffect, useState } from 'react'
import { Bell, Check, Clock3, DoorOpen, Plus, Users } from 'lucide-react'
import { read, asError } from './api'
import { kinds, time } from './bookingTypes'
import { ClockInput } from './clockInput'
import { Button, Loading, Modal, Notice, Tag, useApp, useLoad } from './ui'
import {
  Screen,
  type Assignment,
  AssignmentPreview,
  VisitText,
  Warnings,
  Select,
  Chips,
  useClock,
  useQuery,
  type Visit,
  type Appointment,
  type FilterOption,
} from './tasksCommon'

type Public = { name: string; until: string; free: boolean }
type BoardData = { people: Public[]; count: number; watching: boolean; now: string }
type Busy = { start: string; end: string }
type Presence = { until: string; busy: Busy[]; show: boolean; free: boolean }
type DeskData = Presence & {
  now: string
  active: boolean
  version: number
  closing: string
  busyNow: boolean
  remaining: Appointment[]
  visits: Visit[]
  people: (Public & { uid: number; visible: boolean; busy: [string, string][] })[]
}

export function Board() {
  const { b, send, busy } = useApp()
  const [data, set] = useState<BoardData>()
  const [error, warn] = useState('')
  const [turn, resume] = useState(0)
  const tick = useClock(10000)
  const retry = () => resume((t) => t + 1)
  useEffect(() => {
    let active = true
    void read<BoardData>('/tasks/board')
      .then((d) => {
        if (active) {
          set(d)
          warn('')
        }
      })
      .catch((e) => {
        if (!active) return
        if (asError(e).status) set(undefined)
        warn(asError(e).message)
      })
    const lost = () => warn('Связь прервалась.')
    window.addEventListener('offline', lost)
    window.addEventListener('online', retry)
    return () => {
      active = false
      window.removeEventListener('offline', lost)
      window.removeEventListener('online', retry)
    }
  }, [turn, tick, b.revision])
  const toggle = async (enabled: boolean) => {
    if (await send('/tasks/board', { enabled })) retry()
  }
  return (
    <Screen narrow title="Сейчас в рубке">
      {!data ? (
        <Loading error={error} retry={retry} />
      ) : (
        <>
          {error && (
            <Notice tone="error">
              Данные устарели. {error}{' '}
              <button type="button" className="textlink" onClick={retry}>
                Обновить
              </button>
            </Notice>
          )}
          <section className="panel stack">
            <div className="row wrap">
              <Users />
              <h2>
                {data.count
                  ? 'Свободны · ' + data.count
                  : data.people.length
                    ? 'Сейчас все заняты'
                    : 'Пока никто не отметил, что свободен'}
              </h2>
            </div>
            {data.people.map((p, i) => (
              <div className="task-person" key={p.name + i}>
                <span>
                  <b>{p.name}</b>
                  <small>В рубке до {time(p.until)} мск</small>
                </span>
                <Tag key={p.free ? 'free' : 'busy'} tone={p.free ? 'good' : 'attention'}>
                  {p.free ? 'Свободен' : 'Занят'}
                </Tag>
              </div>
            ))}
            {!!data.people.length && (
              <small>
                Время ухода показывает, до какого часа сотрудник на месте. Он может быть занят частью дня.
              </small>
            )}
          </section>
          {(data.watching || !data.count) && (
            <section className="panel stack task-watch" key={data.watching ? 'subscribed' : 'subscribe'}>
              {data.watching ? (
                <>
                  <b role="status" className="task-confirmed">
                    <Check size={18} aria-hidden="true" /> Уведомление включено
                  </b>
                  <Button disabled={busy || !!error} kind="secondary" onClick={() => toggle(false)}>
                    Отменить
                  </Button>
                </>
              ) : (
                <Button disabled={busy || !!error} onClick={() => toggle(true)}>
                  <Bell size={18} />
                  Сообщить, когда кто-нибудь освободится
                </Button>
              )}
              <small>
                Одно сообщение в Telegram, когда появится свободный администратор. Уведомление не даёт
                приоритета.
              </small>
            </section>
          )}
        </>
      )}
    </Screen>
  )
}

function request(p: Presence) {
  return { until: p.until, busy: p.busy, visible: p.show, free: p.free }
}
function presence(version: number, p: Presence) {
  return {
    action: 'presence',
    version,
    ...request(p),
    ...(p.show ? { audience: 'members' } : {}),
  }
}
const fullTime = (v: string) => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(v)
function PresenceForm({
  d,
  close,
  edit,
  reload,
}: {
  d: DeskData
  close: () => void
  edit: () => void
  reload: () => void
}) {
  const { send, busy } = useApp()
  const [opened, pin] = useState(d.version)
  const [form, set] = useState<Presence>({ until: d.until, busy: d.busy, show: d.show, free: d.free })
  const [picked, choose] = useState(d.show)
  const changed = opened !== d.version
  const patch = (v: Partial<Presence>) => {
    edit()
    set((old) => ({ ...old, ...v }))
  }
  const span = (i: number, v: Partial<Busy>) =>
    patch({ busy: form.busy.map((item, k) => (k === i ? { ...item, ...v } : item)) })
  const complete =
    fullTime(form.until) &&
    form.busy.every((x) => (x.start === 'now' || fullTime(x.start)) && fullTime(x.end))
  const preview = useQuery<{ visits: Visit[] }>(
    complete && !changed ? { view: 'desk', ...request(form) } : null,
  )
  if (changed) {
    // A previous shift's consent and status cannot be reapplied by a refresh.
    // Keep typed times available until the operator explicitly decides.
    const resume = (keep: boolean) => {
      pin(d.version)
      choose(false)
      set({ until: keep ? form.until : '', busy: keep ? form.busy : [], show: false, free: false })
      if (!keep) close()
    }
    return (
      <section className="panel stack">
        <h2>{d.active ? 'Отметка изменилась' : 'Прежняя смена завершена'}</h2>
        {d.active && (
          <p>
            Сейчас ты в рубке до {d.until}.{' '}
            {d.show ? 'Твоё имя есть на доске.' : 'Отметку видят только администраторы.'}
          </p>
        )}
        <Notice>
          Черновик не сохранён. Если оставишь своё время, для показа на доске снова потребуется согласие.
        </Notice>
        {form.until && <strong>В черновике до {form.until} мск</strong>}
        {form.busy.map((item, i) => (
          <small key={i}>
            Занятость · {item.start === 'now' ? 'сейчас' : item.start || '…'}–{item.end || '…'}
          </small>
        ))}
        <Button kind="secondary" disabled={busy} onClick={() => resume(true)}>
          Оставить моё время
        </Button>
        <Button kind="plain" disabled={busy} onClick={() => resume(false)}>
          {d.active ? 'К текущей отметке' : 'Заполнить заново'}
        </Button>
      </section>
    )
  }
  const shortcut = (minutes: number) => {
    const [h, m] = time(d.now).split(':').map(Number)
    const value = Math.min(h * 60 + m + minutes, 1439)
    patch({
      until: String(Math.floor(value / 60)).padStart(2, '0') + ':' + String(value % 60).padStart(2, '0'),
    })
  }
  return (
    <form
      className="panel stack"
      onSubmit={async (e) => {
        e.preventDefault()
        if (!complete || busy || preview.error || (form.show && !picked)) return
        if (
          await send('/tasks/desk', presence(opened, form), {
            message: 'Время в рубке сохранено',
          })
        )
          close()
        else reload()
      }}
    >
      <h2>{d.active ? 'Изменить время и видимость' : 'До какого времени ты на месте?'}</h2>
      <div className="chips">
        {[
          [30, '30 минут'],
          [60, '1 час'],
          [120, '2 часа'],
        ].map(([m, t]) => (
          <button type="button" key={m} onClick={() => shortcut(Number(m))}>
            {t}
          </button>
        ))}
        <button
          type="button"
          aria-label="До закрытия"
          disabled={!d.closing}
          onClick={() => patch({ until: d.closing })}
        >
          До закрытия{d.closing && ' · ' + d.closing}
        </button>
      </div>
      <ClockInput
        label="До какого времени · мск"
        required
        value={form.until}
        change={(until) => patch({ until })}
      />
      {!!form.busy.length && (
        <>
          <h3>Занятость</h3>
          <small>Визиты на эти часы можно взять вручную. Уже принятые останутся за тобой.</small>
        </>
      )}
      {form.busy.map((item, i) => (
        <div className="subcard stack tight task-busy-range" key={i}>
          <div className="task-pair">
            {item.start === 'now' ? (
              <Button kind="secondary" onClick={() => span(i, { start: time(d.now) })}>
                Сейчас · изменить
              </Button>
            ) : (
              <ClockInput label="Начало" value={item.start} change={(start) => span(i, { start })} />
            )}
            <ClockInput label="Конец" value={item.end} change={(end) => span(i, { end })} />
          </div>
          <div className="toolbar">
            {item.start !== 'now' && (
              <button type="button" className="textlink" onClick={() => span(i, { start: 'now' })}>
                С этого момента
              </button>
            )}
            <button
              type="button"
              className="textlink"
              onClick={() => patch({ busy: form.busy.filter((_, k) => k !== i) })}
            >
              Убрать промежуток
            </button>
          </div>
        </div>
      ))}
      <Button kind="secondary" onClick={() => patch({ busy: [...form.busy, { start: 'now', end: '' }] })}>
        <Plus size={18} />
        Добавить занятость
      </Button>
      <label className="check">
        <input
          type="checkbox"
          checked={form.show}
          onChange={(e) => {
            patch({ show: e.target.checked })
            choose(false)
          }}
        />
        Показывать меня всем зарегистрированным участникам
      </label>
      <small>
        На доске «Сейчас в рубке» участники увидят твоё имя, статус и время ухода. Визиты и интервалы
        занятости видят только администраторы. Показ можно отключить в любой момент.
      </small>
      {form.show && (
        <>
          <Chips
            label="Мой статус"
            value={picked ? (form.free ? 'free' : 'busy') : ''}
            options={{ free: 'Свободен', busy: 'Занят' }}
            change={(v) => {
              choose(true)
              patch({ free: v === 'free' })
            }}
          />
          <small>В период занятости на доске будет «Занят». После него вернётся выбранный статус.</small>
        </>
      )}
      {complete &&
        (preview.error ? (
          <Notice tone="error">{preview.error}</Notice>
        ) : (
          preview.data && (
            <details className="task-details">
              <summary>
                Визиты до {form.until} · {preview.data.visits.length}
              </summary>
              <div className="stack tight">
                {preview.data.visits.map((v) => (
                  <div key={v.key} className="subcard stack tight">
                    <VisitText v={v} />
                    {v.reason && <small>{v.reason}</small>}
                    <Warnings v={v} />
                  </div>
                ))}
              </div>
            </details>
          )
        ))}
      <small>Отметка присутствия не меняет назначения. Визиты ты выберешь отдельно.</small>
      <Button type="submit" disabled={busy || !complete || !!preview.error || (form.show && !picked)}>
        {d.active ? 'Сохранить изменения' : 'Отметиться в рубке'}
      </Button>
      {d.active && (
        <Button kind="plain" onClick={close}>
          Отменить
        </Button>
      )}
    </form>
  )
}

function Claims({ d, reload }: { d: DeskData; reload: () => void }) {
  const { send, busy } = useApp()
  const [original] = useState(() => new Map(d.visits.map((v) => [v.key, v.signature])))
  const [selected, select] = useState<Record<string, string | undefined>>(() =>
    Object.fromEntries(d.visits.filter((v) => !v.reason && !v.busy).map((v) => [v.key, v.signature])),
  )
  const [confirm, review] = useState<Visit[]>()
  const picked = d.visits.filter((v) => !v.reason && selected[v.key] === v.signature)
  const all = d.visits.filter((v) => !v.reason)
  const conflicts = (rows: Visit[]) =>
    rows.some((v, i) => v.busy || v.clash?.length || rows.some((p, j) => j !== i && p.at === v.at))
  const changed = confirm?.some((v) => !picked.some((r) => r.key === v.key && r.signature === v.signature))
  const take = async (rows: Visit[]) => {
    const ok = await send(
      '/tasks/desk',
      {
        action: 'claim',
        version: d.version,
        visits: rows.map(({ key, signature }) => ({ key, signature })),
        accept: conflicts(rows),
      },
      { message: 'Задачи добавлены в твой план' },
    )
    review(undefined)
    if (ok) select({})
    reload()
  }
  return (
    <section className="panel stack">
      <div className="row wrap">
        <h2>Визиты до {d.until}</h2>
        <Tag>{d.visits.length}</Tag>
      </div>
      {!d.visits.length && <p>Пока нет очных выдач и приёмов техники. Новые визиты появятся здесь.</p>}
      {d.visits.map((v) => (
        <div className="subcard stack tight" key={v.key}>
          {original.get(v.key) !== v.signature && !v.reason && (
            <Tag tone="attention">Новый или изменённый визит</Tag>
          )}
          {v.reason ? (
            <>
              <VisitText v={v} />
              <small>{v.reason}</small>
            </>
          ) : (
            <>
              <label className="task-check">
                <input
                  type="checkbox"
                  aria-label={'Взять визит · ' + v.label + ' · ' + kinds[v.kind] + ' №' + v.displayNo}
                  checked={selected[v.key] === v.signature}
                  onChange={(e) =>
                    select({ ...selected, [v.key]: e.target.checked ? v.signature : undefined })
                  }
                />
                <VisitText v={v} />
              </label>
              <Warnings v={v} more={picked.filter((x) => x.key !== v.key && x.at === v.at)} />
            </>
          )}
        </div>
      ))}
      {!!all.length && (
        <>
          <small>
            Ответственность перейдёт к тебе только после подтверждения. Новые и изменённые визиты отметь
            вручную.
          </small>
          <Button disabled={busy || !picked.length} onClick={() => review(picked)}>
            <span>
              {picked.length === all.length ? 'Взять все' : 'Взять выбранные'} ·{' '}
              <span key={picked.length} className="tp-value">
                {picked.length}
              </span>
            </span>
          </Button>
        </>
      )}
      {confirm && (
        <Modal title="Принять визиты?" close={() => !busy && review(undefined)}>
          {confirm.map((v) => (
            <div className="subcard stack tight" key={v.key}>
              <VisitText v={v} />
              <Warnings v={v} more={confirm.filter((x) => x.key !== v.key && x.at === v.at)} />
            </div>
          ))}
          {changed && (
            <Notice tone="error">Состав визитов изменился. Вернись к списку и проверь назначения.</Notice>
          )}
          <Button disabled={busy || changed} onClick={() => take(confirm)}>
            {conflicts(confirm) ? 'Взять всё равно' : 'Подтвердить'} · {confirm.length}
          </Button>
          <Button kind="plain" disabled={busy} onClick={() => review(undefined)}>
            Отказаться
          </Button>
        </Modal>
      )}
    </section>
  )
}

function Outstanding({ rows }: { rows: Appointment[] }) {
  const { b, busy, go, send } = useApp()
  const [pick, set] = useState<Appointment>()
  const [target, to] = useState('')
  const schedule = useQuery<Assignment>(
    pick && target
      ? { view: 'assignment', number: pick.number, slot: pick.slot, uid: Number(target) }
      : null,
  )
  const team = useLoad<{ staff: FilterOption[] }>(pick ? '/tasks/meta' : null, b.revision)
  if (!rows.length) return null
  return (
    <section className="panel stack">
      <h2>Остались за тобой · {rows.length}</h2>
      <p>Уход из рубки оставляет назначения в силе. До согласия коллеги отвечаешь ты.</p>
      {rows.map((v) => (
        <div key={v.key} className="subcard stack tight">
          <VisitText v={v} />
          <div className="toolbar">
            <button type="button" className="textlink" onClick={() => go('booking/' + v.number)}>
              {kinds[v.kind]} №{v.displayNo}
            </button>
            <button
              type="button"
              className="textlink"
              onClick={() => {
                set(v)
                to('')
              }}
            >
              Передать или освободить
            </button>
          </div>
        </div>
      ))}
      {pick && (
        <Modal title="Ответственность за визит" close={() => !busy && set(undefined)}>
          <VisitText v={pick} />
          {team.data ? (
            <Select
              label="Предложить коллеге"
              empty="Выбери сотрудника"
              value={target}
              change={to}
              options={team.data.staff.filter((x) => x.id !== b.me.id)}
            />
          ) : (
            <Loading error={team.error} retry={team.retry} />
          )}
          {target &&
            (schedule.data ? (
              <AssignmentPreview check={schedule.data} other invite />
            ) : (
              <Loading error={schedule.error} retry={schedule.retry} />
            ))}
          <Button
            disabled={!target || busy || !schedule.data}
            onClick={async () => {
              if (
                await send(
                  '/rental/booking/' + pick.number,
                  { action: 'transfer', slot: pick.slot, target: Number(target), version: pick.version },
                  { message: 'Приглашение отправлено' },
                )
              )
                set(undefined)
            }}
          >
            Предложить передачу
          </Button>
          <Button
            kind="danger"
            disabled={busy}
            onClick={async () => {
              if (
                await send(
                  '/rental/booking/' + pick.number,
                  { action: 'release', slot: pick.slot, version: pick.version },
                  { message: 'Задача возвращена в свободные' },
                )
              )
                set(undefined)
            }}
          >
            Освободить этот визит
          </Button>
          <Button kind="plain" onClick={() => set(undefined)}>
            Оставить за мной
          </Button>
        </Modal>
      )}
    </section>
  )
}

export function Desk() {
  const { b, go, send, busy } = useApp()
  const [edit, show] = useState(false)
  const [confirm, leave] = useState<number>()
  const tick = useClock(20000)
  const { data: d, error, retry } = useLoad<DeskData>('/tasks/desk', b.revision + ':' + tick)
  if (!d)
    return (
      <Screen title="Я в рубке" narrow>
        <Loading error={error} retry={retry} />
      </Screen>
    )
  const update = async (p: Partial<Presence>) => {
    await send('/tasks/desk', presence(d.version, { ...d, ...p }))
    retry()
  }
  return (
    <Screen
      title="Я в рубке"
      actions={
        <Button kind="secondary" onClick={() => go('day')}>
          <Clock3 size={18} />
          План дня
        </Button>
      }
    >
      <div className="task-desk">
        <div className="stack">
          {d.active && !edit ? (
            <section className="panel stack">
              <div className="row wrap">
                <h2>Ты в рубке до {d.until}</h2>
                <Tag tone="good">На месте</Tag>
              </div>
              <p>
                За тобой · выдач {d.remaining.filter((x) => x.action === 'issue').length}, приёмов{' '}
                {d.remaining.filter((x) => x.action !== 'issue').length}
              </p>
              {d.show ? (
                <>
                  <small>Все зарегистрированные участники видят твоё имя, статус и время ухода.</small>
                  <Chips
                    label="На доске"
                    value={d.free ? 'free' : 'busy'}
                    options={{ free: 'Свободен', busy: 'Занят' }}
                    change={(v) => !busy && update({ free: v === 'free' })}
                  />
                  {d.busyNow && (
                    <Notice>Сейчас идёт отмеченный промежуток занятости. На доске ты занят.</Notice>
                  )}
                  <Button kind="plain" disabled={busy} onClick={() => update({ show: false, free: false })}>
                    Скрыть с доски
                  </Button>
                </>
              ) : (
                <small>Отметку видят только администраторы.</small>
              )}
              <Button kind="secondary" disabled={busy} onClick={() => show(true)}>
                Изменить время и видимость
              </Button>
              <Button kind="plain" onClick={() => leave(d.version)}>
                <DoorOpen size={18} />
                Ушёл из рубки
              </Button>
            </section>
          ) : (
            <PresenceForm
              d={d}
              edit={() => show(true)}
              reload={retry}
              close={() => {
                show(false)
                retry()
              }}
            />
          )}
          <section className="panel stack tight">
            <h2>Сейчас в рубке · {d.people.length}</h2>
            <small>Список виден только администраторам.</small>
            {!d.people.length && <p>Пока никто не отметился.</p>}
            {d.people.map((p) => (
              <div className="task-person" key={p.uid}>
                <span>
                  <b>{p.name}</b>
                  <small>До {time(p.until)} мск</small>
                  {p.busy.map(([a, z]) => (
                    <small key={a}>
                      Занятость · {time(a)}–{time(z)}
                    </small>
                  ))}
                </span>
                <Tag tone={p.visible ? (p.free ? 'good' : 'attention') : 'neutral'}>
                  {!p.visible ? 'Скрыт с доски' : p.free ? 'Свободен' : 'Занят'}
                </Tag>
              </div>
            ))}
          </section>
        </div>
        <div className="stack">
          {d.active && <Claims d={d} reload={retry} />}
          <Outstanding rows={d.remaining} />
        </div>
      </div>
      {d.active && confirm === d.version && (
        <Modal title="Убрать отметку?" close={() => leave(undefined)}>
          {d.remaining.map((v) => (
            <VisitText key={v.key} v={v} />
          ))}
          <p>
            {d.remaining.length
              ? 'Незавершённые визиты останутся за тобой. После ухода их можно передать или освободить отдельно.'
              : 'Новых предложений визитов больше не будет.'}
          </p>
          <Button
            disabled={busy}
            onClick={async () => {
              if (
                await send(
                  '/tasks/desk',
                  { action: 'leave', version: confirm },
                  { message: 'Отметка снята' },
                )
              )
                leave(undefined)
              retry()
            }}
          >
            <Check size={18} />
            Подтвердить уход
          </Button>
          <Button disabled={busy} kind="plain" onClick={() => leave(undefined)}>
            Остаться
          </Button>
        </Modal>
      )}
    </Screen>
  )
}
