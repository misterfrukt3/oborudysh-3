import { useState } from 'react'
import { ArrowRight, CalendarClock, CalendarDays, Clock3, Sun, Moon, TriangleAlert } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, PageTitle, Tag, useApp, useLoad } from './ui'
import { asError, command } from './api'

type Moment = { key: string; label: string; at: string }
type Clock = {
  version: number
  wall: string
  now: string
  offset: number
  resettable: boolean
  times: Moment[]
  events: { kind: string; status: string; at: string }[]
}
const labels: Record<string, string> = {
  channel: 'Общая сводка',
  personal: 'Личная сводка',
  test: 'Пример',
  notification: 'Напоминание',
  waiting: 'В очереди',
  sent: 'Отправлено',
  empty: 'Нет событий',
  done: 'Готово',
  expired: 'Срок истёк',
  partial: 'Доставлена часть',
  skipped: 'Пропущено',
  cancelled: 'Отменено',
  retry: 'Повтор',
  failed: 'Ошибка',
}
export default function Training() {
  const { b, go, send, busy, openRoles, switchRole } = useApp()
  const { data: d, error, retry } = useLoad<Clock>('/training', b.revision)
  const [confirm, ask] = useState(false)
  const [saving, set] = useState(false)
  const [message, warn] = useState('')
  const [pick, choose] = useState<Moment>()
  const [visit, setVisit] = useState<string>()
  if (!d) return <Loading error={error} retry={retry} />
  const general = d.times.filter((t) => !/-\d+$/.test(t.key))
  const visits = d.times.filter((t) => /-\d+$/.test(t.key))
  async function next(time: Moment, version: number) {
    const result = await send(
      '/training/advance',
      { target: time.key, version },
      { message: 'Учебные часы переведены' },
    )
    if (result) {
      choose(undefined)
      // Stay in the same room and open the exact visit, even when two
      // resources display the same number on their cards.
      setVisit(/^(?:start|return|late)-([1-9]\d*)$/.exec(time.key)?.[1])
      retry()
    }
  }
  async function reset(version: number) {
    if (saving) return
    set(true)
    warn('')
    try {
      await command('/training/reset', { confirm: true, version })
      if (b.phoneRole) await switchRole('senior', 'training')
      else location.replace('/')
    } catch (e) {
      warn(asError(e).message)
      set(false)
    }
  }
  const step = (t: Moment) => {
    const Icon =
      t.key === 'hour'
        ? Clock3
        : t.key === 'tomorrow'
          ? CalendarDays
          : t.key.includes('evening')
            ? Moon
            : t.key.includes('morning')
              ? Sun
              : CalendarClock
    return (
      <button type="button" className="tile" key={t.key} disabled={busy} onClick={() => choose(t)}>
        <span className="glyph">
          <Icon />
        </span>
        <span>
          <b>{t.label}</b>
          <small>{date(t.at, true)}</small>
        </span>
        <ArrowRight size={17} />
      </button>
    )
  }
  return (
    <div className="wide stack">
      <PageTitle title="Учебные часы" back>
        <Tag>Тестовая версия</Tag>
      </PageTitle>
      {b.phoneRole && visit && (
        <Button arrow onClick={() => go('booking/' + visit)}>
          Открыть бронь по этому визиту
        </Button>
      )}
      <div className="cols">
        <div className="stack">
          <div className="panel stack">
            <h2>{date(d.now, true)}</h2>
            <p>
              Меняется время для всех тестовых ролей этой базы. Сразу сработают запланированные проверки.
              Вход и копирование останутся на реальном времени.
            </p>
            <small>Часы компьютера · {date(d.wall, true)}</small>
            {general.map(step)}
          </div>
          <div className="panel stack">
            <h2>Встречи и сроки</h2>
            {visits.map(step)}
            {!visits.length && (
              <p>Здесь появятся выдачи, открытия, возвраты и просрочки после согласования заявки.</p>
            )}
            <Button kind="secondary" onClick={() => go('orders')} arrow>
              Все заявки
            </Button>
          </div>
        </div>
        <div className="stack">
          <div className="panel stack">
            <h2>Что сработало</h2>
            {d.events.map((v, i) => (
              <div className="subcard stack tight" key={i}>
                <b>{labels[v.kind] || 'Уведомление'}</b>
                <small>
                  {date(v.at, true)} · {labels[v.status] || 'В обработке'}
                </small>
              </div>
            ))}
            {!d.events.length && (
              <p>
                После перехода к сводке проверь её в журнале. На пустой день выпуск зависит от настроек
                сотрудника.
              </p>
            )}
            <Button onClick={() => go('deliveries')}>Журнал доставки</Button>
            <Button kind="secondary" onClick={() => go('digest')}>
              Личная сводка
            </Button>
            <Button kind="secondary" onClick={() => go('inbox')}>
              Мои уведомления
            </Button>
          </div>
          <div className="panel stack">
            <h2>Тестовые роли</h2>
            {b.phoneRole ? (
              <Button kind="secondary" onClick={openRoles}>
                Сменить учебную роль
              </Button>
            ) : (
              <>
                <p>Открой вторую роль в отдельной вкладке и следи за решениями с обеих сторон.</p>
                <a className="button secondary" href="/" target="_blank" rel="noopener noreferrer">
                  Открыть выбор роли
                </a>
              </>
            )}
            {d.resettable && (
              <Button
                kind="plain"
                onClick={() => {
                  warn('')
                  ask(true)
                }}
              >
                Восстановить исходные данные
              </Button>
            )}
          </div>
        </div>
      </div>
      {pick && (
        <Modal title="Перевести часы?" close={() => !busy && choose(undefined)}>
          <div className="stack">
            <b>
              {pick.label} · {date(pick.at, true)}
            </b>
            <p>
              Учебные заявки, сроки и напоминания перейдут на новое время. Для возврата к реальным часам
              понадобится новый учебный сценарий.
            </p>
            <Button disabled={busy} onClick={() => void next(pick, d.version)}>
              Перевести часы
            </Button>
            <Button disabled={busy} kind="plain" onClick={() => choose(undefined)}>
              Отмена
            </Button>
          </div>
        </Modal>
      )}
      {confirm && (
        <Modal title="Начать заново?" close={() => !saving && ask(false)}>
          <div className="stack">
            <TriangleAlert />
            <p>
              Все учебные анкеты, брони, настройки и переписки этой базы будут заменены исходными. Все
              открытые учебные сеансы завершатся. Перед заменой сервер проверит резервную копию.
            </p>
            {message && <Notice tone="error">{message}</Notice>}
            <Button disabled={saving} kind="secondary" onClick={() => ask(false)}>
              Оставить данные
            </Button>
            <Button disabled={saving} kind="danger" onClick={() => void reset(d.version)}>
              Начать новый сценарий
            </Button>
          </div>
        </Modal>
      )}
    </div>
  )
}
