import './directory227.css'
import { useEffect, useRef, useState } from 'react'
import { Check, ChevronRight, Clock3, Edit3, Inbox, RefreshCw, Send, X } from 'lucide-react'
import type { Application, Errors, QueueItem, Settings } from './types'
import { attrs, Choices, Field, Radio } from './forms'
import {
  affiliations,
  Button,
  date,
  DiffRows,
  Facts,
  focusField,
  fullName,
  labels,
  levelName,
  Loading,
  Mascot,
  Modal,
  Notice,
  PageTitle,
  ObjectLink,
  Submit,
  Tag,
  useApp,
  useLoad,
} from './ui'
import { History, StatusTag } from './entry'
import { demo, tg } from './api'
import { useDirectoryRefresh } from './RefreshDirectory'

function Decision({
  app: a,
  onDone,
  check,
}: {
  app: Application
  onDone: () => void
  check: ReturnType<typeof useDirectoryRefresh>
}) {
  const previous = useRef('')
  const { b, send, busy } = useApp()
  const [mode, setMode] = useState(''),
    [reason, setReason] = useState(''),
    [level, setLevel] = useState('')
  const [fields, setFields] = useState<string[]>([]),
    [errors, setErrors] = useState<Errors>({})
  const [template, setTemplate] = useState('')
  const [reviewToken, setReviewToken] = useState<string>()
  const change = a.kind === 'change'
  const changedSource =
    mode === 'approve' && !change && (!reviewToken || reviewToken !== a.matches?.reviewToken)
  const config = useLoad<Settings>('/settings', b.revision)
  const incomplete = affiliations
    .filter(
      ({ parent, field, choices }) =>
        a.data.org.includes(parent) && !b.config[choices].includes(a.data[field] || ''),
    )
    .map(({ field }) => labels[field].toLowerCase())
  if (
    a.data.org.includes('Media BMSTU') &&
    (!a.data.unit?.length || a.data.unit.some((u) => !b.config.departments.includes(u)))
  ) {
    incomplete.push('отдел Media BMSTU')
  }
  const closed = change ? [] : a.data.org.filter((org) => b.config.disabledOrgs.includes(org))
  const closedReason = closed.length
    ? 'Регистрация в «' + closed.join('», «') + '» закрыта. Верни анкету на исправление.'
    : ''
  const blocked = a.stale || incomplete.length > 0 || !!closedReason
  const allowed = [
    'last',
    'first',
    'middle',
    'org',
    ...affiliations.filter(({ parent }) => a.data.org.includes(parent)).map(({ field }) => field),
    ...(a.data.other ? ['other'] : []),
    ...(a.data.unit ? ['unit'] : []),
    ...(change ? [] : ['level']),
    'note',
  ]
  const choose = (key: string) => {
    setMode(key)
    setReviewToken(a.matches?.reviewToken)
    setErrors({})
    // A previous choice was made against a different comparison. Keep the
    // explanation, but require a deliberate level choice against the new data.
    if (key === 'approve' && reviewToken !== a.matches?.reviewToken) setLevel('')
    if (previous.current !== key) {
      previous.current = key
      setFields([])
      setReason('')
      setTemplate('')
      setLevel('')
    }
  }
  const clear = (key: string) =>
    setErrors((old) => {
      const e = { ...old }
      delete e[key]
      return e
    })
  const fail = (errors: Errors) => {
    setErrors(errors)
    focusField(Object.keys(errors)[0])
  }
  const submit = () => {
    if (check.pending) return
    const errs: Errors = {}
    if (changedSource) {
      fail({ general: 'Данные для сверки изменились. Закрой подтверждение и проверь совпадения.' })
      return
    }
    if (mode === 'approve' && blocked)
      errs.general = 'Данные изменились. Закрой подтверждение и проверь анкету.'
    if (mode === 'approve' && !change && !level) errs.level = 'Выбери уровень доступа'
    if (mode === 'return' && !fields.length) errs.fields = 'Отметь, что нужно исправить'
    const explanation = [template, reason.trim()].filter(Boolean).join('. ')
    if (!explanation)
      errs.reason =
        mode === 'approve'
          ? 'Укажи основание решения'
          : mode === 'return'
            ? 'Объясни, что исправить'
            : 'Укажи причину отказа'
    if (Object.keys(errs).length) {
      fail(errs)
      return
    }
    void send(
      '/applications/' + a.number + '/actions',
      {
        version: a.version,
        action: mode,
        reason: explanation,
        ...(mode === 'approve' ? (change ? {} : { level, reviewToken }) : { fields }),
      },
      {
        message:
          mode === 'approve'
            ? 'Решение сохранено'
            : mode === 'return'
              ? 'Анкета возвращена автору'
              : 'Отказ сохранён',
        onError: (e) => fail(Object.keys(e.fields).length ? e.fields : { general: e.message }),
      },
    ).then((r) => {
      if (r) onDone()
    })
  }
  return (
    <div className="stack">
      {a.stale && <Notice tone="error">Исходный профиль изменился. Верни запрос автору для сверки.</Notice>}
      {closedReason && <Notice tone="error">{closedReason}</Notice>}
      {!!incomplete.length && (
        <Notice tone="error">Верни анкету на исправление. Нужно уточнить {incomplete.join(' и ')}.</Notice>
      )}
      <h2>Решение старшего</h2>
      <div className="decision-actions">
        <Button onClick={() => choose('approve')} disabled={blocked}>
          <Check />
          {change ? 'Подтвердить изменения' : 'Подтвердить профиль'}
        </Button>
        <Button kind="secondary" onClick={() => choose('return')}>
          <Edit3 />
          Вернуть на исправление
        </Button>
        <Button kind="danger" onClick={() => choose('reject')}>
          <X />
          {change ? 'Отклонить запрос' : 'Отклонить регистрацию'}
        </Button>
      </div>
      {mode && (
        <Modal
          title={
            (mode === 'approve' ? 'Подтверждение' : mode === 'return' ? 'Исправление' : 'Отказ') +
            ' · №' +
            a.number
          }
          close={() => {
            if (!busy) setMode('')
          }}
        >
          <form
            className="stack"
            noValidate
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <p>
              <b>{fullName(a.data)}</b>
              {a.username && ' · @' + a.username}
            </p>
            {mode === 'approve' ? (
              change ? (
                <DiffRows diff={compareLatest(a)} after="Предлагается" />
              ) : (
                <Field
                  name="level"
                  title="Уровень доступа"
                  group
                  errors={errors}
                  hint={
                    a.data.org.includes('Media BMSTU')
                      ? 'Выбери подтверждённый уровень. Административные права не изменятся.'
                      : 'Участникам сторонних организаций доступен уровень ССФ.'
                  }
                >
                  <Radio
                    items={a.data.org.includes('Media BMSTU') ? b.config.levels : ['СО/ССФ']}
                    value={level}
                    name="approved-level"
                    onChange={(v) => {
                      setLevel(v)
                      clear('level')
                    }}
                  />
                </Field>
              )
            ) : (
              <>
                <Field
                  name="fields"
                  title={mode === 'return' ? 'Что исправить?' : 'Поля для исправления · необязательно'}
                  group
                  errors={errors}
                >
                  <Choices
                    items={allowed.map((k) => labels[k])}
                    value={fields.map((k) => labels[k])}
                    onChange={(items) => {
                      setFields(allowed.filter((k) => items.includes(labels[k])))
                      clear('fields')
                    }}
                  />
                </Field>
                {!!config.data && (
                  <label className="field">
                    Шаблон
                    <select
                      value={template}
                      onChange={(e) => {
                        setTemplate(e.target.value)
                        clear('reason')
                      }}
                    >
                      <option value="">Свободный текст</option>
                      {config.data.data.reasons.map((t) => (
                        <option key={t}>{t}</option>
                      ))}
                    </select>
                  </label>
                )}
              </>
            )}
            <Field
              name="reason"
              title={
                mode === 'approve'
                  ? 'Основание решения'
                  : template
                    ? 'Комментарий · необязательно'
                    : mode === 'return'
                      ? 'Замечание для автора'
                      : 'Причина отказа'
              }
              errors={errors}
            >
              <textarea
                rows={3}
                maxLength={2000}
                {...attrs('reason', errors)}
                value={reason}
                onChange={(e) => {
                  setReason(e.target.value)
                  clear('reason')
                }}
              />
            </Field>
            <Button
              kind="plain"
              disabled={check.disabled}
              aria-busy={check.pending}
              onClick={() => void check.run()}
            >
              <RefreshCw />
              {check.label('Обновить таблицу')}
            </Button>
            {check.notice}
            {mode === 'approve' && (closedReason || errors.org) ? (
              <Notice tone="error">{closedReason || errors.org}</Notice>
            ) : changedSource ? (
              <Notice tone="error">
                Данные для сверки изменились. Закрой подтверждение и проверь совпадения.
              </Notice>
            ) : errors.general ? (
              <Notice tone="error">{errors.general}</Notice>
            ) : null}
            <div className="dialog-actions">
              <Submit disabled={changedSource || check.pending || (mode === 'approve' && blocked)}>
                {mode === 'approve'
                  ? change
                    ? 'Применить изменения'
                    : 'Подтвердить уровень'
                  : mode === 'return'
                    ? 'Отправить замечание'
                    : 'Подтвердить отказ'}
              </Submit>
              <Button kind="plain" disabled={busy} onClick={() => setMode('')}>
                Отмена
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  )
}

export function Review({ number }: { number: number }) {
  const { b, toast, go } = useApp()
  const { data: a, error, retry } = useLoad<Application>('/applications/' + number, b.revision)
  const [more, setMore] = useState(false)
  const check = useDirectoryRefresh(
    'review',
    '/sync/applications/' + number,
    { version: a?.version },
    () => {
      setMore(true)
      retry()
    },
  )
  if (!a) return <Loading error={error} retry={retry} />
  const checkedAt = a.matches?.checkedAt
  const last = a.history.at(-1)!
  const from = a.history.at(-2)
  const contact = () => {
    if (!a.username) return
    if (!demo && tg?.openTelegramLink) tg.openTelegramLink('https://t.me/' + a.username)
    else
      void navigator.clipboard
        ?.writeText('@' + a.username)
        .then(() => toast('Ник скопирован'))
        .catch(() => toast('@' + a.username))
  }
  return (
    <div className="stack detail">
      <div className="row">
        <h2 tabIndex={-1} data-detail-title>
          {a.kind === 'change' ? 'Изменение профиля' : 'Анкета'} №{number}
        </h2>
        <ObjectLink route={'review/' + number} />
      </div>
      <div className="row wrap">
        <StatusTag a={a} />
        <small>{date(a.submittedAt, true)}</small>
      </div>
      {a.status === 'pending' && (
        <div className={'deadline ' + (a.late ? 'late' : '')}>
          <Clock3 size={17} />
          {a.late ? 'Срок прошёл · ' : 'Ответ до '}
          {date(a.dueAt, true)}
        </div>
      )}
      {a.scenario === 'other' && (
        <Notice>Автор выбрал «Нашли не меня». Проверь личность перед решением.</Notice>
      )}
      {a.scenario === 'wrong' && <Notice>Автор оспаривает данные из таблицы.</Notice>}
      <Facts data={a.data} username={a.username} label={a.head ? 'Глава' : undefined} />
      {a.baseline && (
        <div className="stack tight">
          <h3>Изменения профиля</h3>
          <DiffRows diff={compareLatest(a)} after="Предлагается" />
        </div>
      )}
      {from && (
        <div className="subcard stack tight">
          <h3>Что изменилось в анкете</h3>
          {from.review?.reason && (
            <p>
              <b>Предыдущее решение</b>
              <br />
              {from.review.reason}
            </p>
          )}
          <DiffRows diff={last.diff} />
          {last.explanation && (
            <Notice>
              <strong>Пояснение автора</strong>
              <p>{last.explanation}</p>
            </Notice>
          )}
        </div>
      )}
      {a.submittedUsername !== undefined && a.submittedUsername !== a.username && (
        <Notice>Ник при отправке · @{a.submittedUsername}</Notice>
      )}
      <div className="toolbar">
        {a.username && (
          <Button kind="plain" onClick={contact}>
            <Send />
            Связаться с автором
          </Button>
        )}
        {a.matches && a.status === 'pending' && (
          <Button
            kind="plain"
            disabled={check.disabled}
            aria-busy={check.pending}
            onClick={() => void check.run()}
          >
            <RefreshCw />
            {check.label('Сверить с таблицей')}
          </Button>
        )}
      </div>
      {a.matches && (
        <small>
          {checkedAt ? 'Последняя успешная сверка · ' + date(checkedAt) : 'Успешной сверки ещё не было'}
        </small>
      )}
      {a.status === 'pending' && check.notice}
      {a.matches && (
        <details
          className="question"
          open={more || !!a.matches.items.length}
          onToggle={(e) => setMore(e.currentTarget.open)}
        >
          <summary>
            Общая таблица <ChevronRight size={17} />
          </summary>
          {a.matches.error ? (
            <Notice tone="error">{a.matches.error}</Notice>
          ) : a.matches.items.length ? (
            a.matches.items.map((r) => (
              <section className="stack tight subcard" key={r.key}>
                <b>{r.relation}</b>
                {r.disabled && (
                  <Notice>Уровень из таблицы отключён. Автоматически подтвердить его нельзя.</Notice>
                )}
                <Facts data={r.data} username={r.username} label={r.head ? 'Глава' : undefined} />
                <DiffRows diff={r.diff} before="Анкета" after="Таблица" />
              </section>
            ))
          ) : (
            <p>Совпадений нет. Нужна ручная проверка.</p>
          )}
        </details>
      )}
      <History a={a} head={a.head} />
      {a.status === 'pending' && a.matches ? (
        <Decision app={a} key={a.version} onDone={retry} check={check} />
      ) : a.review ? (
        <Notice>
          <strong>{a.review.actor || 'Решение сохранено'}</strong>
          {a.review.reason && <p>{a.review.reason}</p>}
          {a.review.level && !a.head && <p>Подтверждён уровень · {levelName(a.review.level)}</p>}
        </Notice>
      ) : null}
      {a.status !== 'pending' && (
        <Button kind="secondary" onClick={() => go('queue', true)}>
          К очереди
        </Button>
      )}
    </div>
  )
}

import { compare } from './forms'
const compareLatest = (a: Application) => compare(a.baseline, a.data)

export function Queue() {
  const { b, go, route } = useApp()
  const { data, error, retry } = useLoad<{ items: QueueItem[] }>('/applications', b.revision)
  const num = route.startsWith('review/') ? Number(route.split('/')[1]) : null
  const [search, seek] = useState('')
  const group = route.startsWith('queue/') ? route.split('/')[1] : null
  const items = data?.items.filter(
    (x) =>
      (!group || x.kind === group) &&
      [x.name, x.number, x.username].join(' ').toLowerCase().includes(search.toLowerCase().trim()),
  )
  useEffect(() => {
    const el = document.querySelector<HTMLElement>('.detail-scroll')
    if (el) el.scrollTop = 0
  }, [num])
  return (
    <div className="wide stack workspace directory-227 review-227">
      <PageTitle title="Проверка анкет" back>
        {data && <Tag>{items?.length} в очереди</Tag>}
      </PageTitle>
      <div className={'split ' + (num ? 'selected' : '')}>
        <div className="panel list-pane">
          <input
            type="search"
            maxLength={100}
            value={search}
            placeholder="Имя, ник или номер анкеты"
            aria-label="Поиск анкет"
            onChange={(e) => seek(e.target.value)}
          />
          <div className="list-scroll">
            {!items ? (
              <Loading retry={retry} error={error} />
            ) : items.length ? (
              items.map((x) => (
                <button
                  className="list-item"
                  type="button"
                  key={x.number}
                  aria-current={x.number === num}
                  onClick={() => go('review/' + x.number, !!num)}
                >
                  <div>
                    <small>
                      №{x.number} · {x.kind === 'change' ? 'Правка профиля' : 'Регистрация'}
                    </small>
                    <b>{x.name}</b>
                    <small className={x.late ? 'late' : ''}>
                      {x.late ? 'Просрочено · ' : 'До '}
                      {date(x.dueAt)}
                    </small>
                  </div>
                  <ChevronRight size={19} />
                </button>
              ))
            ) : (
              <div className="empty small">
                <Inbox />
                <b>{search ? 'Никого не нашли' : 'Все анкеты разобраны'}</b>
              </div>
            )}
          </div>
        </div>
        <div className="panel detail-scroll">
          {num ? (
            <Review key={num} number={num} />
          ) : (
            <div className="empty">
              <Mascot pose="rest" />
              <h2>{data?.items.length ? 'Выбери анкету' : 'Очередь пуста'}</h2>
              <p>
                {data?.items.length
                  ? 'Здесь будут данные участника и история изменений.'
                  : 'Новые анкеты появятся здесь автоматически.'}
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
