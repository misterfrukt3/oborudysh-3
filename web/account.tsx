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
  ChevronRight,
  CircleCheck,
  ClipboardCheck,
  FilePenLine,
  HelpCircle,
  KeyRound,
  LayoutDashboard,
  LogOut,
  MessageCircle,
  RefreshCcw,
  Settings2,
  ShieldCheck,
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
  Tag,
  ThemeSwitch,
  titles,
  useApp,
} from './ui'
import { Status, StatusTag } from './entry'
import { Editor } from './forms'
import { Backup } from './backup'
import { StartBooking, BookingSummary } from './bookingHome'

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
        <Tag>{b.me.label}</Tag>
        {b.me.staff !== 'none' && <Tag>{staffName[b.me.staff]}</Tag>}
        {b.me.mediaTech && <Tag>Админ Media Tech</Tag>}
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
  return (
    <div className="wide stack">
      <PageTitle title="Главная" />
      {b.config.service.mode === 'pause' && <Notice>{b.config.service.reason}</Notice>}
      <div className="cols home-columns">
        <div className="stack">
          <StartBooking />
        </div>
        <div className="stack">
          <BookingSummary />
          <section className="panel hero">
            <div>
              <span className="tag good">
                <ShieldCheck size={16} />
                Профиль подтверждён
              </span>
              <h2>{b.me.profile?.first}, всё готово!</h2>
              <p>Данные проверены. Здесь можно уточнить доступ и изменить профиль.</p>
              <Button kind="white" onClick={() => go('profile')} arrow>
                Мой профиль
              </Button>
            </div>
            <Mascot pose="check" />
          </section>
          <MyStatus />
          {b.rights.admin && (
            <div className="panel stack">
              <h2>Рабочий раздел</h2>
              <Tile icon={CalendarDays} label="План на день" action={() => go('day')} />
              <Tile icon={ClipboardList} label="Задачи админов" action={() => go('tasks')} />
              {b.rights.senior && (
                <Tile
                  icon={ClipboardCheck}
                  label="Проверка анкет"
                  caption="Запросы на регистрацию и изменение профиля"
                  action={() => go('queue')}
                />
              )}
              <Tile icon={Users} label="Пользователи" action={() => go('people')} />
            </div>
          )}
          <div className="panel stack">
            <h2>Полезное</h2>
            {b.training && demo && !reviewer && (
              <Tile
                icon={MessagesSquare}
                label="Команды тестового бота"
                caption="Без отправки в Telegram"
                action={() => go('sim')}
              />
            )}
            <Tile
              icon={BookOpen}
              label="Правила"
              caption="Техника, студии 626 и 628"
              action={() => go('rules')}
            />
            <Tile
              icon={MessageCircle}
              label="Помощь"
              caption="Ответы и контакты для связи"
              action={openHelp}
            />
            <Tile
              icon={Bell}
              label="Уведомления"
              caption={demo ? 'Тестовый входящий ящик' : 'Решения по анкете и доступу'}
              action={() => go('notification')}
            />
          </div>
          <Access />
        </div>
      </div>
    </div>
  )
}

