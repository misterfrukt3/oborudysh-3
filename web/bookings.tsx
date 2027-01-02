import { modelPhoto } from './modelPhoto'
import { accessoryLabel, accessoryReview } from './own'
import { objectLink } from './api'
import { useEffect, useMemo, useState } from 'react'
import {
  CalendarPlus,
  CalendarRange,
  Camera,
  ChevronRight,
  ClipboardCheck,
  Clock3,
  Layers3,
  MessageCircle,
  Repeat2,
  SlidersHorizontal,
} from 'lucide-react'
import {
  Button,
  Loading,
  Mascot,
  Modal,
  Notice,
  PageTitle,
  Tag,
  useApp,
  useLoad,
  date,
  fullName,
} from './ui'
import { ReadMore, TextField, useFilter } from './fields'
import {
  type Booking as BookingData,
  type Brief,
  type CartSnapshot,
  bookingOrganizations,
  cartDraft,
  caption,
  day,
  local,
  type Counters,
  type Kind,
  type Period,
  type Visit,
  type PolicyResponse,
  kinds,
  period,
  periodLength,
  titleSlot,
} from './bookingTypes'
import { BookingList, SummaryCard, visitText } from './bookingHome'
import { DraftWindow, When, initialCart, retrieve, usePlanning } from './planning'
import { SaveKit } from './gearParts'
import { type Assignment, AssignmentPreview, assignmentSlot, useQuery } from './tasksCommon'

type Booking = BookingData & { staff?: NonNullable<BookingData['staff']> & { assignment?: Assignment } }

