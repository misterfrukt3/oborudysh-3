import { RefreshDirectory } from './RefreshDirectory'
import { LevelChanges, type LevelPreview } from './peopleImpact'
import { Responsibilities, TransferPlan, type Selection } from './handoff'
import { useFilter } from './fields'
import { useEffect, useRef, useState } from 'react'
import { ChevronRight, Search, SlidersHorizontal, Users } from 'lucide-react'
import { useClock, useQuery } from './tasksCommon'
import { SectionNav } from './sectionNav'
import './directory227.css'
import type { Audit, Diff, Errors, Matches, Person, Restriction, Staff } from './types'
import { attrs, Choices, Field, Radio } from './forms'
import {
  affiliations,
  Avatar,
  Button,
  date,
  DiffRows,
  display,
  Facts,
  focusField,
  fullName,
  labels,
  levelName,
  unitName,
  Loading,
  Modal,
  Notice,
  PageTitle,
  ObjectLink,
  scopes,
  staffName,
  Submit,
  Tag,
  useApp,
  useLoad,
} from './ui'

const actions: Record<string, string> = {
  rights: 'Изменить административные права',
  restrict: 'Ограничить доступ',
  lift: 'Снять ограничение',
  level: 'Изменить уровень',
  bind: 'Привязать запись',
  manual: 'Подтвердить вручную',
  archive: 'В архив',
  delete: 'Удалить профиль',
  restore: 'Восстановить',
}
const terms: Record<number, string> = { 24: '24 часа', 72: '3 дня', 168: 'Неделя', 720: '30 дней' }
const staffLabel = (staff: Staff, mediaTech: boolean) =>
  staffName[staff] + (staff !== 'none' && mediaTech ? ' Media Tech' : '')
const grants = (d: Record<string, unknown>) =>
  [d.head ? 'Глава' : '', d.staff && d.staff !== 'none' ? staffLabel(d.staff as Staff, !!d.mediaTech) : '']
    .filter(Boolean)
    .join(' · ') || 'Без дополнительных прав'
const types: Record<string, string> = {
  contacts: 'Контакты',
  fallback: 'Резервная связь',
  levels: 'Уровни',
  departments: 'Отделы',
  organizations: 'Организации',
  faculties: 'Факультеты ССФ',
  squads: 'Отряды ССО',
  disabledOrgs: 'Регистрация',
  terms: 'Сроки',
  restrictionReasons: 'Ограничения',
  reminderText: 'Текст напоминания',
  reminderMinutes: 'Частота напоминаний',
  sync: 'Сверка',
  modes: 'Режимы работы',
  help: 'Помощь',
  reasons: 'Шаблоны',
  requireNote: 'Поля анкеты',
  first: 'Имя',
  last: 'Фамилия',
  middle: 'Отчество',
  unit: 'Отделы',
  org: 'Организации',
  faculty: 'Факультет',
  squad: 'Отряд',
  level: 'Уровень',
  note: 'Комментарий',
}
export function Log({ items }: { items: Audit[] }) {
  return (
    <details className="question">
      <summary>
        История изменений
        <ChevronRight size={18} />
      </summary>
      {!items.length && <p>История пока пуста</p>}
      {items.map(({ at, event, actor, detail: d }, i) => (
        <div className="log" key={i}>
          <b>{event}</b>
          <small>
            {date(at, true)} · {actor}
          </small>
          {d.number != null && <p>Анкета №{display(d.number)}</p>}
          {!!d.document && (
            <p>
              {display(d.document)} · редакция {display(d.version)}
            </p>
          )}
          {!!d.reason && <p>{display(d.reason)}</p>}
          {!!d.scope && (
            <p>
              {scopes[String(d.scope)]} · {d.until ? date(String(d.until), true) : 'Без срока'}
            </p>
          )}
          {!!d.before && (
            <p>
              {typeof d.before === 'object'
                ? grants(d.before as Record<string, unknown>)
                : display(d.before)}{' '}
              →{' '}
              {typeof d.after === 'object' ? grants(d.after as Record<string, unknown>) : display(d.after)}
            </p>
          )}
          {Array.isArray(d.fields) && d.fields.length > 0 && (
            <p>{d.fields.map((k) => types[k] || k).join(', ')}</p>
          )}
          {!!d.diff && <DiffRows diff={d.diff as Diff} />}
        </div>
      ))}
    </details>
  )
}

