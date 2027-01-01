import { useState } from 'react'
import { ReturnLinks } from './bookingHome'
import {
  ArrowRight,
  Clock3,
  Edit3,
  FileCheck2,
  RefreshCw,
  UserRoundX,
  ChevronDown,
  MessageCircle,
  ExternalLink,
} from 'lucide-react'
import type { Application, Snapshot } from './types'
import {
  Back,
  Button,
  Contacts,
  DiffRows,
  Docs,
  Facts,
  HelpButton,
  Glossary,
  labels,
  levelName,
  Notice,
  Progress,
  Scene,
  Tag,
  ThemeSwitch,
  useApp,
  date,
} from './ui'
import { Editor, RegistrationPause, compare } from './forms'
import { availableSenior, demo, reviewer } from './api'

export function Username() {
  const { reauth, openHelp } = useApp()
  const [found, setFound] = useState(false),
    [checked, setChecked] = useState(false)
  const [busy, setBusy] = useState(false)
  return (
    <>
      <h1 tabIndex={-1}>Укажи имя пользователя</h1>
      <p>
        Для регистрации нужен @username в Telegram. Открой настройки Telegram, выбери «Изменить профиль» →
        «Имя пользователя». Сохрани ник и вернись в приложение.
      </p>
      {demo && (
        <fieldset className="field">
          <legend>Проверка на стенде</legend>
          <div className="radios">
            <label>
              <input type="radio" checked={!found} onChange={() => setFound(false)} />
              Имени пока нет
            </label>
            <label>
              <input type="radio" checked={found} onChange={() => setFound(true)} />
              Имя появилось
            </label>
          </div>
        </fieldset>
      )}
      {checked && (
        <Notice>
          Имя пользователя пока не появилось. Проверь, что сохранил @username в Telegram, и попробуй ещё
          раз.
        </Notice>
      )}
      <Button
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          try {
            await reauth(found)
            setChecked(true)
          } finally {
            setBusy(false)
          }
        }}
      >
        <RefreshCw size={18} />
        {busy ? 'Проверяем…' : 'Проверить ещё раз'}
      </Button>
      <Button kind="plain" onClick={openHelp}>
        Задать вопрос
      </Button>
    </>
  )
}