type Result = { items: Brief[]; next: number | null }
export function Mine() {
  const { route, go, b } = useApp()
  const history = route === 'archive'
  const [q, setQ] = useFilter('mine.q', ''),
    [type, kind] = useFilter('mine.kind', ''),
    [status, mark] = useFilter('mine.status', ''),
    [after, start] = useFilter('mine.after', ''),
    [before, end] = useFilter('mine.before', '')
  const [filtering, filter] = useFilter('mine.filters', false)
  const filters = [q, type, status, after, before].filter(Boolean).length
  function resetFilters() {
    start('')
    end('')
    kind('')
    mark('')
    setQ('')
  }
  const today = caption(b.now, { weekday: 'short', day: 'numeric', month: 'long' })
  const query = { history, q, kind: type, state: status, after, before }
  const context = JSON.stringify([b.me.id, query])
  const request = context + ':' + b.revision
  // Only remember how far the user got. A return or a changed revision must recheck
  // access and walk fresh cursors, including any bookings closed in the meantime.
  const [depth, saveDepth] = useFilter<{ key: string; count: number } | null>('mine.depth', null)
  const [batch, append] = useState<{ key: string; items: Brief[]; count: number; cursor: number }>()
  const previous = batch?.key === request ? batch : undefined
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const { data, pending, error, retry } = usePlanning<Result>({
    view: 'mine',
    ...query,
    cursor: previous?.cursor,
  })
  const current = pending ? undefined : data
  const rows = useMemo(() => [...(previous?.items || []), ...(current?.items || [])], [previous, current])
  const count = (previous?.count || 0) + 1
  const desired = depth?.key === context ? depth.count : 1
  useEffect(() => {
    if (history && depth && depth.key !== context) saveDepth(null)
    if (current?.next && count < desired) append({ key: request, items: rows, count, cursor: current.next })
    else if (batch && batch.key !== request) append(undefined)
  }, [context, request, history, depth, saveDepth, current, rows, count, desired, batch])
  const labels: Record<string, string> = history
    ? { closed: 'Завершены', cancelled: 'Отменены', declined: 'Отказ', expired: 'Срок доработки истёк' }
    : {
        pending: 'На проверке',
        approved: 'Согласованы',
        correction: 'На доработке',
        issued: 'Переданы',
        returned: 'Ждут приёма',
        problem: 'Проблема',
      }
  const ordered = new Map<number, Brief>()
  const byId = new Map(rows.map((row) => [row.number, row]))
  const byLink = new Map(rows.filter((row) => row.linked).map((row) => [row.linked, row]))
  for (const item of rows) {
    if (ordered.has(item.number)) continue
    const other = item.linked ? byId.get(item.linked) : byLink.get(item.number)
    if (other && item.linked) ordered.set(other.number, other)
    ordered.set(item.number, item)
    if (other && !item.linked) ordered.set(other.number, other)
  }
  return (
    <div className="wide stack bk-mine">
      <PageTitle title="Мои брони">
        <time className="bk-today" dateTime={b.now}>
          <CalendarRange aria-hidden="true" size={15} />
          {today[0].toLocaleUpperCase('ru') + today.slice(1)}
        </time>
      </PageTitle>
      <div className="bk-tools">
        <div className="tab-strip">
          <button
            aria-pressed={!history}
            onClick={() => {
              mark('')
              go('mine', true)
            }}
          >
            Активные
          </button>
          <button
            aria-pressed={history}
            onClick={() => {
              mark('')
              go('archive', true)
            }}
          >
            История
          </button>
        </div>
        <button
          type="button"
          className="bk-filters"
          aria-label="Фильтры"
          title="Поиск и фильтры"
          aria-expanded={filtering}
          aria-controls="bk-search"
          onClick={() => filter(!filtering)}
        >
          <SlidersHorizontal aria-hidden="true" size={17} />
          <span>Фильтры</span>
          {!!filters && <strong>{filters}</strong>}
        </button>
      </div>
      <div id="bk-search" className="panel stack" hidden={!filtering}>
        {filtering && (
          <>
            <TextField
              label="Поиск по броням"
              search
              value={q}
              onChange={setQ}
              placeholder="Номер, оборудование или мероприятие"
            />
            <div className="rent-filter">
              <label className="field">
                Раздел
                <select value={type} onChange={(e) => kind(e.target.value)}>
                  <option value="">Все</option>
                  {Object.entries(kinds).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                Состояние
                <select value={status} onChange={(e) => mark(e.target.value)}>
                  <option value="">Все</option>
                  {Object.entries(labels).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                С<input type="date" value={after} onChange={(e) => start(e.target.value)} />
              </label>
              <label className="field">
                По
                <input type="date" value={before} onChange={(e) => end(e.target.value)} />
              </label>
              <button type="button" className="textlink" onClick={resetFilters}>
                Сбросить
              </button>
            </div>
          </>
        )}
      </div>
      {!error && ordered.size > 0 && (
        <BookingList rows={Array.from(ordered.values())} counts={counts} filter={context} />
      )}
      {pending || error ? (
        <Loading error={pending ? undefined : error} retry={retry} />
      ) : !ordered.size ? (
        <div className="bk-blank bk-empty">
          {filters || history ? <CalendarRange aria-hidden="true" size={26} /> : <Mascot pose="rest" />}
          <h2>
            {filters
              ? 'Нет подходящих заявок'
              : history
                ? 'Здесь пока нет завершённых броней'
                : 'Пока нет броней'}
          </h2>
          {filters ? (
            <Button kind="secondary" onClick={resetFilters}>
              Сбросить фильтры
            </Button>
          ) : (
            <Button onClick={() => go('catalog')}>Подобрать технику</Button>
          )}
        </div>
      ) : current?.next && count >= desired ? (
        <Button kind="secondary" onClick={() => saveDepth({ key: context, count: count + 1 })}>
          Показать ещё
        </Button>
      ) : null}
    </div>
  )
}

function saveEvent(row: Booking, slot: Visit, url: string) {
  const gear = row.kind === 'equipment'
  const start = slot === 'opener' ? row.start : row.end
  const end = gear ? new Date(Date.parse(start) + 15 * 60_000).toISOString() : row.end
  const what = gear ? (slot === 'opener' ? 'Получение техники' : 'Возврат техники') : kinds[row.kind]
  const event = slot === 'opener' ? 'start' : 'end'
  const key = (s: string) => new Date(s).toISOString().replace(/[-:]/g, '').slice(0, 15) + 'Z'
  const escape = (s: string) =>
    s
      .replaceAll('\\', '\\\\')
      .replace(/\r\n?|\n/g, '\\n')
      .replaceAll(',', '\\,')
      .replaceAll(';', '\\;')
  const fold = (line: string) => {
    const bytes = new TextEncoder()
    let current = 0,
      out = ''
    for (const ch of line) {
      const size = bytes.encode(ch).length
      if (current + size > 75) {
        out += '\r\n '
        current = 1
      }
      out += ch
      current += size
    }
    return out
  }
  const data = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//Media BMSTU//Rental//RU',
    'BEGIN:VEVENT',
    'UID:booking-' + row.number + '-' + event + '@media.local',
    'SEQUENCE:' + row.version,
    'DTSTAMP:' + key(new Date().toISOString()),
    'DTSTART:' + key(start),
    'DTEND:' + key(end),
    'SUMMARY:' + escape(what + ' №' + row.displayNo + ' · ' + row.title),
    'DESCRIPTION:' + escape(period({ start, end }) + ' мск'),
    'URL:' + url,
    'END:VEVENT',
    'END:VCALENDAR',
    '',
  ]
    .map(fold)
    .join('\r\n')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([data], { type: 'text/calendar;charset=utf-8' }))
  link.download = 'booking-' + row.number + '-' + event + '.ics'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
function CalendarLinks({ r }: { r: Booking }) {
  const url = objectLink('booking/' + r.number)
  return (
    <details className="rent-details">
      <summary>
        <CalendarPlus size={18} />В календарь
      </summary>
      <p>
        Запись разовая и не обновится сама. При переносе добавь новое время, при отмене удали событие
        вручную.
      </p>
      {!url ? (
        <Notice>Ссылка на бронь временно недоступна. Попробуй добавить событие позже.</Notice>
      ) : r.kind === 'equipment' ? (
        (['opener', 'receiver'] as const).map((slot) => {
          const t = slot === 'opener' ? r.start : r.end
          return (
            <Button key={slot} kind="plain" onClick={() => saveEvent(r, slot, url)}>
              {slot === 'opener' ? 'Получение техники' : 'Возврат техники'} · {date(t)}
            </Button>
          )
        })
      ) : (
        <Button kind="plain" onClick={() => saveEvent(r, 'opener', url)}>
          Добавить время съёмки
        </Button>
      )}
    </details>
  )
}
type Action = (action: string, data?: object, onOccupied?: () => void) => Promise<boolean>
function openingPassed(r: Booking) {
  return Boolean(r.issued || r.submitted)
}
function visitNames(r: Booking, slot: string) {
  if (slot === 'receiver' || openingPassed(r)) return 'Приём'
  return titleSlot(r.kind, 'opener') + (slot === 'both' ? ' и приём' : '')
}
function historyVisit(kind: Kind, slot: unknown) {
  if (slot !== 'opener' && slot !== 'receiver' && slot !== 'both') return null
  const task = slot === 'both' ? titleSlot(kind, 'opener') + ' и приём' : titleSlot(kind, slot)
  return task + (kind === 'equipment' ? ' техники' : ' студии')
}
const correctionLimit = 8 * 60 * 60 * 1000
const correctionBlocked = (r: Booking, now: string) =>
  r.kind !== 'equipment' && Date.parse(r.start) - Date.parse(now) <= correctionLimit
const correctionWarning =
  'До начала брони осталось 8 часов или меньше. Вернуть заявку на доработку уже нельзя. Свяжись с автором в чате или согласуй перенос.'
const labels: Record<string, string> = {
  decline: 'Отказать',
  cancel: 'Отменить заявку',
  cancel_staff: 'Отменить бронь',
  correct: 'Вернуть на доработку',
  propose: 'Предложить перенос',
  keep_time: 'Оставить исходное время',
  transfer: 'Передать коллеге',
  assign: 'Назначить',
  release: 'Освободить',
  approve: 'Согласовать',
  approve_take: 'Согласовать и взять',
  take: 'Взять задачу',
  confirm: 'Подтвердить новое время',
  answer_transfer: 'Принять визиты',
}
function AccessNotice({ r }: { r: Booking }) {
  if (!r.accessConflicts) return null
  return (
    <Notice tone="error">
      <strong>{r.mine ? 'Проверь свой доступ к технике' : 'Проверь доступ автора к технике'}</strong>
      {Object.entries(r.accessConflicts).map(([key, reason]) => (
        <p key={key}>
          <b>
            {r.models[key]} · {r.items[key]} шт.
          </b>{' '}
          {reason}
        </p>
      ))}
      <p>{r.next}</p>
    </Notice>
  )
}

function BookingDialog({
  r,
  action,
  act,
  close,
  slot,
  invite,
  version,
  error,
}: {
  r: Booking
  action: string
  act: Action
  close: () => void
  slot: string
  invite?: number
  version: number
  error: string
}) {
  const { busy, b } = useApp()
  const [reason, set] = useState('')
  const [teamUnavailable, setTeamUnavailable] = useState(false)
  const [target, pick] = useState('')
  const [options, change] = useState<(Period & { kind: Kind })[]>([
    { start: r.start, end: r.end, kind: r.kind },
  ])
  const staff = r.staff
  const person = action === 'assign' || action === 'transfer'
  const scheduling = person || ['take', 'approve_take', 'answer_transfer', 'confirm'].includes(action)
  const other = person && !!target && Number(target) !== b.me.id
  const proposed = useQuery<Assignment>(
    other ? { view: 'assignment', number: r.number, slot, uid: Number(target) } : null,
  )
  const check = other
    ? proposed.data
    : scheduling && (!person || target)
      ? assignmentSlot(staff?.assignment, slot)
      : undefined
  const changed = version !== r.version
  const tooLate = action === 'correct' && correctionBlocked(r, b.now)
  const closedTime = r.originalStudioClosed && ['approve', 'approve_take', 'keep_time'].includes(action)
  const noAccess = !!r.accessConflicts && ['approve', 'approve_take', 'keep_time'].includes(action)
  const winner =
    changed && r.status === 'approved' && ['approve', 'approve_take'].includes(action)
      ? staff?.history.find((event) => event.detail.approved && event.version > version)?.actor
      : null
  const pending = scheduling && !check
  const actionLabel = action === 'answer_transfer' && slot !== 'both' ? 'Принять визит' : labels[action]
  const release = action === 'release'
  const selected = (['opener', 'receiver'] as const).filter((visit) => slot === 'both' || slot === visit)
  const remaining = slot === 'opener' ? 'receiver' : 'opener'
  const firstVisit = r.kind === 'equipment' ? 'выдачу' : 'открытие'
  const scope = slot === 'both' ? 'оба визита' : slot === 'receiver' ? 'приём' : firstVisit
  const heading = release ? 'Освободить ' + scope : actionLabel
  const unchanged = () => {
    if (!r.issued && r.submitted) return 'Автор уже отправил фото студии.'
    if (r.issued) return r.kind === 'equipment' ? 'Техника уже выдана.' : 'Студия уже открыта.'
    const visit = titleSlot(r.kind, remaining)
    if (staff?.[remaining] === b.me.id) return visit + ' остаётся за тобой.'
    return r[remaining]
      ? visit + ' без изменений · ' + r[remaining]
      : visit + ' остаётся без ответственного.'
  }
  const label =
    check?.warning && action !== 'transfer' ? (other ? 'Назначить всё равно' : 'Взять всё равно') : heading
  const reasonRequired = ['propose', 'correct', 'decline', 'cancel_staff'].includes(action)
  const [err, warning] = useState('')
  const suggestions = action === 'propose'
  const { data: cfg } = useLoad<{ data: { refusals: string[] } }>(
    action === 'decline' ? '/rental/refusals' : null,
    b.revision,
  )
  const submit = async () => {
    if (reasonRequired && !reason.trim()) {
      warning('Укажи причину.')
      return
    }
    if (person && !target) {
      warning('Выбери сотрудника.')
      return
    }
    const values = {
      ...(reasonRequired ? { reason } : {}),
      ...(action === 'cancel_staff' && teamUnavailable ? { teamUnavailable: true } : {}),
      ...(suggestions ? { options } : {}),
      ...(action === 'answer_transfer'
        ? { invite, accept: true }
        : action === 'confirm'
          ? { slot, accept: true }
          : {}),
      ...(check?.warning && action !== 'transfer' ? { scheduleAck: check.signature } : {}),
      ...(person ? { target: +target, slot } : action === 'release' || action === 'take' ? { slot } : {}),
    }
    if (await act(action, values)) close()
    else proposed.retry()
  }
  const cancel = action.startsWith('cancel')
  return (
    <Modal
      title={heading + ' · ' + kinds[r.kind] + ' №' + r.displayNo + '?'}
      close={() => !busy && close()}
    >
      <b>{r.title}</b>
      {release ? (
        <>
          {selected.map((visit) => (
            <div className="subcard stack tight" key={visit}>
              <b>{titleSlot(r.kind, visit)}</b>
              <span>{date(visit === 'opener' ? r.start : r.end, true)}</span>
            </div>
          ))}
          <Notice>
            {slot === 'both' ? 'Оба визита вернутся в очередь.' : 'Визит вернётся в очередь.'}{' '}
            {r.approved ? 'Бронь и согласование сохранятся.' : 'Бронь сохранится.'}
          </Notice>
          {slot !== 'both' && <p>{unchanged()}</p>}
        </>
      ) : (
        <p>{period(r)}</p>
      )}
      {['transfer', 'answer_transfer'].includes(action) && <b>{visitNames(r, slot)}</b>}
      {action === 'keep_time' && !closedTime && (
        <Notice>
          Подтверди, что вы с автором договорились оставить это время. Предложение переноса закроется, бронь
          и назначения сохранятся.{' '}
          {r.approved ? 'Согласование останется в силе.' : 'Заявку ещё нужно согласовать.'}
        </Notice>
      )}
      {cancel && (
        <Notice>Резерв освободится.{r.links.length ? ' Связанная заявка сохранится.' : ''}</Notice>
      )}
      {action === 'cancel_staff' && (
        <>
          <small>Автор увидит причину. В отчёте эта запись попадёт в отмены.</small>
          <label className="check">
            <input
              type="checkbox"
              checked={teamUnavailable}
              onChange={(e) => setTeamUnavailable(e.target.checked)}
            />
            Команда не может провести встречу
          </label>
        </>
      )}
      {action === 'decline' && (
        <div className="chips">
          {cfg?.data.refusals.map((x) => (
            <button key={x} onClick={() => set(x)}>
              {x}
            </button>
          ))}
        </div>
      )}
      {tooLate ? (
        <Notice tone="error">{correctionWarning}</Notice>
      ) : (
        action === 'correct' && (
          <Notice>
            На исправление будет 8 часов. Затем резерв освободится.{' '}
            {r.kind === 'equipment' &&
              Date.parse(r.start) - Date.parse(b.now) < correctionLimit &&
              'До встречи осталось меньше 8 часов. Свяжись с автором или согласуй перенос.'}
          </Notice>
        )
      )}
      {suggestions && (
        <>
          {r.originalStudioClosed ? (
            <Notice tone="error">В это время студия закрыта. Предложи другое время или помещение.</Notice>
          ) : (
            <Notice>До принятия нового времени исходный резерв остаётся за автором.</Notice>
          )}
          {options.map((option, i) => {
            const patch = (patch: Partial<Period & { kind: Kind }>) =>
              change(options.map((v, k) => (k === i ? { ...v, ...patch } : v)))
            return (
              <div key={i} className="stack subcard">
                {r.kind !== 'equipment' && (
                  <label className="field">
                    Студия
                    <select value={option.kind} onChange={(e) => patch({ kind: e.target.value as Kind })}>
                      <option>626</option>
                      <option>628</option>
                    </select>
                  </label>
                )}
                <When
                  value={option.start}
                  label="Начало"
                  id={'try-start' + i}
                  set={(start) => patch({ start })}
                />
                <When value={option.end} label="Конец" id={'try-end' + i} set={(end) => patch({ end })} />
                {options.length > 1 && (
                  <button className="textlink" onClick={() => change(options.filter((_, k) => k !== i))}>
                    Убрать окно
                  </button>
                )}
              </div>
            )
          })}
          {options.length < 10 && (
            <Button
              kind="secondary"
              onClick={() => change([...options, { start: '', end: '', kind: r.kind }])}
            >
              Ещё вариант
            </Button>
          )}
        </>
      )}
      {reasonRequired && (
        <TextField
          label={action === 'correct' ? 'Что исправить' : 'Причина'}
          value={reason}
          onChange={set}
          rows={3}
          limit={400}
        />
      )}
      {person && staff && (
        <label className="field">
          Сотрудник
          <select value={target} onChange={(e) => pick(e.target.value)}>
            <option value="">Выбери</option>
            {staff.team
              .filter((x) => action === 'assign' || x.id !== b.me.id)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
          </select>
        </label>
      )}
      {check && <AssignmentPreview check={check} other={other} invite={action === 'transfer'} />}
      {other && !check && <Loading error={proposed.error} retry={proposed.retry} />}
      {noAccess ? (
        <AccessNotice r={r} />
      ) : closedTime ? (
        <Notice tone="error">
          Студия закрыта на это время. Вернись в карточку и обсуди с автором перенос.
        </Notice>
      ) : changed ? (
        <Notice tone="error">
          {winner
            ? 'Заявка уже согласована. Решение принял сотрудник «' + winner + '».'
            : 'Заявка изменилась. Вернись в карточку и проверь новое время и назначения.'}
        </Notice>
      ) : (
        (err || error) && <Notice tone="error">{err || error}</Notice>
      )}
      <Button kind="secondary" disabled={busy} onClick={close}>
        {cancel ? 'Оставить' : 'Назад'}
      </Button>
      <Button
        disabled={busy || pending || changed || closedTime || noAccess || tooLate}
        kind={cancel || action === 'decline' ? 'danger' : 'primary'}
        onClick={() => void submit()}
      >
        {label}
      </Button>
    </Modal>
  )
}

function ComposeCopy({ r, close, path }: { r: Booking; close: () => void; path: string }) {
  const { send, go, b, busy } = useApp()
  const { data: d, error, retry } = useLoad<CartSnapshot>('/rental/draft', b.revision)
  const [warning, warn] = useState('')
  const existing = cartDraft(d?.data)
  const [source] = useState(r.version)
  const [target, pin] = useState<number>()
  useEffect(() => {
    if (d && target === undefined) pin(d.version)
  }, [d?.version, target])
  const changed = source !== r.version || (target !== undefined && target !== d?.version)
  const repeat = r.kind === 'equipment'
  const preview = usePlanning(
    repeat
      ? null
      : {
          kind: 'equipment',
          view: 'cart',
          start: r.start,
          end: r.end,
          items: {},
        },
  )
  const early =
    !preview.changedRange && !preview.error && preview.data?.code === 'TOO_EARLY' ? preview.data : undefined
  const otherEvent = existing && !repeat && existing.linked !== r.number
  const localDraft = retrieve<{ preview?: boolean }>('gear-draft-' + b.me.id)
  const unsaved = localDraft && !localDraft.preview
  const write = async (keep: boolean) => {
    if (!d || changed || unsaved || busy) return
    const cart = repeat
      ? { ...initialCart(), items: r.items }
      : {
          ...initialCart(),
          ...(keep && existing
            ? otherEvent
              ? { items: existing.items, own: existing.own || [], kit: existing.kit }
              : existing
            : {}),
          title: r.title,
          org: r.org,
          start: r.start,
          end: r.end,
          linked: r.number,
        }
    const ok = await send(
      '/rental/draft',
      { version: d.version, data: cart, ...(!repeat ? { studioVersion: source } : {}) },
      { method: 'PUT', onError: (e) => warn(e.message) },
    )
    if (ok) {
      close()
      go(path)
    }
  }
  return (
    <Modal title={repeat ? 'Повторить состав?' : 'Подготовить корзину?'} close={() => !busy && close()}>
      {!d ? (
        <Loading error={error} retry={retry} />
      ) : unsaved ? (
        <>
          <Notice>В этой вкладке остались несохранённые изменения. Сначала проверь корзину.</Notice>
          <Button
            onClick={() => {
              close()
              go('gear-cart')
            }}
          >
            Открыть корзину
          </Button>
          <Button kind="plain" onClick={close}>
            Не менять
          </Button>
        </>
      ) : changed ? (
        <>
          <Notice tone="error">Заявка или корзина изменилась. Проверь данные и открой выбор заново.</Notice>
          <Button kind="secondary" onClick={close}>
            Не менять
          </Button>
        </>
      ) : !repeat && (!preview.data || preview.error || preview.changedRange) ? (
        <>
          <Loading error={preview.error} retry={preview.retry} />
          <Button kind="plain" onClick={close}>
            Не менять
          </Button>
        </>
      ) : (
        <>
          {early && <DraftWindow plan={early} choosing />}
          {existing && (
            <Notice>
              Уже есть черновик{existing.title && ' «' + existing.title + '»'}. Выбери, что с ним сделать.
              {otherEvent &&
                ' Можно оставить модели, количество и отметки «Есть своё». Данные прежней съёмки будут заменены.'}
              {otherEvent &&
                (existing.note || existing.purpose || existing.responsible) &&
                ' Комментарий, цель и отметка ответственного за медиа сбросятся.'}
            </Notice>
          )}
          <p>
            {repeat
              ? 'Скопируем только модели и количество. Условия и номера останутся в прежней заявке.'
              : early
                ? 'Перенесём из студии название, организацию и время. Изменения состава сохраняются автоматически.'
                : 'Перенесём название, организацию и время студии. Оборудование резервируется отдельно при отправке.'}
          </p>
          {!repeat && existing && (
            <Button disabled={busy} onClick={() => void write(true)}>
              Сохранить текущий состав
            </Button>
          )}
          <Button
            disabled={busy}
            kind={existing ? 'secondary' : 'primary'}
            onClick={() => void write(false)}
          >
            {existing ? 'Заменить черновик' : early ? 'Собрать черновик на 10 дней' : 'Продолжить'}
          </Button>
          <Button disabled={busy} kind="plain" onClick={close}>
            Не менять
          </Button>
          {warning && <Notice tone="error">{warning}</Notice>}
        </>
      )}
    </Modal>
  )
}

function TeamActions({
  r,
  open,
  act,
}: {
  r: Booking
  open: (action: string, slot?: string, invite?: number) => void
  act: Action
}) {
  const { b, go, busy } = useApp()
  const s = r.staff!
  const gear = r.kind === 'equipment'
  const unassigned = !s.receiver && (!s.opener || openingPassed(r))
  return (
    <div className="panel stack">
      <h2>Работа команды</h2>
      <button className="row" onClick={() => go('people/' + s.owner.id)}>
        <div>
          <b>{fullName(s.owner.profile)}</b>
          <small>
            {s.owner.label} · {bookingOrganizations(s.owner.profile).join(', ')}
          </small>
        </div>
        <ChevronRight />
      </button>
      <div className="tags">
        {s.shortNotice && <Tag>Менее 48 ч до начала</Tag>}
        {s.saturday && <Tag>Суббота</Tag>}
        {r.needs.includes('Помощь Media Tech') && <Tag>Помощь Media Tech</Tag>}
      </div>
      {s.canDecide &&
        r.status === 'pending' &&
        !r.offer &&
        !r.originalStudioClosed &&
        !r.accessConflicts && (
          <>
            <Button onClick={() => open('approve')}>Согласовать</Button>
            {unassigned && (
              <Button kind="secondary" onClick={() => open('approve_take')}>
                Согласовать и взять
              </Button>
            )}
          </>
        )}
      {s.canPropose && r.status !== 'correction' && (
        <Button kind="secondary" onClick={() => open('propose')}>
          Предложить перенос
        </Button>
      )}
      {s.canDecide &&
        r.status !== 'correction' &&
        !r.offer &&
        (correctionBlocked(r, b.now) ? (
          <Notice>{correctionWarning}</Notice>
        ) : (
          <Button kind="secondary" onClick={() => open('correct')}>
            Вернуть на доработку
          </Button>
        ))}
      {s.canDecline && (
        <Button kind="danger" onClick={() => open('decline')}>
          Отказать
        </Button>
      )}
      {s.canCancel && !r.mine && (
        <Button kind="danger" onClick={() => open('cancel_staff')}>
          Отменить бронь
        </Button>
      )}
      {!r.closed && (
        <>
          {unassigned && ['approved', 'issued', 'returned', 'problem'].includes(r.status) && (
            <Button onClick={() => open('take')}>Взять задачу</Button>
          )}
          {b.rights.senior && (
            <Button kind="secondary" onClick={() => open('assign')}>
              Назначить куратора
            </Button>
          )}
          {!openingPassed(r) && s.curator === b.me.id && (
            <div className="chips">
              <button onClick={() => open('transfer')}>Передать коллеге</button>
              <button onClick={() => open('release')}>Освободить оба визита</button>
            </div>
          )}
          {(['opener', 'receiver'] as Visit[])
            .filter((slot) => slot === 'receiver' || !openingPassed(r))
            .map((slot) => (
              <section className="subcard stack tight" key={slot}>
                <h3>
                  {titleSlot(r.kind, slot)} ·{' '}
                  {slot === 'opener' ? r.opener || 'Свободно' : r.receiver || 'Свободно'}
                </h3>
                <small>{date(slot === 'opener' ? r.start : r.end)}</small>
                {r.reconfirm.includes(slot) && (
                  <p>{s[slot] === b.me.id ? 'Подтверди время визита.' : 'Ждём подтверждения времени.'}</p>
                )}
                {s[slot] === b.me.id && r.reconfirm.includes(slot) && (
                  <div className="chips">
                    <button disabled={busy} onClick={() => open('confirm', slot)}>
                      Подтверждаю
                    </button>
                    <button disabled={busy} onClick={() => void act('confirm', { slot, accept: false })}>
                      Не могу
                    </button>
                  </div>
                )}
                <div className="chips">
                  {s[slot] === b.me.id && (
                    <>
                      <button onClick={() => open('transfer', slot)}>Передать</button>
                      <button onClick={() => open('release', slot)}>
                        Освободить {slot === 'receiver' ? 'приём' : gear ? 'выдачу' : 'открытие'}
                      </button>
                    </>
                  )}
                  {!s[slot] && ['approved', 'issued', 'returned', 'problem'].includes(r.status) && (
                    <button onClick={() => open('take', slot)}>Взять</button>
                  )}
                  {b.rights.senior && <button onClick={() => open('assign', slot)}>Назначить</button>}
                </div>
              </section>
            ))}
          {s.invitations.map((x) => (
            <div key={x.id} className="stack tight">
              <small>
                {x.sender} предлагает передачу · {visitNames(r, x.slot)}
              </small>
              {x.recipient !== b.me.id && (
                <small>
                  Кому · {s.team.find((t) => t.id === x.recipient)?.name || 'Сотрудник №' + x.recipient}
                </small>
              )}
              {x.recipient === b.me.id && (
                <div className="chips">
                  <button disabled={busy} onClick={() => open('answer_transfer', x.slot, x.id)}>
                    Принять
                  </button>
                  <button
                    disabled={busy}
                    onClick={() => void act('answer_transfer', { accept: false, invite: x.id })}
                  >
                    Отклонить
                  </button>
                </div>
              )}
            </div>
          ))}
        </>
      )}
      <details className="rent-details">
        <summary>Хронология · {s.history.length}</summary>
        {s.history.map((h) => (
          <div className="stack tight timeline-item" key={h.version}>
            <small>
              {date(h.at)} · {h.actor || 'Система'}
            </small>
            <b>{h.event}</b>
            {historyVisit(r.kind, h.detail.slot) && (
              <small>Задача · {historyVisit(r.kind, h.detail.slot)}</small>
            )}
            {typeof h.detail.target === 'number' && (
              <small>
                Кому ·{' '}
                {typeof h.detail.targetName === 'string' && h.detail.targetName
                  ? h.detail.targetName
                  : s.team.find((t) => t.id === h.detail.target)?.name || 'Сотрудник №' + h.detail.target}
              </small>
            )}
            {!gear && Array.isArray(h.detail.needs) && h.detail.needs.length > 0 && (
              <small>Что понадобится · {h.detail.needs.join(', ')}</small>
            )}
            {!gear && typeof h.detail.assistance === 'string' && h.detail.assistance && (
              <ReadMore text={'Пояснение к потребностям · ' + h.detail.assistance} />
            )}
            {h.detail.teamUnavailable === true && <small>Команда не может провести встречу</small>}
            {typeof h.detail.reason === 'string' && <ReadMore text={h.detail.reason} />}
            {Object.entries(h.detail.changes || {})
              .filter(([k]) =>
                [
                  'starts',
                  'ends',
                  'note',
                  'purpose',
                  'items',
                  'kind',
                  'status',
                  'opener',
                  'receiver',
                  'needs',
                  'assistance',
                ].includes(k),
              )
              .map(([k, vals]) => {
                const fields: Record<string, string> = {
                  starts: 'Начало',
                  ends: 'Конец',
                  note: 'Комментарий',
                  purpose: 'Цель',
                  items: 'Состав',
                  kind: 'Раздел',
                  status: 'Состояние',
                  opener: gear ? 'Выдача' : 'Открытие',
                  receiver: 'Приём',
                  needs: 'Что понадобится',
                  assistance: 'Пояснение к потребностям',
                }
                const display = (v: unknown) => {
                  if (!v) return '—'
                  if (k === 'needs' && Array.isArray(v)) return v.join(', ') || '—'
                  if (k === 'starts' || k === 'ends') return date(new Date(Number(v) * 1000).toISOString())
                  if (k === 'opener' || k === 'receiver')
                    return s.team.find((t) => t.id === v)?.name || 'Сотрудник №' + v
                  if (k === 'items')
                    return (
                      Object.entries(JSON.parse(String(v)))
                        .map(([id, q]) => (r.models[id] || 'Модель №' + id) + ' × ' + q)
                        .join(', ') || '—'
                    )
                  if (k === 'kind') return kinds[v as Kind]
                  if (k === 'status')
                    return (
                      (
                        {
                          pending: 'На проверке',
                          correction: 'Доработка',
                          approved: 'Согласована',
                          issued: 'Передано',
                          returned: 'Ожидает приёма',
                          problem: 'Расхождение',
                          declined: 'Отказ',
                          cancelled: 'Отмена',
                          closed: 'Завершена',
                          expired: 'Срок истёк',
                        } as Record<string, string>
                      )[String(v)] || 'Изменено'
                    )
                  return String(v)
                }
                if (k === 'assistance') {
                  const [before, after] = (vals as unknown[]).map(display)
                  return (
                    <div className="stack tight" key={k}>
                      <small>{fields[k]}</small>
                      <ReadMore text={'Было · ' + before} />
                      <ReadMore text={'Стало · ' + after} />
                    </div>
                  )
                }
                return (
                  <small key={k}>
                    {fields[k]} · {(vals as unknown[]).map(display).join(' → ')}
                  </small>
                )
              })}
          </div>
        ))}
      </details>
    </div>
  )
}

function OfferOption({
  r,
  option,
  index,
  policy,
  act,
}: {
  r: Booking
  option: Period & { kind: Kind }
  index: number
  policy?: PolicyResponse
  act: Action
}) {
  const { busy } = useApp()
  const [conflicts, refresh] = useState(0)
  const [choice, pick] = useState<Period>()
  const room = option.kind === 'equipment' ? null : option.kind
  const rule = room ? policy?.data[room] : null
  const needs =
    room && rule
      ? r.needs.filter((x) => rule.needs.includes(x) && !policy?.blocked[room].includes(x))
      : r.needs
  const missing = r.needs.filter((x) => !needs.includes(x))
  const request = { ...option, exclude: r.number }
  const planning = usePlanning(
    conflicts && r.mine && r.canEdit
      ? !room
        ? { ...request, view: 'cart', items: r.items }
        : rule
          ? { ...request, day: day(option.start), needs }
          : null
      : null,
    conflicts,
  )
  const occupied = () => {
    pick(undefined)
    refresh((count) => count + 1)
  }
  const plan = planning.data
  const alternatives = plan?.suggestions || []
  const checking = !!conflicts && (planning.pending || !!planning.error)
  const current = choice && alternatives.some((x) => x.start === choice.start && x.end === choice.end)
  const apply = async () => {
    if (!current || checking) return
    // A suggested free slot is the author's edit. Only a proposal made by the
    // employee can carry that employee's prior confirmation to the new time.
    const offered = r.offer?.options.findIndex(
      (x) => x.kind === option.kind && x.start === choice.start && x.end === choice.end,
    )
    const extras = room ? { needs } : {}
    if (offered !== undefined && offered >= 0)
      await act('accept_offer', { index: offered, ...extras }, occupied)
    else await act('edit', { ...choice, kind: option.kind, ...extras }, occupied)
  }
  return (
    <div className="stack tight">
      <b>
        {kinds[option.kind]} · {period(option)}
      </b>
      {rule && option.kind !== r.kind && <p>{rule.equipment}</p>}
      {!!missing.length && <p>Без опций · {missing.join(', ')}</p>}
      {r.mine && r.canEdit && (
        <>
          {conflicts > 0 && (
            <Notice>
              {plan && !plan.error && !checking
                ? 'Предложенное время снова свободно.'
                : r.originalStudioClosed
                  ? 'Это окно тоже недоступно. Выбери другое время или обсуди перенос в чате.'
                  : 'Это окно уже недоступно. Исходная бронь сохранена.'}
            </Notice>
          )}
          {checking ? (
            <Loading error={planning.error} retry={planning.retry} />
          ) : plan?.error ? (
            <>
              {plan.code !== 'OCCUPIED' && (
                <Notice tone="error">{plan.fields.start || plan.fields.end || plan.error}</Notice>
              )}
              {alternatives.length ? (
                <>
                  <b>{room ? 'Другие окна той же длительности' : 'Свободное время для всего состава'}</b>
                  {!room && (
                    <small>Длительность та же. Учтены выдача, возврат и 30 минут на подготовку.</small>
                  )}
                  {alternatives.map((x) => (
                    <Button key={x.start} kind="secondary" disabled={busy} onClick={() => pick(x)}>
                      {kinds[option.kind]} · {period(x)}
                    </Button>
                  ))}
                </>
              ) : (
                <small>
                  На ближайшие даты нет окон такой длительности. Измени заявку или напиши в чат.
                </small>
              )}
              <button className="textlink" disabled={busy} onClick={planning.retry}>
                Обновить варианты
              </button>
            </>
          ) : (
            <Button
              disabled={busy || !!r.accessConflicts || (!!room && !rule)}
              onClick={() => void act('accept_offer', { index, ...(room ? { needs } : {}) }, occupied)}
            >
              Принять время
            </Button>
          )}
          {choice && (
            <Modal title="Изменить время брони?" close={() => !busy && pick(undefined)}>
              <small>
                Сейчас · {kinds[r.kind]} · {period(r)}
              </small>
              <b>
                {kinds[option.kind]} · {period(choice)}
              </b>
              {!!missing.length && <p>Без опций · {missing.join(', ')}</p>}
              <Notice>
                После переноса потребуется согласование.{' '}
                {r.originalStudioClosed
                  ? 'Исходное время недоступно.'
                  : 'До сохранения за тобой остаётся исходная бронь.'}
                {!!r.links.length &&
                  (room
                    ? ' Проверь сроки связанной техники отдельно.'
                    : ' Проверь время связанной студии отдельно.')}
              </Notice>
              {!checking && !current && (
                <Notice tone="error">Это окно уже недоступно. Выбери другое.</Notice>
              )}
              <Button kind="secondary" disabled={busy} onClick={() => pick(undefined)}>
                Назад
              </Button>
              <Button disabled={busy || checking || !current} onClick={() => void apply()}>
                Отправить на согласование
              </Button>
            </Modal>
          )}
        </>
      )}
    </div>
  )
}

function BookingContents({ r }: { r: Booking }) {
  const gear = r.kind === 'equipment'
  const items = Object.entries(r.items)
  const finished = r.status === 'closed' && r.movements.length > 0
  function item([key, count]: [string, number]) {
    const model = r.mine && r.modelInfo?.[key]
    return (
      <div key={key} className={r.mine ? 'bk-model' : 'row'}>
        {r.mine && (
          <span className="bk-thumb">
            {model && model.photo ? (
              <img alt="" src={modelPhoto({ name: r.models[key], photo: model.photo })} />
            ) : (
              <Camera size={22} aria-hidden="true" />
            )}
          </span>
        )}
        <div>
          <b>{r.models[key] || 'Модель №' + key}</b>
          {model && model.category && <small>{model.category}</small>}
          {r.accessConflicts?.[key] && <small>Нет допуска</small>}
        </div>
        <Tag>{count} шт.</Tag>
      </div>
    )
  }
  const fold = r.mine && items.length > 4
  return (
    <section className={r.mine ? 'bk-contents' : 'stack'}>
      <h2>
        {!gear
          ? 'Подготовка студии'
          : finished
            ? 'Итоговый состав'
            : r.issued
              ? 'Сейчас на руках'
              : r.mine
                ? 'Состав заявки'
                : 'Состав'}
      </h2>
      {gear ? (
        <>
          {finished && r.movements.some((m) => m.exchanged) && (
            <small>Здесь учтены замены. Все номера сохранены в разделе «Выдача и возврат».</small>
          )}
          {r.issued && !items.length && <p>Все вещи приняты.</p>}
          {!finished && !r.issued && !!r.ownReview?.length && (
            <Notice>
              {accessoryReview(r.ownReview, r.own)}{' '}
              {r.mine && r.canEdit
                ? 'При изменении состава отметь её в разделе «Совместимость».'
                : 'Уточни это в чате брони.'}
            </Notice>
          )}
          {r.own?.map((mark) => (
            <small key={mark}>{accessoryLabel(mark, r.models)}</small>
          ))}
          {(fold ? items.slice(0, 3) : items).map(item)}
          {fold && (
            <details>
              <summary>
                Остальной состав · {items.length - 3}
                <ChevronRight size={16} aria-hidden="true" />
              </summary>
              {items.slice(3).map(item)}
            </details>
          )}
        </>
      ) : (
        <>
          <div className="tags">
            {r.needs.length ? (
              r.needs.map((x) => <Tag key={x}>{x}</Tag>)
            ) : (
              <p>Без дополнительных пожеланий</p>
            )}
          </div>
          {r.assistance && <ReadMore text={r.assistance} />}
        </>
      )}
    </section>
  )
}

export default function BookingCard({ id }: { id: number }) {
  const { b, busy, go, send, toast } = useApp()
  // The cutoffs for editing and returning a studio booking can pass without a write.
  const info = useLoad<Booking>('/rental/booking/' + id, b.revision + ':' + local(b.now))
  const rules = useLoad<PolicyResponse>('/rental/policy', b.revision)
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const [dialog, show] = useState<{ action: string; slot: string; version: number; invite?: number }>()
  const [copy, setCopy] = useState(''),
    [kit, setKit] = useState(false),
    [error, warn] = useState('')
  const r = info.data
  if (!r)
    return (
      <div className="wide stack rent-page">
        <PageTitle title="Заявка" back share={null} />
        <Loading error={info.error} retry={info.retry} />
      </div>
    )
  const gear = r.kind === 'equipment'
  const open = (action: string, slot = 'both', invite?: number) => {
    if (slot === 'both' && openingPassed(r)) slot = 'receiver'
    show({ action, slot, version: r.version, invite })
    warn('')
  }
  const act: Action = async (action, opts = {}, onOccupied) => {
    const result = await send(
      '/rental/booking/' + id,
      { action, version: dialog?.version ?? r.version, ...opts },
      {
        onError: (e) => {
          const hoursChanged = e.code === 'FIELDS' && (e.fields.start || e.fields.end)
          const shortage = gear && ['STOCK_SHORTAGE', 'STOCK_DENIED', 'SCHEDULE'].includes(e.code)
          if (onOccupied && (e.code === 'OCCUPIED' || hoursChanged || shortage)) {
            warn('')
            onOccupied()
          } else {
            warn(Object.values(e.fields)[0] || e.message)
            toast(e.message)
          }
          info.retry()
        },
      },
    )
    if (result) {
      warn('')
      info.retry()
      return true
    }
    return false
  }
  const reference = kinds[r.kind] + ' №' + r.displayNo
  const unavailable = r.originalStudioClosed && r.status !== 'correction'
  const statusText = unavailable ? 'Студия закрыта' : r.label
  const waiting = statusText === 'Ожидает согласования'
  const caution = r.action || r.status === 'correction' || r.reconfirm.length > 0
  const problem = r.originalStudioClosed || r.urgent || r.status === 'problem'
  const label = (
    <Tag
      tone={unavailable ? 'negative' : r.status === 'approved' || r.status === 'closed' ? 'good' : 'accent'}
    >
      {statusText}
    </Tag>
  )
  const actions = (
    <>
      {r.accessConflicts ? null : r.mine ? (
        <div
          className={
            'bk-guidance' +
            (problem
              ? ' bk-alert'
              : caution
                ? ' bk-attention'
                : r.approved && !r.closed
                  ? ' bk-approved'
                  : '')
          }
          role="status"
        >
          <h3>
            {waiting
              ? r.label
              : problem && r.status === 'issued'
                ? gear
                  ? 'Возврат просрочен'
                  : 'Сдача просрочена'
                : r.closed
                  ? 'Итог'
                  : 'Что дальше'}
          </h3>
          <p>{r.next}</p>
        </div>
      ) : (
        <Notice tone={r.originalStudioClosed ? 'error' : r.approved ? 'success' : 'info'}>{r.next}</Notice>
      )}
      {r.reason && !r.closed && <ReadMore text={r.reason} />}
      {r.approved && (
        <small>
          {unavailable ? 'Ранее согласована' : 'Согласована'} {date(r.approved)}
        </small>
      )}
      {!r.closed &&
        (['opener', 'receiver'] as const).map((slot) => {
          const contact = slot === 'opener' ? r.opening : r.receiving
          return (
            <div key={slot} className="visit-contact">
              <span>{titleSlot(r.kind, slot)}</span>
              <div>
                <b>{visitText(r, slot, contact?.name || null)}</b>
                {!!contact?.username && <small>@{contact.username}</small>}
              </div>
            </div>
          )
        })}
      {!r.mine && r.note && (
        <>
          <b>Комментарий</b>
          <ReadMore text={r.note} />
        </>
      )}
      {r.responsible && <Tag>Ответственный за медиа</Tag>}
      {r.offer && (
        <div className="subcard stack">
          <h3>Предложен перенос</h3>
          <ReadMore text={r.offer.reason} />
          {!gear && rules.error && <Loading error={rules.error} retry={rules.retry} />}
          {r.offer.options.map((o, i) => (
            <OfferOption
              key={r.number + '-' + r.version + '-' + i}
              r={r}
              option={o}
              index={i}
              policy={rules.data}
              act={act}
            />
          ))}
          {r.staff?.canKeepTime && !r.accessConflicts && (
            <>
              <small>Если договорились с автором, закрой предложение переноса. Бронь сохранится.</small>
              <Button kind="secondary" disabled={busy} onClick={() => open('keep_time')}>
                Оставить исходное время
              </Button>
            </>
          )}
        </div>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {r.canEdit && (
        <Button kind="secondary" arrow onClick={() => go('amend/' + id)}>
          {r.status === 'correction' ? 'Исправить заявку' : 'Изменить заявку'}
        </Button>
      )}
      {!r.closed &&
        (!r.originalStudioClosed || r.canReturn) &&
        !(r.offer && gear && r.status === 'approved') &&
        ['issued', 'approved', 'returned', 'problem'].includes(r.status) && (
          <Button arrow onClick={() => go('work/' + id)}>
            <ClipboardCheck size={18} />
            {r.staff
              ? gear && r.status === 'approved'
                ? r.accessConflicts
                  ? 'Проверить состав и замену'
                  : 'Собрать комплект и выдать'
                : 'Выдача и приём'
              : r.canReturn
                ? gear
                  ? 'Вернуть оборудование'
                  : 'Сдать студию'
                : 'Передача и возврат'}
          </Button>
        )}
      <Button kind="secondary" onClick={() => go('chat/' + id)}>
        <MessageCircle size={18} />
        Чат заявки {counts?.bookings?.[r.number] ? '· ' + counts.bookings[r.number] : ''}
      </Button>
      {r.approved && !r.closed && !r.originalStudioClosed && <CalendarLinks r={r} />}
      {r.approved && r.originalStudioClosed && (
        <small>Если добавлял съёмку в календарь, старая запись не обновится сама.</small>
      )}
      {r.status === 'cancelled' && (
        <Notice>Если добавлял бронь в календарь, удали сохранённую запись вручную.</Notice>
      )}
      {r.status === 'cancelled' &&
        r.links
          .filter((linked) => linked.canCancel)
          .map((linked) => (
            <div key={linked.number} className="subcard stack">
              <b>
                {kinds[linked.kind]} №{linked.displayNo} остаётся в силе
              </b>
              <small>{period(linked)}</small>
              <p>Отменить и эту бронь? Открой её и подтверди отмену отдельно.</p>
              <Button kind="secondary" arrow onClick={() => go('booking/' + linked.number)}>
                Открыть для отмены №{linked.displayNo}
              </Button>
            </div>
          ))}
      {r.canCancel && (
        <Button kind="danger" onClick={() => open('cancel')}>
          Отменить заявку
        </Button>
      )}
    </>
  )
  return (
    <div
      className={'wide stack rent-page' + (r.mine ? ' bk-detail' : '')}
      data-step={`booking-${r.status}-${r.version}`}
    >
      <PageTitle title={r.mine ? 'Моя бронь' : reference} back share={'booking/' + id}>
        {!r.mine && label}
      </PageTitle>
      <div className="cols">
        <div className="stack">
          <div className="panel stack bk-overview-panel">
            {r.mine && (
              <div className="row bk-detail-head">
                <h2>{reference}</h2>
                <Tag
                  tone={
                    problem
                      ? 'negative'
                      : caution
                        ? 'attention'
                        : waiting
                          ? 'plain'
                          : r.status === 'approved' || r.status === 'closed'
                            ? 'good'
                            : 'accent'
                  }
                >
                  {waiting ? 'На проверке' : statusText}
                </Tag>
              </div>
            )}
            <div className="bk-detail-title">
              <h2>{r.title}</h2>
              <small>
                {r.org}
                {!r.mine && r.purpose ? ' · ' + r.purpose : ''}
              </small>
            </div>
            <div className="time-box">
              {r.mine ? <CalendarRange size={20} aria-hidden="true" /> : <Clock3 size={22} />}
              <div>
                <b>
                  {period(r)}
                  {r.mine && ' мск'}
                </b>
                <small>Москва · {periodLength(r)}</small>
              </div>
            </div>
            <AccessNotice r={r} />
            {r.mine ? (
              <>
                {r.purpose && <small className="bk-purpose">Цель съёмки · {r.purpose}</small>}
                <BookingContents r={r} />
                {r.note && (
                  <div className="bk-comment">
                    <small>Комментарий</small>
                    <ReadMore text={r.note} />
                  </div>
                )}
              </>
            ) : (
              actions
            )}
          </div>
          {!r.mine && r.staff && <TeamActions r={r} open={open} act={act} />}
        </div>
        <div className="stack">
          {r.mine && <div className="panel stack bk-actions">{actions}</div>}
          {r.mine && r.staff && <TeamActions r={r} open={open} act={act} />}
          <div className="panel stack bk-followup">
            {!r.mine && <BookingContents r={r} />}
            {gear ? (
              <>
                {r.mine && Object.keys(r.items).length > 0 && (
                  <>
                    <Button kind="secondary" onClick={() => setKit(true)}>
                      <Layers3 size={18} />
                      Сохранить как набор
                    </Button>
                    {r.closed && (
                      <Button onClick={() => setCopy('gear-cart')}>
                        <Repeat2 size={18} />
                        Повторить состав
                      </Button>
                    )}
                  </>
                )}
              </>
            ) : (
              <>
                {r.mine && !r.closed && (
                  <>
                    <Button onClick={() => setCopy('catalog')}>
                      <Camera size={19} />
                      Подобрать оборудование
                    </Button>
                    <Button kind="secondary" onClick={() => setCopy('kits')}>
                      Готовые наборы
                    </Button>
                  </>
                )}
                {r.actualOpener && (
                  <p>
                    Открытие · {r.issued && date(r.issued) + ' · '}
                    {r.actualOpener}
                  </p>
                )}
                {r.actualReceiver && (
                  <p>
                    Приём · {r.actualReceived && date(r.actualReceived) + ' · '}
                    {r.actualReceiver}
                  </p>
                )}
              </>
            )}
            {!!r.movements.length && <h2>Выдача и возврат</h2>}
            {r.movements.map((m, i) => (
              <div className="subcard" key={i}>
                <b>
                  {m.model}
                  {m.number ? ' №' + m.number : ''}
                </b>
                {m.exchanged && <Tag>Заменено</Tag>}
                <small>
                  Выдача · {date(m.issued)} · {m.issuer}
                </small>
                <small>
                  {m.received ? 'Приём · ' + date(m.received) + ' · ' + m.receiver : 'На руках'}
                </small>
              </div>
            ))}
            {r.submitted && <p>Сдача заявлена {date(r.submitted)}</p>}
            {r.closed && <p>Закрыта {date(r.closed)}</p>}
          </div>
          {r.links.length > 0 && (
            <div className="panel stack">
              <h2>Та же съёмка</h2>
              <small>У каждой заявки своё решение. Перенос или отмена не меняют вторую бронь.</small>
              {r.links.map((x) => (
                <SummaryCard key={x.number} row={x} />
              ))}
            </div>
          )}
          <Button kind="plain" onClick={() => go('ask/' + r.number)}>
            Вопрос по заявке
          </Button>
        </div>
      </div>
      {kit && <SaveKit items={r.items} close={() => setKit(false)} />}
      {copy && <ComposeCopy r={r} close={() => setCopy('')} path={copy} />}
      {dialog && (
        <BookingDialog
          r={r}
          action={dialog.action}
          slot={dialog.slot}
          invite={dialog.invite}
          version={dialog.version}
          error={error}
          act={act}
          close={() => show(undefined)}
        />
      )}
    </div>
  )
}