type Card = Person & { canDelete?: boolean; hasTelegramPhoto?: boolean; loadingPhoto?: boolean }
type Mode = { name: string; restriction?: Restriction; token?: string }
function Manage({ person: u, mode, close }: { person: Card; mode: Mode; close: () => void }) {
  const { b, send, busy } = useApp()
  const action = mode.name
  const [staff, setStaff] = useState(u.staff),
    [head, setHead] = useState(u.head)
  const [level, setLevel] = useState('')
  const [impact, setImpact] = useState<LevelPreview>()
  const [kind, setKind] = useState('')
  const [confirm, setConfirm] = useState(false)
  const reviewing = action === 'level' && !impact
  const deleting = action === 'delete'
  const [reason, setReason] = useState(''),
    [errs, setErrors] = useState<Errors>({})
  const [sel, setSel] = useState<string[]>(mode.restriction ? [mode.restriction.scope] : [])
  const [term, setTerm] = useState(''),
    [when, setWhen] = useState('')
  const [version] = useState(u.version)
  const [stamp] = useState(u.impact.version)
  const [selection, setSelection] = useState<Selection>({ urgent: false, targets: {}, cancel: [] })
  const personal = ['restrict', 'archive'].includes(action)
  const release =
    u.staff !== 'none' &&
    (action === 'archive' ||
      (action === 'rights' && staff === 'none') ||
      (action === 'restrict' && sel.includes('account')))
  const partial = u.staff === 'senior' && action === 'rights' && staff === 'admin'
  const urgent = selection.urgent && (release || partial)
  const waitingForPhoto = action === 'rights' && u.loadingPhoto && !urgent
  const changed =
    version !== u.version ||
    (deleting && !u.canDelete) ||
    (action === 'manual' && mode.token !== u.sync?.manualToken) ||
    ((release || partial || personal) &&
      stamp !== u.impact.version &&
      !(urgent && !selection.cancel.length))
  const title = mode.restriction && action === 'restrict' ? 'Изменить ограничение' : actions[action]
  const showError = (e: Errors) => {
    setErrors(e)
    focusField(Object.keys(e)[0])
  }
  const expiry =
    term === 'when'
      ? when
        ? Date.parse(when + ':00+03:00')
        : NaN
      : term === 'none'
        ? null
        : Date.parse(b.now) + Number(term) * 3600000
  const submit = () => {
    const errors: Errors = {}
    if (busy || changed || waitingForPhoto) return
    if (reviewing && level) {
      setErrors({})
      void send(
        '/people/' + u.id + '/actions',
        { action: 'level_preview', level, version },
        {
          onError: (e) => showError(Object.keys(e.fields).length ? e.fields : { general: e.message }),
        },
      ).then((reply) => {
        if (reply && 'preview' in reply) setImpact(reply.preview as LevelPreview)
      })
      return
    }
    if (deleting && (!kind || !confirm)) return
    if (!reviewing && !reason.trim()) errors.reason = 'Укажи основание действия'
    if (action === 'restrict') {
      if (!sel.length) errors.scopes = 'Выбери область ограничения'
      if (!term || (expiry !== null && (!Number.isFinite(expiry) || expiry <= Date.parse(b.now))))
        errors.until = 'Укажи будущую дату и время по Москве'
    }
    if (action === 'level' && !level) errors.level = 'Выбери уровень'
    if (Object.keys(errors).length) {
      showError(errors)
      return
    }
    const data = {
      action,
      version,
      reason,
      ...(personal ? { cancel: selection.cancel } : {}),
      ...(personal || release || partial
        ? {
            plan: {
              version: stamp,
              urgent,
              targets: release
                ? selection.targets
                : partial
                  ? Object.fromEntries(
                      Object.entries(selection.targets).filter(([k]) =>
                        u.impact.jobs.some((j) => j.key === k && j.private),
                      ),
                    )
                  : {},
            },
          }
        : {}),
      ...(action === 'rights' ? { staff, head } : {}),
      ...(action === 'restrict'
        ? {
            scopes: sel,
            until: expiry === null ? null : new Date(expiry).toISOString(),
            replace: mode.restriction?.id,
          }
        : {}),
      ...(action === 'lift' ? { restriction: mode.restriction?.id } : {}),
      ...(action === 'level' ? { level, token: impact?.token } : {}),
      ...(deleting ? { kind: kind === 'Ошибка регистрации' ? 'mistake' : 'test', confirm } : {}),
      ...(action === 'bind' || action === 'manual' ? { token: mode.token } : {}),
    }
    void send('/people/' + u.id + '/actions', data, {
      message: deleting ? 'Профиль удалён' : 'Изменения сохранены',
      then: deleting ? 'people' : undefined,
      onError: (e) => {
        if (e.status === 409) setImpact(undefined)
        showError(Object.keys(e.fields).length ? e.fields : { general: e.message })
      },
    }).then((r) => {
      if (r) close()
    })
  }
  return (
    <Modal
      title={title}
      close={() => {
        if (!busy) close()
      }}
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        {u.profile ? (
          <Facts data={u.profile} username={u.username} label={u.label} photo={u.photo} />
        ) : (
          <b>@{u.username}</b>
        )}
        {changed && (
          <Notice tone="error">Карточка изменилась. Закрой окно и проверь актуальные данные.</Notice>
        )}
        {action === 'rights' && (
          <>
            {waitingForPhoto && <small role="status">Загружаем фото участника…</small>}
            <label className="field">
              Полномочия
              <select
                value={staff}
                onChange={(e) => {
                  setStaff(e.target.value as Staff)
                  if (selection.urgent) setSelection({ ...selection, urgent: false })
                }}
              >
                {Object.entries(staffName).map(([v, n]) => (
                  <option key={v} value={v}>
                    {v === 'none' ? 'Без административных прав' : n}
                  </option>
                ))}
              </select>
            </label>
            <label className="check">
              <input type="checkbox" checked={head} onChange={(e) => setHead(e.target.checked)} />
              Глава
            </label>
            <div className="subcard">
              <b>После изменения</b>
              <p>{grants({ staff, head, mediaTech: staff !== 'none' })}</p>
              <p>
                {staff !== 'none'
                  ? 'Доступна вся техника.'
                  : head
                    ? 'Доступна специальная техника.'
                    : 'Техника доступна по уровню участника.'}{' '}
                Ограничения сохраняются.
              </p>
            </div>
          </>
        )}
        {action === 'level' && (
          <>
            <Field
              name="level"
              title="Новый личный уровень"
              hint={'Сейчас · ' + levelName(u.profile?.level || '')}
              group
              errors={errs}
            >
              <fieldset disabled={busy} className="level-options">
                <Radio
                  items={b.config.levels.filter((v) => v !== u.profile?.level)}
                  value={level}
                  name="level"
                  onChange={(v) => {
                    setImpact(undefined)
                    setErrors({})
                    setLevel(v)
                  }}
                />
              </fieldset>
            </Field>
            {impact && <LevelChanges preview={impact} />}
          </>
        )}
        {deleting && (
          <>
            <Notice tone="error">
              Удаление необратимо. Анкета, черновики и согласия исчезнут, все сеансы завершатся. При
              следующем входе потребуется новая регистрация. Если участник просто выбыл, перенеси его в
              архив.
            </Notice>
            <Field name="kind" title="Почему удаляем" group errors={errs}>
              <Radio
                name="kind"
                value={kind}
                items={['Ошибка регистрации', 'Тестовый профиль']}
                onChange={(value) => {
                  setKind(value)
                  setConfirm(false)
                }}
              />
            </Field>
          </>
        )}
        {action === 'restrict' && (
          <>
            <Field name="scopes" errors={errs} group title="Область ограничения">
              <Choices
                items={Object.values(scopes)}
                value={sel.map((k) => scopes[k])}
                onChange={(items) => {
                  const keys = items.map((x) => Object.keys(scopes).find((k) => scopes[k] === x)!)
                  const last = keys.at(-1)
                  setSel(
                    last === 'account' || last === 'all'
                      ? [last]
                      : keys.filter((k) => !['account', 'all'].includes(k)),
                  )
                }}
              />
            </Field>
            <Field name="until" errors={errs} title="Срок ограничения">
              <select {...attrs('until', errs)} value={term} onChange={(e) => setTerm(e.target.value)}>
                <option value="">Выбери срок</option>
                {u.terms.map((t) => (
                  <option key={t} value={t}>
                    {terms[t] || t + ' ч'}
                  </option>
                ))}
                <option value="when">До даты и времени</option>
                <option value="none">Бессрочно</option>
              </select>
            </Field>
            {term === 'when' && (
              <label className="field">
                Окончание по Москве
                <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
              </label>
            )}
            <label className="field">
              Шаблон причины
              <select
                value={u.reasons.includes(reason) ? reason : ''}
                onChange={(e) => setReason(e.target.value)}
              >
                <option value="">Свой текст</option>
                {u.reasons.map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
          </>
        )}
        {action === 'lift' && mode.restriction && (
          <Notice>
            {scopes[mode.restriction.scope]} · {mode.restriction.reason}. Остальные ограничения сохранятся.
          </Notice>
        )}
        {(release || partial || personal) && (
          <TransferPlan
            view={u.impact}
            partial={partial}
            release={release}
            personal={personal}
            selection={selection}
            change={setSelection}
          />
        )}
        {action === 'archive' && (
          <Notice>Карточка и история сохранятся в архиве. Служебные полномочия будут сняты.</Notice>
        )}
        {action === 'bind' && (
          <Notice>
            Профиль обновится по выбранной записи с подтверждённым Telegram ID. Проверь личность и
            расхождения перед привязкой.
          </Notice>
        )}
        {action === 'manual' && (
          <Notice>
            {u.sync?.error
              ? 'Таблица недоступна. Сохранишь текущий профиль и уровень. Когда таблица снова станет доступна, проверь совпадения.'
              : u.source === 'manual'
                ? 'Текущий профиль, уровень и права сохранятся. При следующем изменении записи понадобится новая сверка.'
                : 'Профиль сохранится. Изменения из таблицы перестанут применяться автоматически.'}
          </Notice>
        )}
        {!reviewing && (
          <Field name="reason" title="Основание" errors={errs}>
            <textarea
              {...attrs('reason', errs)}
              value={reason}
              maxLength={1000}
              rows={2}
              onChange={(e) => {
                setReason(e.target.value)
                setErrors({})
              }}
            />
          </Field>
        )}
        {deleting && (
          <label className="check">
            <input
              type="checkbox"
              checked={confirm}
              disabled={!kind || busy}
              onChange={(e) => setConfirm(e.target.checked)}
            />
            Подтверждаю удаление профиля без истории операций
          </label>
        )}
        {errs.general && <Notice tone="error">{errs.general}</Notice>}
        <div className="dialog-actions">
          {deleting ? (
            <Button
              type="submit"
              kind="danger"
              disabled={busy || changed || !kind || !confirm || !reason.trim()}
            >
              Удалить навсегда
            </Button>
          ) : (
            <Submit disabled={changed || waitingForPhoto}>
              {reviewing
                ? 'Показать последствия'
                : action === 'level'
                  ? 'Подтвердить изменение'
                  : action === 'rights'
                    ? 'Сохранить права'
                    : title}
            </Submit>
          )}
          <Button kind="plain" disabled={busy} onClick={close}>
            Отмена
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function ExactMatch({
  row,
  person,
  bind,
  reviewHead,
}: {
  row: Matches['items'][number]
  person: Person
  bind?: () => void
  reviewHead?: () => void
}) {
  const { data } = row
  const differentHead = row.eligible && !!row.head !== person.head
  const diff: Diff = differentHead
    ? { ...row.diff, head: [person.head ? 'Глава' : 'Нет', row.head ? 'Глава' : 'Нет'] }
    : row.diff
  const missing = affiliations
    .filter(({ parent, field }) => data.org.includes(parent) && !data[field])
    .map(({ field }) => '«' + labels[field] + '»')
  if (data.org.includes('Media BMSTU') && !data.unit?.length) missing.push('«Отделы Media BMSTU»')
  return (
    <details className="question">
      <summary>
        {row.relation}
        {!row.eligible && ' · привязка недоступна'}
        <ChevronRight />
      </summary>
      {row.disabled && <Notice>В таблице указан неактивный уровень.</Notice>}
      {!!missing.length && <Notice>Для привязки заполни в таблице {missing.join(' и ')}.</Notice>}
      <Facts data={data} username={row.username} label={row.head && !row.disabled ? 'Глава' : undefined} />
      {(row.eligible || !!Object.keys(diff).length) && (
        <DiffRows diff={diff} before="Профиль" after="Таблица" />
      )}
      {bind && row.eligible && (person.issue || person.source !== 'sheet') && (
        <Button kind="secondary" onClick={bind}>
          Привязать запись
        </Button>
      )}
      {reviewHead &&
        differentHead &&
        person.source === 'sheet' &&
        !person.issue &&
        person.profile?.org.includes('Media BMSTU') && (
          <Button kind="secondary" onClick={reviewHead}>
            Изменить роль главы вручную
          </Button>
        )}
    </details>
  )
}

function Details({ id }: { id: number }) {
  const { b, go } = useApp()
  const { data: card, error, retry } = useLoad<Card>('/people/' + id, b.revision)
  const portrait = useLoad<{ image: string | null }>(
    b.rights.admin && card?.hasTelegramPhoto ? '/people/' + id + '/photo/' + card.version : null,
    0,
  )
  const [mode, setMode] = useState<Mode>()
  if (!card) return <Loading error={error} retry={retry} />
  // Only the open card and its confirmation dialog share this temporary image.
  const image = portrait.data?.image
  const sample =
    card.photo === '/art/avatar-a.svg' || card.photo === '/art/avatar-b.svg' ? card.photo : null
  const u = {
    ...card,
    photo: image?.startsWith('data:image/jpeg;base64,') ? image : sample,
    loadingPhoto: !!card.hasTelegramPhoto && !portrait.data && !portrait.error,
  }
  const previewSelf = b.phoneRole?.startsWith('me-') && b.me.id === u.id
  const responsibilities =
    previewSelf && u.impact?.check ? { ...u, impact: { ...u.impact, check: null } } : u
  const action = (key: string, kind = 'secondary') =>
    !previewSelf && (
      <Button
        kind={kind}
        onClick={() => setMode({ name: key, token: key === 'manual' ? u.sync?.manualToken : undefined })}
      >
        {actions[key]}
      </Button>
    )
  const senior = b.rights.senior
  return (
    <div className="stack detail">
      <div className="row">
        <h2 tabIndex={-1}>Карточка участника</h2>
        {u.archived && <Tag>Архив</Tag>}
        <ObjectLink route={'people/' + u.id} />
      </div>
      {u.profile ? (
        <Facts data={u.profile} username={u.username} label={u.label} photo={u.photo} />
      ) : (
        <Notice>Профиль ещё не подтверждён. {u.username ? '@' + u.username : ''}</Notice>
      )}
      {u.verified && (
        <>
          <Button kind="secondary" onClick={() => go('search/person/' + u.id)}>
            Брони и встречи участника
          </Button>
          <div className="tags">
            <Tag>{staffLabel(u.staff, u.mediaTech)}</Tag>
          </div>
          <small>
            Регистрация · {date(u.registeredAt, true)}
            <br />
            {u.source === 'sheet' ? 'Общая таблица' : 'Ручная проверка'}
          </small>
        </>
      )}
      {senior && (
        <>
          {previewSelf && (
            <Notice>
              В режиме примерки своя карточка доступна только для просмотра. Для выхода выбери «Вернуть мои
              права» в меню ролей.
            </Notice>
          )}
          <Responsibilities u={responsibilities} />
          {u.applications.length > 0 && (
            <div className="toolbar">
              {u.applications.map((a) => (
                <Button kind="plain" key={a.number} onClick={() => go('review/' + a.number)}>
                  Анкета №{a.number}
                  <ChevronRight />
                </Button>
              ))}
            </div>
          )}
          {u.archived ? (
            action('restore')
          ) : (
            <>
              {u.verified && (
                <>
                  {!previewSelf && u.staff !== 'none' && (
                    <div className="subcard">
                      <b>Назначение</b>
                      <p>
                        {u.grantBy} · {date(u.grantAt)}
                      </p>
                      <p>{u.grantReason}</p>
                    </div>
                  )}
                  {action('rights', 'primary')}
                  {u.source === 'manual' && u.profile?.org.includes('Media BMSTU') && action('level')}
                  <div className="stack tight">
                    <h3>Сверка данных</h3>
                    <small>
                      {u.lastSync ? 'Проверено ' + date(u.lastSync) : 'Сверка ещё не проводилась'}
                    </small>
                    {u.issueText && <Notice tone="error">{u.issueText}</Notice>}
                    {!previewSelf && <RefreshDirectory person={u} onDone={retry} />}
                    {u.sync?.error && <Notice>{u.sync.error}</Notice>}
                    {u.sync?.items
                      .filter((x) => x.exact)
                      .map((r) => (
                        <ExactMatch
                          key={r.key}
                          row={r}
                          person={u}
                          bind={previewSelf ? undefined : () => setMode({ name: 'bind', token: r.token })}
                          reviewHead={previewSelf ? undefined : () => setMode({ name: 'rights' })}
                        />
                      ))}
                    {(u.source === 'sheet' || (u.source === 'manual' && u.issue)) &&
                      action('manual', 'plain')}
                  </div>
                </>
              )}
              <h3>Ограничения</h3>
              {u.restrictions.map((r) => (
                <div key={r.id} className="subcard stack tight">
                  <b>
                    {scopes[r.scope]} · {r.until ? 'до ' + date(r.until, true) : 'бессрочно'}
                  </b>
                  <p>{r.reason}</p>
                  <small>
                    {r.actor} · {date(r.from, true)}
                    {r.until &&
                      ' · осталось ' +
                        Math.ceil((Date.parse(r.until) - Date.parse(b.now)) / 60000) +
                        ' мин'}
                  </small>
                  {!previewSelf && (
                    <div className="toolbar">
                      <Button kind="plain" onClick={() => setMode({ name: 'restrict', restriction: r })}>
                        Изменить
                      </Button>
                      <Button kind="secondary" onClick={() => setMode({ name: 'lift', restriction: r })}>
                        Снять
                      </Button>
                    </div>
                  )}
                </div>
              ))}
              {action('restrict', 'danger')}
              {u.verified && action('archive', 'plain')}
              {u.canDelete && action('delete', 'plain')}
            </>
          )}
          <Log items={u.history} />
          {!previewSelf && mode && <Manage person={u} mode={mode} close={() => setMode(undefined)} />}
        </>
      )}
    </div>
  )
}

type Participant = Person & {
  hasEquipment: boolean
  overdue: boolean
  hasActive: boolean
  hasIssues: boolean
}

function directoryLabel(u: Participant) {
  const org =
    u.profile?.unit?.join(', ') || u.profile?.faculty || u.profile?.squad || u.profile?.org?.join(', ')
  const role = u.staff === 'none' ? levelName(u.label || 'На проверке') : staffLabel(u.staff, u.mediaTech)
  return [org, role, u.restricted ? 'Доступ ограничен' : '', u.overdue ? 'Возврат просрочен' : '']
    .filter(Boolean)
    .join(' · ')
}

// The same displayed number may belong to three bookings. Always search
// the displayed number, never interpret it as a user or internal order ID.
function applicantFilter(input: string) {
  const ref = /^(?:(техника|(?:студия )?62[68])\s*(?:·\s*)?[№#]\s*|[№#]?\s*)([0-9]+)$/i.exec(input.trim())
  if (!ref) return null
  const kind = ref[1]?.toLowerCase().replace(/^студия /, '')
  const number = Number(ref[2])
  return {
    view: 'applicants',
    resource: kind === 'техника' ? 'equipment' : kind || '',
    number: Number.isSafeInteger(number) ? number : 0,
  }
}

export default function People() {
  const { b, route, go } = useApp()
  const tick = useClock(60000)
  const { data, error, retry } = useLoad<{ items: Participant[] }>('/people', b.revision + ':' + tick)
  const [q, setQ] = useFilter('people.query', ''),
    [tag, setTag] = useFilter('people.tag', 'Все'),
    [filter, setFilter] = useFilter<Record<string, string>>('people.filter', {})
  const [more, setMore] = useFilter('people.more', false)
  const id = Number(route.split('/')[1] || 0)
  const pane = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (pane.current) pane.current.scrollTop = 0
  }, [id])
  const senior = b.rights.senior
  const ref = applicantFilter(q)
  const applicants = useQuery<{ ids: number[] }>(ref?.number ? ref : null)
  const matchRef = ref ? new Set(applicants.data?.ids) : null
  const lookingUp = !!ref?.number && !applicants.data
  const words = q.toLowerCase().replace(/ё/g, 'е').trim().replace(/^@/, '').split(/\s+/)
  const tags = [
    'Все',
    'Админы',
    'Главы',
    'С техникой',
    'Просрочки',
    ...(senior ? ['На проверке', 'Требуют проверки', 'Ограничены', 'Проверить каналы', 'Архив'] : []),
  ]
  const inDates = (value: string | null | undefined, key: string) => {
    const from = filter[key + 'From'],
      until = filter[key + 'Until']
    if (!from && !until) return true
    if (!value) return false
    const t = Date.parse(value)
    return (
      (!from || t >= Date.parse(from + 'T00:00:00+03:00')) &&
      (!until || t < Date.parse(until + 'T00:00:00+03:00') + 86400000)
    )
  }
  const items = lookingUp
    ? undefined
    : data?.items.filter((u) => {
        const d = u.profile
        const text = [fullName(d), u.username, ...(d?.org || []), d?.faculty, d?.squad, ...(d?.unit || [])]
          .join(' ')
          .toLowerCase()
        return (
          (tag === 'Архив' ? u.archived : tag === 'Проверить каналы' ? u.channelCheck : !u.archived) &&
          (matchRef ? matchRef.has(u.id) : words.every((word) => text.replace(/ё/g, 'е').includes(word))) &&
          (tag !== 'Админы' || u.staff !== 'none') &&
          (tag !== 'Главы' || u.head) &&
          (tag !== 'С техникой' || u.hasEquipment) &&
          (tag !== 'Просрочки' || u.overdue) &&
          (!filter.active || u.hasActive === (filter.active === 'Есть')) &&
          (!filter.problems || u.hasIssues === (filter.problems === 'Есть')) &&
          (tag !== 'На проверке' || !u.verified) &&
          (tag !== 'Ограничены' || u.restricted) &&
          (tag !== 'Требуют проверки' || u.issue) &&
          (!filter.org || d?.org?.includes(filter.org)) &&
          (!filter.faculty || d?.faculty === filter.faculty) &&
          (!filter.squad || d?.squad === filter.squad) &&
          (!filter.unit || d?.unit?.includes(filter.unit)) &&
          (!filter.level || u.label === filter.level) &&
          (!filter.source ||
            (u.verified && filter.source === (u.source === 'sheet' ? 'Таблица' : 'Вручную'))) &&
          inDates(u.registeredAt, 'reg') &&
          (!senior || inDates(u.lastSeen, 'seen'))
        )
      })
  return (
    <div className="wide stack workspace directory-227">
      <PageTitle title="Участники" back>
        <span className="sr-only-227" role="status">
          {items ? 'Найдено · ' + items.length : 'Загружаем список'}
        </span>
      </PageTitle>
      <div className={'split ' + (id ? 'selected' : '')}>
        <div className="list-pane panel">
          <div className="filters">
            <div className="row directory-query">
              <label>
                <Search size={18} />
                <input
                  aria-label="Поиск пользователей"
                  type="search"
                  maxLength={100}
                  placeholder="Имя, @ник, № заявки"
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                />
              </label>
              <button
                type="button"
                className="round"
                aria-label="Фильтры"
                aria-pressed={more}
                onClick={() => setMore(!more)}
              >
                <SlidersHorizontal size={19} />
              </button>
            </div>
            <SectionNav
              label="Быстрые фильтры участников"
              toggleLabel="фильтры"
              active={tag}
              onSelect={setTag}
              options={tags.map((key) => ({ key, title: key }))}
              className="people-tags"
              innerClass="chips"
            />
            {more && (
              <div className="stack tight">
                {Object.entries({
                  org: [
                    ...new Set([
                      ...b.config.organizations,
                      ...(data?.items.flatMap((u) => u.profile?.org || []) || []),
                    ]),
                  ],
                  faculty: b.config.faculties,
                  squad: b.config.squads,
                  unit: b.config.departments,
                  level: [...b.config.levels, 'Глава'],
                  source: ['Таблица', 'Вручную'],
                  active: ['Есть', 'Нет'],
                  problems: ['Есть', 'Нет'],
                }).map(([k, all]) => {
                  const title = (
                    {
                      org: 'Организация',
                      faculty: 'Факультет',
                      squad: 'Отряд',
                      unit: 'Отдел',
                      level: 'Уровень',
                      source: 'Подтверждение',
                      active: 'Активные заявки',
                      problems: 'Нерешённые проблемы',
                    } as Record<string, string>
                  )[k]
                  return (
                    <select
                      key={k}
                      aria-label={title}
                      value={filter[k] || ''}
                      onChange={(e) => setFilter({ ...filter, [k]: e.target.value })}
                    >
                      <option value="">{title}</option>
                      {all.map((x) => (
                        <option key={x} value={x}>
                          {k === 'level' ? levelName(x) : k === 'unit' ? unitName(x) : x}
                        </option>
                      ))}
                    </select>
                  )
                })}
                {Object.entries({ reg: 'Регистрация', ...(senior ? { seen: 'Последний вход' } : {}) }).map(
                  ([k, label]) => (
                    <fieldset className="field" key={k}>
                      <legend>{label} · мск</legend>
                      <div className="dates">
                        {[
                          ['From', 'С'],
                          ['Until', 'По'],
                        ].map(([suffix, title]) => (
                          <label key={suffix}>
                            {title}
                            <input
                              type="date"
                              aria-label={label + ' ' + title.toLowerCase()}
                              value={filter[k + suffix] || ''}
                              onChange={(e) => setFilter({ ...filter, [k + suffix]: e.target.value })}
                            />
                          </label>
                        ))}
                      </div>
                    </fieldset>
                  ),
                )}
                <Button
                  kind="plain"
                  onClick={() => {
                    setTag('Все')
                    setQ('')
                    setFilter({})
                    setMore(false)
                  }}
                >
                  Сбросить
                </Button>
              </div>
            )}
          </div>
          <div className="list-scroll">
            {!items ? (
              <Loading
                retry={lookingUp ? applicants.retry : retry}
                error={lookingUp ? applicants.error : error}
              />
            ) : !items.length ? (
              <div className="empty small">
                <Users />
                Никого не нашли
              </div>
            ) : (
              items.map((u) => (
                <button
                  className="list-item"
                  type="button"
                  key={u.id}
                  aria-current={id === u.id}
                  onClick={() => go('people/' + u.id, !!id)}
                >
                  <Avatar data={u.profile} fallback={u.firstName} />
                  <div>
                    <b>{fullName(u.profile) || '@' + u.username}</b>
                    <small>{directoryLabel(u)}</small>
                    {u.staff !== 'none' && (!!u.visitsToday || !!u.activeJobs) && (
                      <small>
                        Встречи сегодня · {u.visitsToday} · Активные заявки · {u.activeJobs}
                      </small>
                    )}
                    {u.channelCheck && <small>Проверить каналы</small>}
                  </div>
                  <ChevronRight size={18} />
                </button>
              ))
            )}
          </div>
        </div>
        <div className="panel detail-scroll" ref={pane}>
          {id ? (
            <Details key={id} id={id} />
          ) : (
            <div className="empty">
              <Users size={42} />
              <h2>Выбери участника</h2>
              <p>Здесь появятся данные профиля и текущий доступ.</p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