const stages = {
  pending: 'На проверке',
  correction: 'На исправлении',
  rejected: 'Регистрация отклонена',
  approved: 'Профиль подтверждён',
}
const changed = { ...stages, rejected: 'Изменения отклонены', approved: 'Изменения приняты' }
export const statusLabel = (a: Application) => (a.kind === 'registration' ? stages : changed)[a.status]
export function StatusTag({ a }: { a: Application }) {
  return (
    <Tag
      tone={
        a.status === 'approved'
          ? 'good'
          : a.status === 'pending'
            ? 'accent'
            : a.status === 'rejected'
              ? 'negative'
              : 'attention'
      }
    >
      {statusLabel(a)}
    </Tag>
  )
}
export function Snap({ item, idx, head }: { item: Snapshot; idx: number; head?: boolean }) {
  const r = item.review
  return (
    <details className="snapshot">
      <summary>
        <span>
          Версия {idx + 1}
          <small>{date(item.submittedAt)}</small>
        </span>
        <ChevronDown size={18} />
      </summary>
      <div className="stack tight">
        <Facts data={item.data} label={head ? 'Глава' : undefined} />
        {(idx > 0 || item.baseline) && <DiffRows diff={item.diff} />}
        {item.explanation && (
          <p>
            <b>Пояснение автора</b>
            <br />
            {item.explanation}
          </p>
        )}
        {r && (
          <div className="subcard">
            <b>
              {r.action === 'return'
                ? 'На исправление'
                : r.action === 'approve'
                  ? 'Подтверждено'
                  : 'Отклонено'}
            </b>
            {r.actor && <p>{r.actor}</p>}
            <small>{date(r.at)}</small>
            {!!r.fields?.length && <p>{r.fields.map((k) => labels[k]).join(', ')}</p>}
            {r.reason && <p>{r.reason}</p>}
            {r.level && !head && <p>Итоговый уровень · {levelName(r.level)}</p>}
          </div>
        )}
      </div>
    </details>
  )
}
export function History({ a, head }: { a: Application; head?: boolean }) {
  return (
    <section className="stack tight">
      <h3>История анкеты</h3>
      {a.history
        .map((item, idx) => <Snap key={item.version} item={item} idx={idx} head={head} />)
        .reverse()}
    </section>
  )
}
export function Status({ application: a }: { application: Application }) {
  const { b, go, openHelp, refresh, switchRole } = useApp()
  const change = a.kind === 'change'
  const pending = a.status === 'pending'
  const approved = a.status === 'approved'
  const [updating, check] = useState(false)
  return (
    <div className="stack">
      <div className="row">
        <StatusTag a={a} />
        <span className="muted number">№{a.number}</span>
      </div>
      <h1 tabIndex={-1}>
        {change
          ? 'Изменение профиля'
          : pending
            ? a.history.length > 1
              ? 'Снова на проверке'
              : 'Анкета отправлена'
            : statusLabel(a)}
      </h1>
      {pending && (
        <p>
          {change
            ? 'Старший проверит изменения. До решения твои данные и права сохранятся.'
            : 'После проверки мы сообщим результат в Telegram. До подтверждения регистрации бронирование недоступно.'}
        </p>
      )}
      {a.review?.reason && (
        <Notice tone={a.status === 'rejected' ? 'error' : 'info'}>
          <b>{a.status === 'rejected' ? 'Причина отказа' : 'Что исправить'}</b>
          <p>{a.review.reason}</p>
          <p>{a.review.fields.map((k) => labels[k]).join(', ')}</p>
        </Notice>
      )}
      {!change && !approved && !b.rights.register && <RegistrationPause mode={b.config.registration} />}
      {change && !approved && !pending && <p>Прежний профиль и права сохранились.</p>}
      <div className="times">
        <span>
          <FileCheck2 />
          <span>
            Подано<strong>{date(a.submittedAt, true)}</strong>
          </span>
        </span>
        {pending && (
          <span>
            <Clock3 />
            <span>
              {a.late ? 'Срок ответа прошёл' : 'Старший ответит до'}
              <strong>{date(a.dueAt, true)}</strong>
            </span>
          </span>
        )}
        {a.review && (
          <span>
            <Clock3 />
            <span>
              Решение принято<strong>{date(a.review.at, true)}</strong>
            </span>
          </span>
        )}
      </div>
      {a.late && (
        <Notice tone="error">
          Ответа пока нет. Старшим отправится напоминание. Можно связаться с ответственным.
        </Notice>
      )}
      {a.stale && (
        <Notice>Пока шла проверка, профиль обновился. Сверь изменения перед повторной отправкой.</Notice>
      )}
      {approved && b.me.profile ? (
        <Facts data={b.me.profile} username={b.me.username} label={b.me.label} />
      ) : (
        <Facts data={a.data} username={a.username} label={b.me.head ? 'Глава' : undefined} />
      )}
      {change && a.baseline && <DiffRows diff={compare(a.baseline, a.data)} after="Предлагается" />}
      {!approved && (
        <>
          <Button kind={pending ? 'secondary' : 'primary'} onClick={() => go('correct')}>
            <Edit3 size={18} />
            {change ? 'Исправить запрос' : 'Исправить анкету'}
          </Button>
          <div className="stack tight">
            <h3>Кто проверяет</h3>
            <Contacts />
            <Button kind="plain" onClick={openHelp}>
              <MessageCircle size={18} />
              Задать вопрос
            </Button>
          </div>
        </>
      )}
      {pending && (
        <Button
          kind="plain"
          disabled={updating}
          onClick={async () => {
            check(true)
            try {
              await refresh()
            } finally {
              check(false)
            }
          }}
        >
          <RefreshCw size={17} />
          {updating ? 'Проверяем…' : 'Обновить статус'}
        </Button>
      )}
      <History a={a} head={b.me.head} />
      {approved && (
        <Button kind="secondary" onClick={() => go('profile', true)}>
          Перейти в профиль
        </Button>
      )}
      {b.phoneRole && demo && pending && (
        <Button kind="secondary" onClick={() => void switchRole(availableSenior, 'review/' + a.number)}>
          Открыть у старшего
        </Button>
      )}
      {!b.phoneRole && demo && pending && (
        <a target="_blank" rel="noopener" className="test-link" href={'/?as=senior#review/' + a.number}>
          <ExternalLink size={16} />
          Тест · открыть у старшего
        </a>
      )}
    </div>
  )
}
function Missing({ reason }: { reason: string | null }) {
  if (reason === 'nick')
    return (
      <Notice>
        Совпал только ник. Заполни анкету о себе. Если ник уникален, ФИО совпадут и запись свободна, профиль
        подтвердится автоматически. В остальных случаях анкету проверит старший.
      </Notice>
    )
  if (reason === 'unavailable')
    return <Notice>Таблица сейчас недоступна. Можно заполнить анкету для ручной проверки.</Notice>
  if (reason === 'incomplete')
    return (
      <Notice>
        В таблице не хватает данных для входа. Заполни анкету, чтобы старший проверил профиль.
      </Notice>
    )
  if (reason === 'ambiguous')
    return <Notice>Нужна ручная проверка. В списке нет однозначного совпадения.</Notice>
  return null
}

