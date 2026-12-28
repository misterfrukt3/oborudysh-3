import type { ReactNode } from 'react'
import { ArrowLeftRight, CalendarClock, Check, ChevronRight, FlaskConical, UserRound } from 'lucide-react'
import { Modal, useApp } from './ui'
import './phoneRoles.css'

const profiles: Record<string, [string, string]> = {
  self: ['Мой профиль', 'Личная анкета в тестовом боте'],
  member: ['София', 'Активист'],
  trainee: ['Вера', 'Стажёр'],
  manual: ['Марта', 'СО/ССФ'],
  head: ['Саша', 'Глава'],
  admin: ['Ольга', 'Администратор'],
  tech: ['Марк', 'Админ Media Tech'],
  senior: ['Ирина', 'Старший администратор'],
  second: ['Максим', 'Второй старший'],
  anna: ['Анна', 'Спорная анкета'],
  auto: ['Юрий', 'Надёжное совпадение'],
  nick: ['Полина', 'Совпал только ник'],
  duplicate: ['Лев', 'Две строки с одним ID'],
  new: ['Илья', 'Ручная регистрация'],
  missing: ['Яна', 'Нет имени пользователя'],
  expired: ['Просроченный вход', 'Проверить срок подписи'],
}
export function PhoneFrame({ children }: { children: ReactNode }) {
  const { b, busy, openRoles } = useApp()
  const alias = b.phoneRole
  if (!alias) return <>{children}</>
  const [name, label] = profiles[alias]
  const personal = alias === 'self'
  const currentRole = b.rights.senior
    ? 'Старший'
    : b.rights.admin
      ? b.me.mediaTech
        ? 'Админ Media Tech'
        : 'Администратор'
      : b.me.verified
        ? b.me.label
        : label
  return (
    <div className="phone-frame" data-phone-role={alias}>
      <button
        className="role-bar"
        aria-label="Сменить роль"
        aria-describedby="active-phone-profile"
        aria-haspopup="dialog"
        type="button"
        disabled={busy}
        onClick={openRoles}
      >
        {personal ? <UserRound size={17} /> : <FlaskConical size={17} />}
        <span id="active-phone-profile">
          {name}
          {!personal && ' · ' + currentRole}
        </span>
        <strong>Сменить роль</strong>
        <ArrowLeftRight size={16} />
      </button>
      <div className="phone-page">{children}</div>
    </div>
  )
}

export type PreviousRole = { alias: string; route?: string }
export function PhoneRoles({
  close,
  error,
  previous,
}: {
  close: () => void
  error: string
  previous?: PreviousRole
}) {
  const { b, busy, route, switchRole } = useApp()
  const item = (id: string) => {
    const [name, role] = profiles[id]
    const current = b.phoneRole === id
    return (
      <button
        key={id}
        type="button"
        data-actor={id}
        disabled={busy}
        aria-pressed={current}
        onClick={() => (current ? close() : void switchRole(id))}
      >
        <span aria-hidden="true" className="role-initial">
          {id === 'self' ? <UserRound size={18} /> : id === 'expired' ? '!' : name[0]}
        </span>
        <span>
          <b>{name}</b>
          <small>{role}</small>
        </span>
        {current ? <Check size={19} /> : <ChevronRight size={17} />}
      </button>
    )
  }
  const booking = /^booking\/(\d+)$/.exec(route)
  const review = b.application?.status === 'pending' && b.application.number
  const group = (title: string, ids: string[]) => (
    <section>
      <h3>{title}</h3>
      <div className="role-list">{ids.map(item)}</div>
    </section>
  )
  return (
    <Modal title="Тестовые роли" close={close}>
      <div className="role-options" aria-busy={busy}>
        {error && <div role="alert">{error}</div>}
        <div className="role-list">{item('self')}</div>
        {previous && (
          <button
            type="button"
            className="role-shortcut"
            disabled={busy}
            onClick={() => void switchRole(previous.alias, previous.route)}
          >
            <ArrowLeftRight size={17} /> Вернуться · {profiles[previous.alias][0]}{' '}
            <ChevronRight size={18} />
          </button>
        )}
        <p>У учебных профилей общие заявки. Личная анкета и брони хранятся отдельно.</p>
        {b.phoneRole !== 'self' && !b.rights.senior && (booking || review) && (
          <button
            type="button"
            disabled={busy}
            className="role-shortcut"
            onClick={() => void switchRole('senior', booking ? route : 'review/' + review)}
          >
            {booking ? 'Открыть бронь' : 'Анкета №' + review} у старшего <ChevronRight size={18} />
          </button>
        )}
        {group('Участники', ['member', 'trainee', 'manual', 'head'])}
        {group('Команда', ['admin', 'tech', 'senior', 'second'])}
        {group('Регистрация и вход', ['anna', 'auto', 'nick', 'duplicate', 'new', 'missing', 'expired'])}
        <button
          type="button"
          disabled={busy}
          className="role-shortcut"
          onClick={() => void switchRole('senior', 'training')}
        >
          <CalendarClock size={19} /> Учебные часы и сброс <ChevronRight size={18} />
        </button>
      </div>
    </Modal>
  )
}