export function Profile() {
  const { b, go, openHelp, send } = useApp()
  const active = b.application && ['pending', 'correction'].includes(b.application.status)
  return (
    <div className="wide stack">
      <PageTitle title="Профиль" back />
      <div className="cols">
        <div className="stack">
          <div className="panel stack">
            <Facts data={b.me.profile!} username={b.me.username} label={b.me.label} photo={b.me.photo} />
            <div className="statusline">
              <ShieldCheck size={17} />
              {b.me.source === 'sheet' ? 'Подтверждено по таблице' : 'Проверено старшим'}
            </div>
            {!active && b.me.profile?.org.includes('Media BMSTU') && !b.me.profile.unit?.length && (
              <Notice>Уточни свой отдел Media BMSTU в разделе «Изменить данные».</Notice>
            )}
            {!active && (
              <Button kind="secondary" onClick={() => go('edit')}>
                <FilePenLine size={17} />
                Изменить данные
              </Button>
            )}
          </div>
          <MyStatus />
          <Access />
        </div>
        <div className="stack">
          <div className="panel stack">
            <h2>Оформление</h2>
            <ThemeSwitch />
            {b.rights.admin && (
              <label className="field">
                {b.phoneRole?.startsWith('me-') ? 'Стартовый экран на время примерки' : 'Стартовый экран'}
                <select
                  value={b.me.start}
                  onChange={(e) =>
                    void send(
                      '/me/preferences',
                      { version: b.me.version, start: e.target.value },
                      {
                        method: 'PUT',
                        message: b.phoneRole?.startsWith('me-')
                          ? 'До смены роли'
                          : 'Стартовый экран сохранён',
                      },
                    )
                  }
                >
                  {b.starts.map((k) => (
                    <option value={k} key={k}>
                      {titles[k]}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <div className="panel stack tight">
            <Tile icon={Bell} label="Уведомления" action={() => go('notification')} />
            <Tile icon={Bell} label="Напоминания о встречах" action={() => go('inbox')} />
            <Tile icon={BookOpen} label="Правила" action={() => go('rules')} />
            <Tile icon={HelpCircle} label="Помощь" action={openHelp} />
            <Tile icon={MessageCircle} label="Задать вопрос" action={() => go('ask')} />
            {demo && !reviewer && !b.phoneRole && (
              <a className="test-link" href="/">
                <LogOut size={18} />
                Другой тестовый аккаунт
              </a>
            )}
          </div>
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

export function Admin() {
  const { b, go } = useApp()
  return (
    <div className="wide stack">
      <PageTitle title="Админка">
        <Tag>{staffName[b.me.staff]}</Tag>
      </PageTitle>
      <div className="cols">
        <div className="stack">
          <div className="panel stack">
            <h2>Заявки и встречи</h2>
            <Tile icon={CalendarDays} label="План на день" action={() => go('day')} />
            <Tile icon={ClipboardList} label="Задачи админов" action={() => go('tasks')} />
            <Tile icon={Clock3} label="Я в рубке" action={() => go('desk')} />
            <Tile icon={Layers3} label="Все заявки" action={() => go('orders')} />
            <Tile icon={CalendarRange} label="Неделя" action={() => go('week')} />
            <Tile icon={Search} label="Поиск по Админке" action={() => go('search')} />
            <Tile icon={MessagesSquare} label="Обращения и переписки" action={() => go('talk/inbox')} />
          </div>
          <div className="panel stack">
            <h2>Люди</h2>
            {b.rights.senior && (
              <Tile
                icon={ClipboardCheck}
                label="Проверка анкет"
                caption="Сначала те, кто ждёт дольше"
                action={() => go('queue')}
              />
            )}
            <Tile
              icon={Users}
              label="Пользователи"
              caption={b.rights.senior ? 'Уровни, права и ограничения' : 'Подтверждённые участники'}
              action={() => go('people')}
            />
            {b.rights.senior && (
              <Tile
                icon={RefreshCcw}
                label="Сверка с таблицей"
                caption="Изменения и расхождения"
                action={() => go('sync')}
              />
            )}
          </div>
        </div>
        <div className="stack">
          <div className="panel stack">
            <h2>Техника и студии</h2>
            <Tile icon={Boxes} label="Состояние техники" action={() => go('state')} />
            <Tile icon={Contact} label="Реестр и паспорта" action={() => go('inventory')} />
            <Tile icon={TriangleAlert} label="Проблемы" action={() => go('problems')} />
          </div>
          {b.rights.senior && (
            <div className="panel stack">
              <h2>Управление</h2>
              <Tile icon={CalendarClock} label="График и студии" action={() => go('schedule')} />
              <Tile icon={ClipboardList} label="Правила передачи" action={() => go('work-settings')} />
              <Tile icon={Layers3} label="Общие наборы" action={() => go('kits')} />
              <Tile icon={RadioTower} label="Рассылки" action={() => go('broadcasts')} />
              <Tile icon={ChartColumn} label="Статистика и баллы" action={() => go('reports')} />
              <Tile icon={Bell} label="Напоминания и доставка" action={() => go('reminders')} />
              <Tile
                icon={Settings2}
                label="Настройки"
                caption="Регистрация, правила, контакты и сверка"
                action={() => go('settings')}
              />
              {b.training && demo && !reviewer && (
                <Tile
                  icon={Clock3}
                  label="Учебные часы"
                  caption="Выдача, просрочка и сводки"
                  action={() => go('training')}
                />
              )}
              <Backup />
              <Button onClick={() => go('sync/check')}>
                <RefreshCcw size={19} />
                Перепроверить пользователей
              </Button>
            </div>
          )}
          <div className="panel stack">
            <h2>Личные настройки</h2>
            <Tile icon={Bell} label="Личная сводка" action={() => go('digest')} />
            <Tile
              icon={LayoutDashboard}
              label="Стартовый экран"
              caption={titles[b.me.start]}
              action={() => go('profile')}
            />
          </div>
        </div>
      </div>
    </div>
  )
}
