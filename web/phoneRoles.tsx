import { useState, type ReactNode } from 'react'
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
const levels = [
  ['me-trainee', 'Стажёр'],
  ['me-manual', 'ССФ'],
  ['me-member', 'Активист'],
  ['me-head', 'Глава'],
]
const staff = [
  ['me-admin', 'Админ'],
  ['me-senior', 'Старший админ'],
]
function myRole(alias: string) {
  if (alias === 'me-tech') return 'Админ Media Tech'
  if (alias === 'me-senior-tech') return 'Старший админ Media Tech'
  return [...levels, ...staff].find(([name]) => name === alias)?.[1]
}

export function PhoneFrame({ children }: { children: ReactNode }) {
  const { b } = useApp()
  if (!b.phoneRole || b.stage === 'member') return <>{children}</>
  return (
    <div className="phone-frame" data-phone-role={b.phoneRole}>
      <PhoneSwitch />
      <div className="phone-page">{children}</div>
    </div>
  )
}

export function PhoneSwitch({ inline = false }: { inline?: boolean }) {
  const { b, busy, openRoles } = useApp()
  const alias = b.phoneRole
  if (!alias) return null
  const mine = myRole(alias)
  const [name, label] = profiles[alias] || profiles.self
  const personal = alias === 'self' || !!mine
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
    <button
      className={inline ? 'inline-roles' : 'role-bar'}
      aria-label="Сменить роль"
      aria-describedby="active-phone-profile"
      aria-haspopup="dialog"
      type="button"
      disabled={busy}
      onClick={openRoles}
    >
      {!inline && (personal ? <UserRound size={17} /> : <FlaskConical size={17} />)}
      <span id="active-phone-profile" className={inline && alias === 'self' ? 'sr-only-227' : undefined}>
        {mine || name}
        {!personal && ' · ' + currentRole}
      </span>
      {(!inline || alias === 'self') && <strong>Сменить роль</strong>}
      <ArrowLeftRight size={16} />
    </button>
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
  const [characters, setCharacters] = useState(false)
  const alias = b.phoneRole!
  const trying = myRole(alias)
  const mainProfile = !b.training && b.rights.member && (alias === 'self' || trying)
  const groupButtons = (title: string, rows: string[][]) => (
    <section>
      <h3>{title}</h3>
      <div className="try-grid">
        {rows.map(([id, name]) => {
          const selected =
            id === alias ||
            (id === 'me-admin' && alias === 'me-tech') ||
            (id === 'me-senior' && alias === 'me-senior-tech')
          return (
            <button
              key={id}
              type="button"
              disabled={busy}
              data-actor={id}
              aria-pressed={selected}
              onClick={() => (selected ? close() : void switchRole(id))}
            >
              {name}
            </button>
          )
        })}
      </div>
    </section>
  )
  if (mainProfile && !characters) {
    const senior = b.rights.senior
    const tech = b.me.mediaTech
    const adminType = senior ? 'me-senior' : 'me-admin'
    const techType = senior ? 'me-senior-tech' : 'me-tech'
    const current = b.rights.admin
      ? (senior ? 'Старший админ' : 'Админ') + (tech ? ' Media Tech' : '')
      : b.me.label === 'СО/ССФ'
        ? 'ССФ'
        : b.me.label
    return (
      <Modal title="Тестовые роли" close={close}>
        <div className="role-options" aria-busy={busy}>
          {error && <div role="alert">{error}</div>}
          <div className="try-owner">
            <UserRound size={19} />
            <strong>
              {b.me.profile?.first} · {trying || current}
            </strong>
          </div>
          {groupButtons('Допуск', levels)}
          {groupButtons('Админы', staff)}
          {b.rights.admin && (
            <button
              type="button"
              role="switch"
              aria-checked={tech}
              disabled={busy}
              className="try-tech"
              onClick={() => void switchRole(tech ? adminType : techType)}
            >
              Media Tech <span aria-hidden="true" />
            </button>
          )}
          <p>Меняются права в этом окне. Твои заявки и действия в тестовом боте сохраняются.</p>
          {trying && (
            <button
              className="button secondary"
              type="button"
              data-actor="self"
              disabled={busy}
              onClick={() => void switchRole('self')}
            >
              Вернуть мои права
            </button>
          )}
          <button type="button" className="try-others" disabled={busy} onClick={() => setCharacters(true)}>
            Сценарии с другими людьми <ChevronRight size={17} />
          </button>
        </div>
      </Modal>
    )
  }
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
        {mainProfile && (
          <button
            type="button"
            className="role-shortcut"
            disabled={busy}
            onClick={() => setCharacters(false)}
          >
            К моим ролям <ChevronRight size={18} />
          </button>
        )}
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
        {b.training && !b.rights.senior && (booking || review) && (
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