export function Entry() {
  const { b, route, send, busy, refresh, go } = useApp()
  const { stage: s, me, config } = b
  const act = (action: string, data: object = {}) =>
    send('/registration/actions', { action, version: me.version, ...data }, { then: 'entry' })
  const intro = s === 'intro'
  const correcting =
    s === 'waiting' && route === 'correct' && !!b.application && b.application.status !== 'approved'
  const editing = ['manual', 'other', 'wrong'].includes(s) || correcting
  const back =
    !intro &&
    (s !== 'waiting' || correcting) &&
    !['maintenance', 'locked', 'paused'].includes(s) &&
    !me.verified
  const dead = s === 'maintenance' || s === 'paused' || s === 'locked'
  const result = s === 'waiting' && !correcting ? b.application?.status : undefined
  const pose =
    dead || result === 'rejected'
      ? 'down'
      : intro
        ? 'hand'
        : result === 'pending' || result === 'approved'
          ? 'check'
          : 'still'
  const block = config.maintenance || (s === 'paused' ? config.registration : config.service)
  const rule = { ...Object.fromEntries(b.rules.map((d) => [d.id, d.version])) }
  return (
    <div
      className={
        'onboarding ' +
        (intro ? 'intro ' : editing ? 'editing ' : s === 'waiting' ? 'waiting ' : '') +
        (dead ? 'muted-stage' : '')
      }
      data-screen={correcting ? 'correct' : s}
    >
      <div className="book">
        <Scene intro={intro} pose={pose} />
        <div className="sheet">
          {!intro && (
            <div className="stepbar">
              {back ? <Back /> : <span />}
              <span className="build-label">{b.connected ? 'Media BMSTU' : 'Тестовая версия'}</span>
              <div className="row compact">
                <ThemeSwitch mini />
                <HelpButton />
              </div>
            </div>
          )}
          <main className="sheet-scroll" key={s + (correcting ? '-correct' : '')}>
            {intro ? (
              <div className="stack welcome">
                <h1 tabIndex={-1}>Привет, {me.firstName}!</h1>
                <p>Я Оборудыш. Помогу забронировать технику и студии 626 и 628 в Media BMSTU.</p>
                <p>Сначала покажу правила, а потом проверим профиль.</p>
                <Glossary />
                <Button className="intro-button" arrow disabled={busy} onClick={() => void act('start')}>
                  Начать регистрацию
                </Button>
              </div>
            ) : s === 'rules' ? (
              <div className="stack">
                {!me.verified && <Progress n={1} />}
                <h1 tabIndex={-1}>{me.verified ? 'Правила обновились' : 'Правила'}</h1>
                <p>Раскрой раздел, чтобы узнать подробности.</p>
                <Docs rules={b.rules} />
                <p className="muted">
                  {b.connected ? 'Прочитай правила техники и студий' : 'Условия для тестового запуска'}
                </p>
                <div className="sticky-action">
                  <Button arrow disabled={busy} onClick={() => void act('accept', { versions: rule })}>
                    {busy ? 'Сохраняем…' : 'Принимаю правила'}
                  </Button>
                </div>
              </div>
            ) : s === 'username' ? (
              <div className="stack">
                <Progress n={2} />
                <Username />
              </div>
            ) : s === 'match' && b.match ? (
              <div className="stack">
                <Progress n={2} />
                <h1 tabIndex={-1}>Проверь свой профиль</h1>
                <p>Мы нашли тебя по аккаунту Telegram. Проверь данные перед входом.</p>
                <Facts
                  data={b.match.data}
                  username={me.username}
                  photo={me.photo}
                  label={b.match.head ? 'Глава' : undefined}
                />
                <div className="alternatives">
                  <Button
                    kind="plain"
                    onClick={() => void act('branch', { scenario: 'wrong' })}
                    disabled={busy}
                  >
                    <Edit3 size={17} />В данных есть ошибка
                  </Button>
                  <Button
                    kind="plain"
                    onClick={() => void act('branch', { scenario: 'other' })}
                    disabled={busy}
                  >
                    <UserRoundX size={18} />
                    Нашли не меня
                  </Button>
                </div>
                <div className="sticky-action">
                  <Button
                    disabled={busy}
                    arrow
                    onClick={() => void act('confirm', { matchToken: b.match!.token })}
                  >
                    {busy ? 'Проверяем…' : 'Подтвердить и войти'}
                  </Button>
                </div>
              </div>
            ) : editing ? (
              <div className="stack editor">
                {!correcting && <Progress n={2} />}
                <h1 tabIndex={-1}>
                  {correcting ? 'Исправить анкету' : s === 'wrong' ? 'Что нужно изменить?' : 'Твоя анкета'}
                </h1>
                {s === 'manual' && <Missing reason={b.matchReason} />}
                <Editor
                  scenario={correcting ? 'application-' + b.application!.number : s}
                  application={correcting ? b.application! : undefined}
                />
              </div>
            ) : s === 'waiting' && b.application ? (
              <Status application={b.application} />
            ) : (
              <div className="stack">
                <h1 tabIndex={-1}>
                  {s === 'maintenance'
                    ? 'Технические работы'
                    : s === 'paused'
                      ? 'Регистрация приостановлена'
                      : me.archived
                        ? 'Профиль в архиве'
                        : 'Доступ ограничен'}
                </h1>
                {block.reason && <p>{block.reason}</p>}
                {block.until && <p>Планируем открыть {date(block.until, true)}</p>}
                {me.restrictions.map((r) => (
                  <Notice key={r.id}>
                    {r.reason}
                    <p>{r.until ? 'До ' + date(r.until, true) : 'Без срока'}</p>
                  </Notice>
                ))}
                {s === 'locked' && config.service.mode === 'admin' && (
                  <p>Сейчас вход открыт только администрации.</p>
                )}
                {s === 'locked' && <ReturnLinks />}
                <p>Если нужно вернуть имущество или уточнить доступ, свяжись с командой.</p>
                <Button onClick={() => go('ask')}>Написать команде</Button>
                <Button kind="secondary" onClick={() => go('talk/mine')}>
                  Мои обращения
                </Button>
                <Contacts />
                <Button kind="secondary" onClick={() => void refresh()}>
                  <RefreshCw />
                  Обновить
                </Button>
                {demo && !reviewer && !b.phoneRole && (
                  <a className="test-link" href="/">
                    Выбрать другой тестовый аккаунт
                    <ArrowRight size={17} />
                  </a>
                )}
              </div>
            )}
          </main>
          {intro && (
            <div className="intro-actions">
              <Button arrow disabled={busy} onClick={() => void act('start')}>
                Начать регистрацию
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
