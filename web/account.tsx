import {
  Bell,
  Boxes,
  RadioTower,
  CalendarDays,
  ClipboardList,
  Layers3,
  ChartColumn,
  Contact,
  CalendarClock,
  CalendarRange,
  Clock3,
  MessagesSquare,
  TriangleAlert,
  Search,
  BookOpen,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  ClipboardCheck,
  ShoppingBag,
  Check,
  List,
  HelpCircle,
  KeyRound,
  LayoutDashboard,
  LogOut,
  MessageCircle,
  RefreshCcw,
  Settings2,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { demo, reviewer } from './api'
import {
  Button,
  Contacts,
  date,
  Docs,
  Facts,
  Mascot,
  Notice,
  PageTitle,
  scopes,
  staffName,
  levelName,
  Tag,
  ThemeSwitch,
  titles,
  useApp,
  useLoad,
} from './ui'
import { Status, StatusTag } from './entry'
import { Editor } from './forms'
import { Backup } from './backup'
import { BookingSummary } from './bookingHome'
import { StartBooking } from './homeTiles'
import { day, type Brief, type CartSnapshot, type Counters } from './bookingTypes'

export function Tile({
  icon: Icon,
  label,
  caption,
  action,
}: {
  icon: LucideIcon
  label: string
  caption?: string
  action: () => void
}) {
  return (
    <button type="button" className="tile" onClick={action}>
      <span className="glyph">
        <Icon />
      </span>
      <span>
        <b>{label}</b>
        {caption && <small>{caption}</small>}
      </span>
      <ChevronRight size={20} />
    </button>
  )
}
export function Access() {
  const { b } = useApp()
  return (
    <div className="panel stack">
      <h2>Мой доступ</h2>
      <div className="tags">
        <Tag>{levelName(b.me.label)}</Tag>
        {b.me.staff !== 'none' && (
          <Tag>
            {staffName[b.me.staff]}
            {' Media Tech'}
          </Tag>
        )}
      </div>
      <div className="access">
        <KeyRound size={20} />
        <span>
          <b>Специальная техника</b>
          <small>{b.rights.special ? 'Доступ открыт' : 'Доступ закрыт'}</small>
        </span>
        {b.rights.special && <CircleCheck size={21} />}
      </div>
      {b.me.restrictions.map((r) => (
        <Notice key={r.id}>
          <b>{scopes[r.scope]} · ограничено</b>
          <p>{r.reason}</p>
          <p>{r.until ? 'До ' + date(r.until, true) : 'Без срока'}</p>
        </Notice>
      ))}
      {!!b.me.restrictions.length && (
        <>
          <p>Профиль, помощь и связь для возврата остаются доступны.</p>
          <Contacts />
        </>
      )}
    </div>
  )
}
function MyStatus() {
  const { b, go } = useApp()
  const a = b.application
  return a ? (
    <button className="panel stack tight my-status" onClick={() => go('status')}>
      <span className="row">
        <b>
          {a.kind === 'change' ? 'Изменение профиля' : 'Анкета'} №{a.number}
        </b>
        <ChevronRight />
      </span>
      <StatusTag a={a} />
      {a.status === 'pending' && <small>Ответ до {date(a.dueAt)}</small>}
      {a.review?.reason && <p>{a.review.reason}</p>}
    </button>
  ) : null
}
export function Home() {
  const { b, go, openHelp } = useApp()
  const { data, error } = useLoad<{ items: Brief[]; total: number; draft: CartSnapshot; board?: number }>(
    '/rental',
    b.revision + ':' + day(b.now),
  )
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  return (
    <div className="wide home-227">
      {b.config.service.mode === 'pause' && <Notice>{b.config.service.reason}</Notice>}
      <div className="cols home-columns">
        <section className="home-choices">
          <div className="home-title">
            <h1 tabIndex={-1} aria-label="Главная">
              <span>Главная</span>
              <span>Забронировать</span>
            </h1>
            <button type="button" className="home-help" onClick={openHelp}>
              <HelpCircle size={17} />
              Помощь
              {!!counts?.personal && <span>{counts.personal}</span>}
            </button>
          </div>
          <StartBooking board={data?.board} empty={data ? data.total === 0 : undefined} />
        </section>
        <section className="home-upcoming">
          {b.application && b.application.status !== 'approved' && <MyStatus />}
          <BookingSummary data={data} error={error} counts={counts} />
          <div className="home-links">
            <button type="button" className="textlink" onClick={() => go('profile')}>
              Мой профиль
              <ChevronRight size={16} />
            </button>
            <button type="button" className="textlink" onClick={() => go('talk')}>
              <MessageCircle size={17} />
              Переписки{counts?.unread ? ' · ' + counts.unread : ''}
            </button>
          </div>
          {b.training && demo && !reviewer && (
            <Tile
              icon={MessagesSquare}
              label="Команды тестового бота"
              caption="Без отправки в Telegram"
              action={() => go('sim')}
            />
          )}
        </section>
      </div>
    </div>
  )
}

export function Profile() {
  const { b, go, openHelp, send, busy } = useApp()
  const active = b.application && ['pending', 'correction'].includes(b.application.status)
  const { data: counts } = useLoad<Counters>('/talk/counters', b.revision)
  const inquiries = (
    <Tile
      icon={List}
      label="Мои обращения"
      caption={counts?.personal ? 'Есть новый ответ' : undefined}
      action={() => go('talk/mine')}
    />
  )
  return (
    <div className="wide profile-227">
      <PageTitle title="Профиль" back />
      <div className="profile-cards">
        <div className="profile-main">
          <div className="panel profile-about">
            <Facts
              personal
              data={b.me.profile!}
              username={b.me.username}
              label={b.me.label}
              photo={b.me.photo}
            />
            {b.rights.admin && (
              <p className="profile-staff">
                {b.rights.senior ? 'Старший админ' : 'Админ'}
                {' Media Tech'}
              </p>
            )}
            {!active && b.me.profile?.org.includes('Media BMSTU') && !b.me.profile.unit?.length && (
              <Notice>Уточни свой отдел Media BMSTU при изменении профиля.</Notice>
            )}
            {!active && (
              <button
                type="button"
                className="textlink edit-profile"
                aria-label="Изменить данные"
                onClick={() => go('edit')}
              >
                Изменить профиль
              </button>
            )}
          </div>
          {active && <MyStatus />}
        </div>
        <section className="account-group profile-help">
          <h2>Помощь</h2>
          <div className="panel account-rows">
            {!!counts?.personal && inquiries}
            <Tile icon={MessageCircle} label="Задать вопрос" action={() => go('ask')} />
            {!counts?.personal && inquiries}
            <Tile icon={HelpCircle} label="Помощь и правила" action={openHelp} />
          </div>
        </section>
        <div className="panel stack profile-look">
          <h2>Оформление</h2>
          <ThemeSwitch />
          {b.rights.admin && (
            <details className="start-options">
              <summary>
                <span>
                  {b.phoneRole?.startsWith('me-') ? 'Стартовый экран на время примерки' : 'Стартовый экран'}
                  <small>{titles[b.me.start]}</small>
                </span>
                <ChevronDown size={18} aria-hidden="true" />
              </summary>
              <p>При обычном входе откроется выбранный раздел. Уведомления ведут сразу к нужной записи.</p>
              <div role="group" aria-label="Стартовый экран">
                {b.starts.map((k) => (
                  <button
                    type="button"
                    key={k}
                    disabled={busy}
                    aria-pressed={k === b.me.start}
                    onClick={() => {
                      if (k === b.me.start) return
                      void send(
                        '/me/preferences',
                        { version: b.me.version, start: k },
                        {
                          method: 'PUT',
                          message: b.phoneRole?.startsWith('me-')
                            ? 'До смены роли'
                            : 'Стартовый экран сохранён',
                        },
                      )
                    }}
                  >
                    {titles[k]}
                    {k === b.me.start && <Check size={18} aria-hidden="true" />}
                  </button>
                ))}
              </div>
            </details>
          )}
        </div>
        <div className="profile-access">
          <Access />
          {!active && <MyStatus />}
        </div>
        <div className="panel account-rows profile-options">
          <Tile icon={Bell} label="Уведомления" action={() => go('notification')} />
          <Tile icon={Bell} label="Напоминания о встречах" action={() => go('inbox')} />
          <Tile icon={BookOpen} label="Правила" action={() => go('rules')} />
          {demo && !reviewer && !b.phoneRole && (
            <a className="test-link" href="/">
              <LogOut size={18} />
              Другой тестовый аккаунт
            </a>
          )}
        </div>
      </div>
    </div>
  )
}

export function OtherAccount() {
  const { b, route, go } = useApp()
  const app = b.application
  if (route === 'status' && app)
    return (
      <div className="narrow stack">
        <PageTitle title={'Анкета №' + app.number} back />
        <div className="panel">
          <Status application={app} />
        </div>
      </div>
    )
  if (route === 'edit' || (route === 'correct' && app && app.status !== 'approved'))
    return (
      <div className="narrow stack">
        <PageTitle title={route === 'edit' ? 'Изменить данные' : 'Исправить запрос'} back />
        <div className="panel">
          <Editor
            scenario={route === 'edit' ? 'profile' : 'application-' + app!.number}
            application={route === 'edit' ? undefined : app!}
            change
          />
        </div>
      </div>
    )
  if (route === 'rules')
    return (
      <div className="narrow stack">
        <PageTitle title="Правила" back />
        <div className="panel">
          <Docs rules={b.rules} />
        </div>
      </div>
    )
  if (route === 'notification')
    return (
      <div className="narrow stack">
        <PageTitle title="Уведомления" back />
        {demo && <Notice>Здесь видны сообщения заглушки Telegram. Они остаются внутри стенда.</Notice>}
        <Button kind="secondary" onClick={() => go('inbox')}>
          Напоминания о встречах
        </Button>
        {b.inbox.length ? (
          b.inbox.map((m) => (
            <button
              type="button"
              key={m.id}
              className="panel stack tight my-status"
              onClick={() => go(m.route)}
            >
              <small>{date(m.at)}</small>
              <b>{m.message}</b>
            </button>
          ))
        ) : (
          <div className="panel empty">
            <Mascot pose="rest" />
            <h2>Пока нет сообщений</h2>
          </div>
        )}
      </div>
    )
  return <Profile />
}

type Overview = {
  date: string
  issue: number
  receive: number
  pending: number
  correction: number
  approved: number
}
const stages = [
  ['pending', 'На проверке'],
  ['correction', 'На доработке'],
  ['approved', 'Согласованы'],
] as const

export function Admin() {
  const { b, go } = useApp()
  const { data, error, retry } = useLoad<Overview>('/tasks/overview', b.revision + ':' + day(b.now))
  const senior = b.rights.senior
  return (
    <div className="wide admin-227">
      <PageTitle title="Админка">
        <button type="button" className="admin-alerts" onClick={() => go('notification')}>
          <Bell size={20} />
          Уведомления
        </button>
      </PageTitle>
      {error && (
        <Notice tone="error">
          {error}{' '}
          <button type="button" className="textlink" onClick={retry}>
            Повторить
          </button>
        </Notice>
      )}
      <div className="admin-numbers">
        <section className="admin-today">
          <h2>Сегодня</h2>
          <div>
            {(
              [
                ['issue', 'К выдаче', ShoppingBag],
                ['receive', 'К приёму', Check],
              ] as const
            ).map(([key, title, Icon]) => (
              <button
                type="button"
                key={key}
                disabled={!data}
                onClick={() => {
                  if (data) go('day/' + data.date + '/' + key)
                }}
              >
                <Icon size={20} />
                <span>
                  {title} · {data?.[key] ?? '…'}
                </span>
                <ChevronRight size={16} />
              </button>
            ))}
          </div>
        </section>
        <section>
          <div className="admin-register">
            <h2>Заявки на технику</h2>
            <button type="button" className="textlink" onClick={() => go('orders')}>
              Все заявки
              <ChevronRight size={16} />
            </button>
          </div>
          <div className="admin-stats panel">
            {stages.map(([id, label]) => (
              <button type="button" key={id} onClick={() => go('orders/' + id)}>
                <b>{data?.[id] ?? '…'}</b>
                <span>{label}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
      <div className="admin-groups">
        <section className="account-group">
          <h2>Задачи админов</h2>
          <div className="panel account-rows">
            <Tile icon={CalendarRange} label="Расписание" action={() => go('day')} />
            <Tile icon={Clock3} label="Я в рубке" action={() => go('desk')} />
          </div>
        </section>
        <section className="account-group">
          <h2>Люди</h2>
          <div className="panel account-rows">
            {senior && <Tile icon={ClipboardCheck} label="Проверка анкет" action={() => go('queue')} />}
            <Tile icon={Users} label="Участники" action={() => go('people')} />
            <Tile icon={MessagesSquare} label="Переписки и обращения" action={() => go('talk')} />
            {senior && <Tile icon={RefreshCcw} label="Сверка с таблицей" action={() => go('sync')} />}
          </div>
        </section>
        <section className="account-group">
          <h2>Ресурсы</h2>
          <div className="panel account-rows">
            <Tile icon={Boxes} label="Состояние техники" action={() => go('state')} />
            <Tile icon={Contact} label="Реестр и паспорта" action={() => go('inventory')} />
            {senior && (
              <>
                <Tile icon={CalendarClock} label="График и студии" action={() => go('schedule')} />
                <Tile icon={Layers3} label="Общие наборы" action={() => go('kits')} />
              </>
            )}
          </div>
        </section>
        <section className="account-group">
          <h2>Управление</h2>
          <div className="panel account-rows">
            <Tile icon={TriangleAlert} label="Проблемы" action={() => go('problems')} />
            <Tile icon={Search} label="Поиск по Админке" action={() => go('search')} />
            {senior && (
              <>
                <Tile icon={ClipboardList} label="Правила передачи" action={() => go('work-settings')} />
                <Tile icon={RadioTower} label="Рассылки" action={() => go('broadcasts')} />
                <Tile icon={ChartColumn} label="Статистика и баллы" action={() => go('reports')} />
                <Tile icon={Bell} label="Напоминания и доставка" action={() => go('reminders')} />
                <Tile icon={Settings2} label="Настройки" action={() => go('settings')} />
              </>
            )}
          </div>
        </section>
        <section className="account-group">
          <h2>Личные настройки</h2>
          <div className="panel account-rows">
            <Tile icon={CalendarDays} label="Мои задачи" action={() => go('tasks')} />
            <Tile icon={Bell} label="Личная сводка" action={() => go('digest')} />
            <Tile
              icon={LayoutDashboard}
              label="Стартовый экран"
              caption={titles[b.me.start]}
              action={() => go('profile')}
            />
          </div>
        </section>
        {senior && (
          <section className="account-group">
            <h2>Обслуживание</h2>
            <div className="panel stack">
              {b.training && demo && !reviewer && (
                <Tile icon={Clock3} label="Учебные часы" action={() => go('training')} />
              )}
              <Backup />
              <Button onClick={() => go('sync/check')}>
                <RefreshCcw size={19} />
                Перепроверить пользователей
              </Button>
            </div>
          </section>
        )}
      </div>
    </div>
  )
}
