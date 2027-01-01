import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { PhoneFrame, PhoneRoles, PhoneSwitch, type PreviousRole } from './phoneRoles'
import { saveBeforeSwitch, tabKey } from './tabStorage'
import { settingsPath } from './settingsRoutes'
import { createRoot } from 'react-dom/client'
import {
  ArrowRight,
  ChevronRight,
  Home as HomeIcon,
  BriefcaseBusiness,
  CalendarDays,
  Moon,
  Sun,
  RefreshCw,
  ArrowUpRight,
  FlaskConical,
} from 'lucide-react'
import {
  actor,
  localClient,
  choosePhoneRole,
  activatePhone,
  personalSession,
  type RoleSession,
  asError,
  command,
  connect,
  confirmedAfterReload,
  currentRoute as hash,
  demo,
  reviewer,
  read,
  tg,
  ApiError,
} from './api'
import { Avatar, Brand, Button, Ctx, date, levelName, Loading, Mascot, Modal, ThemeSwitch } from './ui'
import { day, local } from './bookingTypes'
import { Admin, Home, OtherAccount } from './account'
import { BookingLayouts } from './bookingHome'
import { Entry } from './entry'
import type { Boot, Command, Shell } from './types'
import { HelpDialog } from './ui'
import { LaunchScreen, BookingSent } from './mascot227'
import './style.css'
import './rental.css'
import './pilot227.css'
import './home227.css'
import './account227.css'
import { bindMotion, endColorTransition } from './motion227'
import './motion227.css'
import { clearFilters, forgetRouteFilters, useInputLimits } from './fields'
const SimCommands = lazy(() => import('./simCommands'))
const Training = lazy(() => import('./training'))
const Rental = lazy(() => import('./rental'))
const Inventory = lazy(() => import('./inventory'))
const Talk = lazy(() => import('./talk'))
const Work = lazy(() => import('./work'))
const Tasks = lazy(() => import('./tasks'))
const Reports = lazy(() => import('./reports'))
const Visit = lazy(() => import('./visit'))
const visitPath = /^visit\/[1-9]\d{0,15}\/(arrival|rules|delay|submit|dispute)\/[1-9]\d{0,15}$/
const talkPath = /^(ask(\/\d+)?|talk(\/(\d+|mine|inbox))?|chat\/\d+|broadcasts)$/
const workPath = /^(work\/\d+|problems(\/\d+)?|work-settings)$/
const taskPath =
  /^(day(\/\d{4}-\d\d-\d\d(\/(\d+|issue|receive))?)?|tasks(\/\d{4}-\d\d-\d\d)?|desk|week|state|orders(\/(decisions|first|repeat|check|priority|unclaimed|pending|correction|approved))?|search(\/person\/\d+)?|board)$/
const reportPath = /^(reports|scores|digest|deliveries|reminders|inbox)$/
const rentPath =
  /^(catalog|gear-time|gear-cart|gear-details|kits|model\/\d+|studio\/(626|628)(\/details)?|mine|archive|booking\/\d+|amend\/\d+(?:\/time)?|schedule(\/(equipment|626|628))?)$/
const publicTalk = /^(ask|talk(\/(mine|\d+))?)$/
const staffArea =
  /^(queue|review|people|settings|sync|schedule|training|admin|inventory|reports|scores|tasks|orders|desk|day|deliveries|reminders|digest|week|state|search|problems|work-settings|broadcasts)(\/|$)/
function extra(route: string) {
  if (visitPath.test(route)) return <Visit key={route} />
  if (route === 'sim') return <SimCommands />
  if (route === 'training') return <Training />
  if (talkPath.test(route)) return <Talk />
  if (workPath.test(route)) return <Work key={route} />
  if (taskPath.test(route)) return <Tasks />
  if (reportPath.test(route)) return <Reports />
  if (route.startsWith('inventory')) return <Inventory />
  if (rentPath.test(route)) return <Rental />
  return null
}

const Queue = lazy(() => import('./review').then((m) => ({ default: m.Queue })))
const People = lazy(() => import('./people'))
const Settings = lazy(() => import('./settings'))
const Sync = lazy(() => import('./sync'))

// Guard physical repeats at the *same* location, never a global cooldown between different controls.
const previous = { at: -1000, x: 0, y: 0, element: null as Element | null, action: '' }
// A press started during a transition stays blocked through its click, even if held.
let blockedPointer: number | null = null
function guard(e: MouseEvent) {
  if (e.type === 'click' && e.detail === 0) return
  if (e.type === 'pointerdown') blockedPointer = null
  const held = blockedPointer !== null && (!('pointerId' in e) || e.pointerId === blockedPointer)
  if (e.type === 'click') blockedPointer = null
  const hit = (e.target as Element)?.closest('button,a,label,input,textarea,select,summary,[role=button]')
  // A native label click also dispatches a second click on its associated control.
  // Both belong to the same user action, even in a touch WebView where detail is 1.
  const target = hit instanceof HTMLLabelElement && hit.control ? hit.control : hit
  if (!target) return
  const action = target.getAttribute('aria-label') || target.textContent || ''
  const time = performance.now()
  if (
    held ||
    (time - previous.at < 420 &&
      Math.hypot(previous.x - e.clientX, previous.y - e.clientY) < 24 &&
      (target !== previous.element || action !== previous.action))
  ) {
    if (e.type === 'pointerdown') blockedPointer = (e as PointerEvent).pointerId
    e.preventDefault()
    e.stopImmediatePropagation()
    if (document.activeElement === target)
      document.querySelector<HTMLElement>('dialog[open] h2,main h1')?.focus({ preventScroll: true })
    return
  }
  if (e.type === 'click')
    Object.assign(previous, { at: time, x: e.clientX, y: e.clientY, element: target, action })
}
// Virtual keyboards and paste can edit a field without a keydown. A press
// after an actual edit is a new intent, even at the previous button's position.
document.addEventListener(
  'input',
  (event) => {
    const field = event.target
    if (
      event.isTrusted &&
      blockedPointer === null &&
      (field instanceof HTMLTextAreaElement ||
        (field instanceof HTMLInputElement &&
          ['text', 'search', 'tel', 'number', 'time', 'date'].includes(field.type)))
    ) {
      previous.element = null
      previous.at = -1000
    }
  },
  true,
)
document.addEventListener('pointerdown', guard, true)
document.addEventListener(
  'pointercancel',
  (e) => {
    if (blockedPointer === e.pointerId) blockedPointer = null
  },
  true,
)
document.addEventListener('mousedown', guard, true)
document.addEventListener('click', guard, true)
// Count from the actual transition, even if a slow server took longer than the guard window.
new MutationObserver((changes) => {
  if (
    previous.element &&
    changes.some(
      (m) =>
        (m.type === 'attributes' &&
          (m.attributeName === 'data-screen' ||
            m.attributeName === 'data-step' ||
            m.target instanceof HTMLDialogElement)) ||
        Array.from(m.addedNodes).some(
          (n) =>
            n instanceof Element &&
            (n.matches('dialog[open],[data-screen],[data-step]') ||
              !!n.querySelector('dialog[open],[data-screen],[data-step]')),
        ),
    )
  )
    previous.at = performance.now()
}).observe(document.body, {
  subtree: true,
  attributes: true,
  attributeFilter: ['data-screen', 'data-step', 'open'],
  childList: true,
})
document.addEventListener(
  'keydown',
  (e) => {
    if (!e.repeat) {
      blockedPointer = null
      previous.element = null
      previous.at = -1000
    }
    if (
      e.repeat &&
      (e.key === 'Enter' || e.key === ' ') &&
      !(e.target instanceof HTMLTextAreaElement) &&
      !(e.target instanceof HTMLInputElement && e.key === ' ')
    ) {
      e.preventDefault()
      e.stopImmediatePropagation()
    }
  },
  true,
)

function readTheme() {
  try {
    return localStorage.getItem('ob3.theme') || 'auto'
  } catch {
    return 'auto'
  }
}
function applyTheme(v: string) {
  const theme =
    v === 'auto'
      ? tg?.colorScheme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
      : v
  if (document.documentElement.dataset.theme !== theme) endColorTransition()
  document.documentElement.dataset.theme = theme
  document.documentElement.style.colorScheme = theme
  return theme
}
applyTheme(readTheme())
function useTheme() {
  const [theme, set] = useState(readTheme)
  const [, syncIcon] = useState(document.documentElement.dataset.theme)
  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)')
    const update = () => syncIcon(applyTheme(theme))
    update()
    media.addEventListener('change', update)
    tg?.onEvent?.('themeChanged', update)
    return () => {
      media.removeEventListener('change', update)
      tg?.offEvent?.('themeChanged', update)
    }
  }, [theme])
  const setTheme = (value: string) => {
    applyTheme(value)
    set(value)
    try {
      localStorage.setItem('ob3.theme', value)
    } catch {
      /* per-view only */
    }
  }
  return { theme, setTheme }
}
function viewport() {
  const v = window.visualViewport
  const root = document.documentElement
  const el = document.activeElement
  const editing = el?.matches('input:not([type=radio]):not([type=checkbox]),textarea,select')
  const h = Math.round(
    Math.min(window.innerHeight, v?.height || Infinity, tg?.viewportStableHeight || Infinity),
  )
  root.style.setProperty('--vh', h + 'px')
  root.style.setProperty('--offset', (v?.offsetTop || 0) + 'px')
  for (const d of ['top', 'right', 'bottom', 'left'])
    root.style.setProperty(
      '--tg-' + d,
      (tg?.safeAreaInset?.[d] || 0) + (tg?.contentSafeAreaInset?.[d] || 0) + 'px',
    )
  root.classList.toggle('typing', !!editing)
  if (editing && el instanceof HTMLElement)
    requestAnimationFrame(() => {
      if (document.activeElement !== el) return
      const box = el.getBoundingClientRect()
      if (box.bottom > h - 80 || box.top < 65) el.scrollIntoView({ block: 'center', behavior: 'instant' })
    })
}
for (const ev of ['resize', 'orientationchange', 'focusin', 'focusout'])
  window.addEventListener(ev, () => requestAnimationFrame(viewport))
for (const ev of ['viewportChanged', 'safeAreaChanged', 'contentSafeAreaChanged', 'fullscreenChanged'])
  tg?.onEvent?.(ev, viewport)
window.visualViewport?.addEventListener('resize', viewport)
window.visualViewport?.addEventListener('scroll', viewport)
viewport()

function Landing({ toggle }: { toggle: () => void }) {
  const roles = [
    ['anna', 'Анна', 'Первый вход и спорная анкета', 'А'],
    ['senior', 'Ирина', 'Старший · проверка анкет', 'И'],
    ['second', 'Максим', 'Второй старший · отзыв прав', 'М'],
    ['auto', 'Юрий', 'Надёжное совпадение', 'Ю'],
    ['nick', 'Полина', 'Совпал только ник', 'П'],
    ['new', 'Илья', 'Ручная регистрация', 'И'],
    ['duplicate', 'Лев', 'Две строки с одним ID', 'Л'],
    ['missing', 'Яна', 'Нет имени пользователя', 'Я'],
    ['member', 'София', 'Активист · Видео', 'С'],
    ['head', 'Саша', 'Глава', 'С'],
    ['admin', 'Ольга', 'Админ Media Tech', 'О'],
    ['tech', 'Марк', 'Админ Media Tech', 'М'],
    ['manual', 'Марта', 'Подтверждена вручную', 'М'],
    ['expired', 'Просроченный вход', 'Проверка срока подписи', '!'],
  ]
  const url = (name: string) =>
    '/?as=' + name + (location.hash || (['senior', 'second'].includes(name) ? '#queue' : ''))
  return (
    <main className="landing">
      <div className="landing-inner">
        <header className="row">
          <Brand />
          <button className="round" aria-label="Сменить тему" onClick={toggle}>
            {document.documentElement.dataset.theme === 'dark' ? <Sun /> : <Moon />}
          </button>
        </header>
        <div className="landing-hero">
          <div>
            <span className="overline">
              <FlaskConical size={16} />
              Локальный стенд · 3.0
            </span>
            <h1>
              Съёмка
              <br />в Media BMSTU
            </h1>
            <p>
              Подбери технику, забронируй студию и проверь путь заявки с двух сторон. Для регистрации с нуля
              выбери Анну.
            </p>
            <div className="toolbar">
              <a className="button white" href={url('member')}>
                Открыть как участник
                <ArrowRight size={19} />
              </a>
              <a className="button ghost" href="/?as=senior#admin" target="_blank" rel="noopener">
                Открыть у старшего
                <ArrowUpRight size={17} />
              </a>
            </div>
          </div>
          <div className="landing-scene">
            <Mascot />
          </div>
        </div>
        <div className="row wrap">
          <h2>Тестовые аккаунты</h2>
          <p className="muted">Данные вымышлены. Отправки в Telegram отключены.</p>
        </div>
        <div className="toolbar tours">
          <a className="button secondary" href="/guide/">
            Как проходит регистрация
          </a>
          <a className="button secondary" href="/pilot/">
            Как забронировать
          </a>
          <a className="button secondary" href="/?as=senior#sim">
            Команды тестового бота
          </a>
          <a className="button secondary" href="/?as=senior#training">
            Учебные часы
          </a>
        </div>
        <div className="role-list">
          {roles.map(([id, n, label, avatar]) => (
            <a href={url(id)} key={id} className="tile">
              <span className="avatar">{avatar}</span>
              <span>
                <b>{n}</b>
                <small>{label}</small>
              </span>
              <ChevronRight size={19} />
            </a>
          ))}
        </div>
      </div>
    </main>
  )
}

function Splash({ error, retry }: { error: ApiError; retry: () => void }) {
  const bot = document.documentElement.dataset.bot || ''
  const botLink = /^[a-zA-Z0-9_]{5,32}$/.test(bot) ? 'https://t.me/' + bot : ''
  return (
    <main className="splash">
      <Brand />
      <Mascot pose="down" />
      <h1>Вход не выполнен</h1>
      <p>{error.message}</p>
      <small>
        Код {error.code} {error.requestId}
      </small>
      <Button onClick={retry}>
        <RefreshCw size={18} />
        Попробовать снова
      </Button>
      {demo ? (
        <a href="/" className="textlink">
          К тестовым аккаунтам
        </a>
      ) : !tg?.initData && botLink ? (
        <a className="button secondary" href={botLink} rel="noreferrer">
          Перейти в чат бота
        </a>
      ) : (
        <Button kind="secondary" onClick={() => tg?.close?.()}>
          Вернуться в чат бота
        </Button>
      )}
    </main>
  )
}

function safeRoute(b: Boot, want: string): string {
  const a = b.application
  if (want === 'sim' && b.training && demo && !reviewer) return 'sim'
  if (publicTalk.test(want)) return want
  if (/^work\/\d+$/.test(want) && b.stage !== 'maintenance' && b.me.verified) return want
  if (b.stage !== 'member')
    return b.stage === 'waiting' && want === 'correct' && a?.status !== 'approved' ? 'correct' : 'entry'
  if (want === 'training') return b.training && demo && !reviewer && b.rights.senior ? 'training' : 'home'
  if (!want || want === 'entry') return b.me.start
  if (want === 'orders/decisions') return b.rights.senior ? want : 'home'
  if (
    settingsPath(want) ||
    /^(schedule(\/(equipment|626|628))?|work-settings|broadcasts|reports|scores|deliveries|reminders)$/.test(
      want,
    )
  )
    return b.rights.senior ? want : 'home'
  if (
    b.rights.admin &&
    (taskPath.test(want) ||
      /^inventory(\/\d+){0,2}$/.test(want) ||
      workPath.test(want) ||
      want === 'talk/inbox' ||
      want === 'digest')
  )
    return want
  if (
    want === 'board' ||
    want === 'inbox' ||
    visitPath.test(want) ||
    rentPath.test(want) ||
    (talkPath.test(want) && want !== 'talk/inbox')
  )
    return want
  if (want === 'correct' && (!a || a.status === 'approved')) return 'profile'
  if (want === 'edit' && a && ['pending', 'correction'].includes(a.status)) return 'status'
  if (['home', 'rules', 'profile', 'mine', 'notification', 'edit', 'status', 'correct'].includes(want))
    return want
  if (want === 'application/' + a?.number && a) return 'status'
  if ((want === 'admin' || /^people(\/\d+)?$/.test(want)) && b.rights.admin) return want
  if (/^(queue(\/(registration|change))?|review\/\d+|sync|sync\/check)$/.test(want) && b.rights.senior)
    return want
  return 'home'
}
function parent(r: string) {
  if (visitPath.test(r)) return 'booking/' + r.split('/')[1]
  if (/^amend\/\d+\/time$/.test(r)) return r.slice(0, -5)
  if (/^(chat|work|amend)\/\d+$/.test(r)) return 'booking/' + r.split('/')[1]
  if (/^studio\/\d+\/details$/.test(r)) return r.replace('/details', '')
  if (r.startsWith('booking/')) return 'mine'
  if (r.startsWith('talk/') || r.startsWith('ask/')) return 'talk'
  if (r.startsWith('inventory/')) return r.slice(0, r.lastIndexOf('/'))
  if (r === 'gear-details') return 'gear-cart'
  if (/^(gear-|model\/|kits)/.test(r)) return 'catalog'
  if (r.startsWith('settings/rules/')) return 'settings/rules'
  if (r === 'settings/rules') return 'admin'
  if (r === 'settings/sync') return 'sync'
  if (r.startsWith('settings/') || r.startsWith('schedule/')) return 'settings'
  if (staffArea.test(r) && !/^(settings|sync|people|review|admin)/.test(r)) return 'admin'
  if (r === 'sync/check') return 'sync'
  if (r.startsWith('review/')) return 'queue'
  if (r.startsWith('people/')) return 'people'
  if (['people', 'queue', 'sync', 'sync/check', 'settings'].includes(r)) return 'admin'
  if (['status', 'edit'].includes(r)) return 'profile'
  if (r === 'correct') return 'status'
  return 'home'
}
let roleEpoch = 0
function put(r: string, replace = false) {
  const target = location.pathname + location.search + (r && r !== 'entry' ? '#' + r : '')
  if (
    target !== location.pathname + location.search + location.hash ||
    (replace &&
      (history.state?.epoch !== roleEpoch || !!history.state?.training !== (!localClient && demo)))
  )
    history[replace ? 'replaceState' : 'pushState'](
      { ob: true, epoch: roleEpoch, training: !localClient && demo },
      '',
      target,
    )
}

function Member({ s, notices }: { s: Shell; notices?: React.ReactNode }) {
  const { route, go, b } = s
  const me = b.me
  const staff =
    staffArea.test(route) ||
    route === 'talk/inbox' ||
    (b.rights.admin && (route === 'talk' || /^talk\/\d+$/.test(route)))
  const tab = staff
    ? 'admin'
    : /^(mine|archive|booking|amend|chat|work|visit)(\/|$)/.test(route)
      ? 'mine'
      : 'home'
  const today = new Date(b.now).toLocaleDateString('ru-RU', {
    timeZone: 'Europe/Moscow',
    weekday: 'short',
    day: 'numeric',
    month: 'long',
  })
  const nav = (
    <nav aria-label="Основное меню">
      {[
        ...([
          ['home', 'Главная', HomeIcon],
          ['mine', 'Мои брони', CalendarDays],
        ] as const),
        ...(b.rights.admin ? [['admin', 'Админка', BriefcaseBusiness] as const] : []),
      ].map(([key, title, Icon]) => (
        <button
          key={key}
          type="button"
          aria-current={tab === key ? 'page' : undefined}
          onClick={() => go(key)}
        >
          <Icon size={20} />
          {title}
        </button>
      ))}
    </nav>
  )
  return (
    <div className="app-shell" data-screen={route} data-phone-role={b.phoneRole || undefined}>
      <header className="apphead">
        <div className="wrap-head">
          <button
            type="button"
            className="brand-link"
            aria-label="Оборудыш · Главная"
            onClick={() => go('home')}
          >
            <Brand clock={b.training?.offset ? b.now : undefined} />
          </button>
          {nav}
          <div className="user-tools">
            <span className="head-day">
              <CalendarDays size={16} />
              {today}
            </span>
            {b.phoneRole ? (
              <PhoneSwitch inline />
            ) : (
              !['home', 'admin', 'mine', 'profile'].includes(route) && <ThemeSwitch mini />
            )}
            <button
              type="button"
              className="identity-link"
              aria-label={'Профиль · ' + me.profile?.first}
              onClick={() => go('profile')}
            >
              <Avatar data={me.profile} photo={me.photo} />
              <span className="identity-name">
                {me.profile?.first}
                {me.profile?.last ? ' ' + me.profile.last[0] + '.' : ''}
              </span>
              <ChevronRight className="identity-next" size={16} />
            </button>
          </div>
        </div>
      </header>
      {notices}
      <main className={'work ' + (staff ? 'staff' : '')}>
        <Suspense fallback={<Loading />}>
          {route === 'home' ? (
            <Home />
          ) : route === 'admin' ? (
            <Admin />
          ) : route.startsWith('people') ? (
            <People />
          ) : route.startsWith('queue') || route.startsWith('review/') ? (
            <Queue />
          ) : route.startsWith('sync') ? (
            <Sync />
          ) : route.startsWith('settings') ? (
            <Settings />
          ) : (
            extra(route) || <OtherAccount />
          )}
        </Suspense>
      </main>
      <div className="footnav">{nav}</div>
    </div>
  )
}

const restoredMessage = 'Связь восстановлена. Данные обновлены.'

function App({ initial, previous }: { initial?: Boot; previous?: PreviousRole }) {
  const themes = useTheme()
  const [b, setBoot] = useState<Boot | null>(initial || null),
    [want, setRoute] = useState(hash)
  const [busy, setBusy] = useState(false),
    [picker, showPicker] = useState(false),
    [roleError, roleWarning] = useState(''),
    [help, showHelp] = useState(false),
    [expired, expire] = useState(false)
  const [error, setError] = useState<ApiError>(),
    [offline, setOffline] = useState(false),
    [unstable, setUnstable] = useState(false),
    [hint, setHint] = useState<React.ReactNode>('')
  const offlineBefore = useRef(false)
  const lastChecked = useRef('')
  useEffect(() => {
    const unstableLink = (e: Event) => setUnstable((e as CustomEvent<boolean>).detail)
    const lost = () => setOffline(true)
    window.addEventListener('ob3-unstable', unstableLink)
    window.addEventListener('ob3-disconnected', lost)
    return () => {
      window.removeEventListener('ob3-unstable', unstableLink)
      window.removeEventListener('ob3-disconnected', lost)
    }
  }, [])
  const isLanding = demo && !actor && !tg?.initData
  const gate = useRef(false),
    timer = useRef(0),
    hasSession = useRef(!!initial),
    ticket = useRef(0),
    bootRef = useRef<Boot | null>(initial || null)
  const anchor = useRef(new Map<string, number>())
  const pinnedEnd = useRef<{ view: HTMLElement; route: string | undefined } | null>(null)
  const toast = useCallback((text: React.ReactNode) => {
    const view = document.querySelector<HTMLElement>('.app-shell > main.work')
    pinnedEnd.current =
      view && view.scrollTop > 0 && view.scrollHeight - view.scrollTop - view.clientHeight < 2
        ? { view, route: view.parentElement?.dataset.screen }
        : null
    setHint(text)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setHint(''), 4100)
  }, [])
  useInputLimits(toast)
  useEffect(() => {
    if (offlineBefore.current && !offline && b && !expired) {
      window.dispatchEvent(new Event('ob3-reconnected'))
      toast(restoredMessage)
    }
    offlineBefore.current = offline
  }, [offline, b, expired, toast])
  const trail = useRef<string[]>([])
  const [leaving, leave] = useState('')
  const apply = useCallback(
    (data: Boot) => {
      lastChecked.current = data.now
      if (!data.phoneRole) showPicker(false)
      setOffline(false)
      setError(undefined)
      expire(false)
      hasSession.current = true
      const old = bootRef.current
      if ((old?.rights.senior && !data.rights.senior) || (old?.rights.admin && !data.rights.admin)) {
        showHelp(false)
        trail.current = []
        clearFilters()
        leave('')
        setRoute('home')
        put('home', true)
        toast('Доступ изменился. Открыта главная.')
      }
      if (old?.stage === 'waiting' && data.stage === 'member') {
        setRoute('home')
        put('home', true)
        toast(
          <>
            Профиль подтверждён
            {data.me.label && (
              <>
                {' '}
                · <b>{levelName(data.me.label)}</b>
              </>
            )}
          </>,
        )
      }
      bootRef.current = data
      setBoot(data)
    },
    [toast],
  )
  const refresh = useCallback(async () => {
    const n = ++ticket.current
    try {
      const data = await read<Boot>('/bootstrap')
      if (n === ticket.current) apply(data)
    } catch (e) {
      if (n === ticket.current) {
        if (asError(e).status === 401) expire(true)
        else setOffline(true)
      }
    }
  }, [apply])
  const login = useCallback(
    async (found = false, retry = true) => {
      setError(undefined)
      try {
        ++ticket.current
        const data = await connect(found, retry)
        // Reload drops the in-memory role. Never interpret the previous room's
        // object number or retry slot in the personal database.
        if (history.state?.training && !demo) put(safeRoute(data, 'home'), true)
        const wanted = hash()
        const restored =
          data.stage === 'member' || wanted === 'ask' ? await confirmedAfterReload(wanted) : ''
        const target = restored && hash() === wanted ? restored : hash()
        if (restored && target === restored)
          toast(
            restored.startsWith('talk/')
              ? 'Обращение уже отправлено. Открыта переписка.'
              : 'Сервер подтвердил отправку. Открыта заявка.',
          )
        apply(data)
        const start =
          data.stage === 'waiting' && !publicTalk.test(target) && target !== 'sim'
            ? 'entry'
            : safeRoute(data, target)
        if (target && start === 'home' && target !== 'home' && data.stage === 'member')
          toast('Страница недоступна')
        setRoute(start)
        put(start, true)
      } catch (e) {
        const reason = asError(e)
        if (!hasSession.current) setError(reason)
        else if (['BAD_INIT', 'EXPIRED_INIT', 'SESSION'].includes(reason.code)) expire(true)
        else toast(reason.message)
      }
    },
    [apply, toast],
  )
  const go = useCallback((target: string, replace = false, force = false) => {
    const data = bootRef.current
    if (!data) return
    const dest = safeRoute(data, target)
    const from = hash() || (data.stage === 'member' ? 'home' : 'entry')
    if (
      !force &&
      from !== dest &&
      !replace &&
      (gate.current || document.querySelector('[data-pending=true]'))
    )
      return
    if (!force && from !== dest && document.querySelector('[data-unsaved=true]')) {
      leave(dest)
      return
    }
    const area = document.querySelector<HTMLElement>('.work')
    if (area) anchor.current.set(from, area.scrollTop)
    // A dashboard entry starts a new plan. Returning from a card preserves both tabs.
    if (from === 'admin') {
      const reset = /^(day|week|day\/[^/]+\/(issue|receive))$/.test(dest)
        ? new Set(['day', 'week', dest])
        : /^orders\/(pending|correction|approved)$/.test(dest)
          ? [dest]
          : []
      for (const page of reset) {
        forgetRouteFilters(page)
        anchor.current.delete(page)
      }
    }
    if (from !== dest && !replace && !['home', 'admin', 'mine'].includes(dest)) {
      if (trail.current.at(-1) === dest) trail.current.pop()
      else trail.current = [...trail.current.slice(-15), from]
    }
    // Saving a correction replaces the form with its parent. Do not retain the parent twice.
    if (replace && trail.current.at(-1) === dest) trail.current.pop()
    if (replace && /^booking\/\d+$/.test(dest) && /^(gear-|amend\/|studio\/)/.test(from)) {
      while (
        trail.current.length &&
        /^(gear-|amend\/|studio\/|model\/|catalog$|kits$|booking\/)/.test(trail.current.at(-1)!)
      )
        trail.current.pop()
      if (trail.current.length === 0) trail.current = ['mine']
    }
    if (['home', 'admin', 'mine'].includes(dest)) trail.current = []
    setRoute(dest)
    put(dest, replace)
  }, [])
  const route = b ? safeRoute(b, want) : 'entry'
  useLayoutEffect(() => {
    // A notice uses its own row. Keep the last control visible when already
    // scrolled to the bottom, but never scroll another screen on navigation.
    const end = pinnedEnd.current
    pinnedEnd.current = null
    if (hint && end && end.route === route && end.view.isConnected) {
      end.view.scrollTop = end.view.scrollHeight
    }
  }, [hint, route])
  const send: Command = async (path, data, opts = {}) => {
    if (gate.current) return
    gate.current = true
    setBusy(true)
    try {
      const r = await command(path, data, opts.method)
      await refresh()
      if (path === '/rental/bookings' && r.ok && r.number && !opts.message)
        toast(<BookingSent key={r.number} user={b ? tabKey(String(b.me.id)) : undefined} />)
      if (opts.then) go(opts.then, true)
      if (opts.message) toast(opts.message)
      return r
    } catch (e) {
      const x = asError(e)
      if (x.status === 0) setOffline(true)
      if ([403, 404, 409].includes(x.status)) await refresh()
      if (opts.onError) opts.onError(x)
      else toast(x.message)
      return
    } finally {
      setBusy(false)
      gate.current = false
    }
  }
  const openRoles = () => {
    if (!b?.phoneRole || gate.current) return
    if (document.querySelector('[data-pending=true]')) return toast('Дождись завершения операции.')
    if (document.querySelector('[data-unsaved=true]'))
      return toast('Перед сменой роли сохрани или отмени изменения.')
    roleWarning('')
    showPicker(true)
  }
  const switchRole = async (alias: string, target?: string) => {
    if (gate.current || !b?.phoneRole) return
    gate.current = true
    ++ticket.current
    setBusy(true)
    roleWarning('')
    try {
      await saveBeforeSwitch()
      const chosen = await choosePhoneRole(alias)
      const sameRoom = b.training && b.training.generation === chosen.boot.training?.generation
      const selected = chosen.boot.phoneRole
      const priorRole =
        sameRoom && b.phoneRole !== selected && b.phoneRole !== 'self'
          ? {
              alias: b.phoneRole,
              route: /^(booking|chat|review|work|talk)\/[1-9]\d*$/.test(route) ? route : undefined,
            }
          : sameRoom && b.phoneRole === selected
            ? previous
            : undefined
      const keepBooking = !b.training && !chosen.boot.training && /^booking\/[1-9]\d*$/.test(route)
      installRole(chosen, target || (keepBooking ? route : undefined), priorRole)
    } catch (e) {
      gate.current = false
      setBusy(false)
      const error = asError(e)
      if (error.code === 'EXPIRED_INIT') {
        roleWarning('Проверка пройдена. Сервер отклонил просроченный вход. Текущая роль сохранена.')
      } else {
        const message = e instanceof Error ? e.message : error.message
        if (!picker) toast(message)
        else roleWarning(message)
        if (error.status === 404) void refresh()
      }
      document.querySelector('dialog[open]')?.scrollTo(0, 0)
    }
  }
  const back = () => {
    if (picker) {
      if (!gate.current) showPicker(false)
      return
    }
    if (help) {
      showHelp(false)
      return
    }
    if (document.querySelector('dialog[open]')) {
      document.querySelector<HTMLButtonElement>('dialog[open] [aria-label="Закрыть"]')?.click()
      return
    }
    if (!b || busy || document.querySelector('[data-pending=true]')) return
    if (b.stage !== 'member' && extra(route)) go('entry', true)
    else if (b.stage !== 'member') {
      if (route === 'correct') go('entry', true)
      else if (!['intro', 'waiting', 'maintenance', 'locked', 'paused'].includes(b.stage) && !b.me.verified)
        void send('/registration/actions', { action: 'back', version: b.me.version }, { then: 'entry' })
      else tg?.close?.()
    } else if (route === 'home') tg?.close?.()
    else {
      // Only go() consumes the parent, once navigation has actually succeeded.
      // Cancelling a discard prompt must keep the original return destination.
      go(trail.current.at(-1) || parent(route), true)
    }
  }
  useEffect(() => {
    if (isLanding) return
    const onExpire = () => {
      if (hasSession.current) expire(true)
    }
    const pop = () => {
      const v = bootRef.current
      if (!v) return
      if (
        history.state?.ob &&
        (history.state.epoch !== roleEpoch || !!history.state.training !== (!localClient && demo))
      ) {
        const home = safeRoute(v, 'home')
        trail.current = []
        setRoute(home)
        put(home, true)
        void refresh()
        return
      }
      const current = safeRoute(v, hash())
      const prior = document.querySelector<HTMLElement>('[data-screen]')?.dataset.screen
      const dialog = document.querySelector('dialog[open]')
      if (dialog) {
        if (prior) put(v.stage === 'member' || extra(prior) ? prior : 'entry')
        dialog.querySelector<HTMLButtonElement>('[aria-label="Закрыть"]')?.click()
        return
      }
      showHelp(false)
      if (
        prior &&
        prior !== current &&
        (document.querySelector('[data-unsaved=true]') ||
          document.querySelector('[data-pending=true]') ||
          gate.current)
      ) {
        put(prior)
        if (document.querySelector('[data-unsaved=true]') && !gate.current) leave(current)
        return
      }
      if (trail.current.at(-1) === current) trail.current.pop()
      setRoute(current)
      put(current, true)
      void refresh()
    }
    window.addEventListener('expired', onExpire)
    window.addEventListener('popstate', pop)
    tg?.ready?.()
    tg?.expand?.()
    if (initial) apply(initial)
    else void login(false, false)
    return () => {
      window.removeEventListener('expired', onExpire)
      window.removeEventListener('popstate', pop)
    }
  }, [isLanding, login, refresh, initial, apply])
  useEffect(() => {
    if (!b || expired) return
    const period = localClient ? 1450 : 4500
    let lastCheck = Date.now()
    let active = true,
      reading = false
    const poll = async (force = false) => {
      if (!active || gate.current || reading) return
      // A visible Telegram tab on macOS may still report document.hidden.
      if (!force && document.hidden && tg?.isActive !== true) return
      reading = true
      lastCheck = Date.now()
      try {
        if (force) {
          await refresh()
          return
        }
        const r = await read<{
          uid: number
          revision: number
          stage: string
          mode: string
          now: string
          phoneRole?: string
        }>('/changes')
        if (active && !gate.current) {
          if (!offline && r.revision === b.revision) lastChecked.current = r.now
          if (r.uid !== b.me.id) {
            expire(true)
            return
          }
          if (
            r.phoneRole !== b.phoneRole ||
            r.revision !== b.revision ||
            day(r.now) !== day(b.now) ||
            r.stage !== b.stage ||
            // A scheduled registration pause keeps the applicant on the same form.
            (b.stage === 'waiting' && local(r.now) !== local(b.now)) ||
            r.mode !== b.config.service.mode ||
            offline ||
            (b.application?.status === 'pending' &&
              !b.application.late &&
              Date.parse(r.now) >= Date.parse(b.application.dueAt))
          ) {
            await refresh()
          } else if (bootRef.current === b && local(r.now) !== local(b.now)) {
            // The server clock can change even when no one writes to the database.
            const current = { ...b, now: r.now }
            bootRef.current = current
            setBoot(current)
          }
        }
      } catch (e) {
        if (active && asError(e).status !== 401) setOffline(true)
      } finally {
        reading = false
      }
    }
    const activity = () => window.dispatchEvent(new Event('ob3-activity'))
    const resume = () => {
      activity()
      void poll(true)
    }
    const visible = () => {
      if (!document.hidden) resume()
    }
    // Cover older WebViews that suspend timers and never emit a visibility event.
    const catchUp = () => {
      if (Date.now() - lastCheck >= period) resume()
    }
    const lost = () => setOffline(true)
    const id = setInterval(() => void poll(), period)
    window.addEventListener('online', resume)
    window.addEventListener('pageshow', resume)
    window.addEventListener('offline', lost)
    document.addEventListener('visibilitychange', visible)
    if (!localClient) {
      tg?.onEvent?.('activated', resume)
      tg?.onEvent?.('deactivated', activity)
      window.addEventListener('focus', resume)
      window.addEventListener('click', catchUp, true)
      window.addEventListener('keydown', catchUp, true)
    }
    return () => {
      active = false
      clearInterval(id)
      window.removeEventListener('online', resume)
      window.removeEventListener('pageshow', resume)
      window.removeEventListener('offline', lost)
      document.removeEventListener('visibilitychange', visible)
      if (!localClient) {
        tg?.offEvent?.('activated', resume)
        tg?.offEvent?.('deactivated', activity)
        window.removeEventListener('focus', resume)
        window.removeEventListener('click', catchUp, true)
        window.removeEventListener('keydown', catchUp, true)
      }
    }
  }, [b, expired, offline, refresh])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]') && !e.defaultPrevented) {
        e.preventDefault()
        back()
      }
    }
    window.addEventListener('keydown', key)
    const button = tg?.BackButton
    if (button) {
      if (
        help ||
        picker ||
        !['entry', 'home'].includes(route) ||
        !['intro', 'member', 'waiting'].includes(b?.stage || '')
      )
        button.show()
      else button.hide()
      button.onClick(back)
    }
    return () => {
      window.removeEventListener('keydown', key)
      button?.offClick(back)
    }
  })
  useLayoutEffect(() => {
    if (!b) return
    const el = document.querySelector<HTMLElement>('.work')
    const top = anchor.current.get(route) || 0
    if (el) el.scrollTop = top
    const heading = document.querySelector<HTMLElement>('main h1')
    heading?.focus({ preventScroll: true })
    if (want !== route) {
      setRoute(route)
      put(route, true)
    }
    if (!el || !top || Math.abs(el.scrollTop - top) < 2) return
    // A paged list and lazy chunks may arrive after navigation. Stop on user input.
    const events = ['wheel', 'touchstart', 'pointerdown', 'keydown']
    const stop = () => {
      changes.disconnect()
      size.disconnect()
      clearTimeout(timeout)
      for (const event of events) window.removeEventListener(event, stop, true)
    }
    const restore = () => {
      if (!el.isConnected) return stop()
      el.scrollTop = top
      if (Math.abs(el.scrollTop - top) < 2) stop()
    }
    const size = new ResizeObserver(restore)
    const observe = () => {
      for (const child of el.children) size.observe(child)
      restore()
    }
    const changes = new MutationObserver(observe)
    const timeout = window.setTimeout(stop, 6500)
    for (const event of events) window.addEventListener(event, stop, true)
    changes.observe(el, { childList: true, subtree: true })
    observe()
    return stop
  }, [route, b?.stage])
  if (isLanding)
    return (
      <Landing
        toggle={() => themes.setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')}
      />
    )
  if (!b)
    return error ? (
      <Splash error={error} retry={() => void login()} />
    ) : (
      <>
        <LaunchScreen ready={false} />
      </>
    )
  const hideRole = expired && !!b.phoneRole
  const notice =
    !hideRole && hint && !(hint === restoredMessage && (offline || unstable)) ? (
      <div className="toast" role="status" onClick={() => setHint('')}>
        {hint}
      </div>
    ) : null
  // Telegram may bring a suspended WebView back on the previous test address.
  // Leave the form mounted and let the user retry before deciding to close it.
  const connection =
    (offline || unstable) && !expired ? (
      <div className="offline" role="status">
        {offline ? (
          <>
            <Mascot pose="down" />
            <div>
              Нет связи. Последняя проверка · {date(lastChecked.current || b.now)}
              {!localClient && (
                <small>Если связь не вернётся, закрой окно крестиком и нажми «Оборудыш» в чате бота.</small>
              )}
            </div>
            <button type="button" onClick={() => void refresh()}>
              Обновить
            </button>
          </>
        ) : (
          'Нестабильная связь. Проверяем данные…'
        )}
      </div>
    ) : null
  const notices = (
    <>
      {connection}
      {notice}
    </>
  )
  const shell: Shell = {
    b,
    route,
    go,
    back,
    send,
    busy,
    refresh,
    toast,
    openHelp: () => showHelp(true),
    openRoles,
    switchRole,
    reauth: login,
    actor,
    ...themes,
  }
  return (
    <>
      <LaunchScreen ready />
      <Ctx.Provider value={shell}>
        {!hideRole && (
          <PhoneFrame>
            {b.stage === 'member' ? (
              <BookingLayouts>
                <Member s={shell} notices={notices} />
              </BookingLayouts>
            ) : (
              <div className={connection || notice ? 'entry-shell has-notice' : 'entry-shell'}>
                {notices}
                {extra(route) ? (
                  <main className="work limited-work" data-screen={route}>
                    <Suspense fallback={<Loading />}>{extra(route)}</Suspense>
                  </main>
                ) : (
                  <Entry />
                )}
              </div>
            )}
          </PhoneFrame>
        )}
        {picker && b.phoneRole && !expired && (
          <PhoneRoles
            close={() => !gate.current && showPicker(false)}
            error={roleError}
            previous={previous}
          />
        )}
        {!hideRole && leaving && (
          <Modal title="Выйти без сохранения?" close={() => leave('')}>
            <p>Изменения настроек останутся только на этом экране.</p>
            <Button kind="secondary" onClick={() => leave('')}>
              Остаться
            </Button>
            <Button
              kind="danger"
              onClick={() => {
                go(leaving, true, true)
                leave('')
              }}
            >
              Выйти без сохранения
            </Button>
          </Modal>
        )}
        {!hideRole && help && <HelpDialog close={() => showHelp(false)} />}
        {expired && (
          <Modal title="Сеанс истёк" close={() => {}}>
            {b.phoneRole && b.phoneRole !== 'self' ? (
              <>
                <p>
                  Учебный сеанс завершён. Вернись к личному профилю или заново открой приложение из меню
                  бота.
                </p>
                {hint && <p role="status">{hint}</p>}
                <Button
                  onClick={async () => {
                    try {
                      installRole(await personalSession())
                    } catch {
                      toast('Заново открой Оборудыш из меню бота.')
                    }
                  }}
                >
                  Мой профиль
                </Button>
                <Button kind="secondary" onClick={() => tg?.close?.()}>
                  Вернуться в Telegram
                </Button>
              </>
            ) : (
              <>
                <p>Ввод сохранён. Открой приложение заново, чтобы продолжить.</p>
                <Button onClick={() => (localClient ? void login() : tg?.close?.())}>
                  {localClient ? 'Войти снова' : 'Вернуться в Telegram'}
                </Button>
              </>
            )}
          </Modal>
        )}
      </Ctx.Provider>
    </>
  )
}
const container = document.getElementById('root')!
const root = createRoot(container)
bindMotion(container)
function installRole(result: RoleSession, target?: string, previous?: PreviousRole) {
  // Complete effect cleanups under the old identity before binding any new writer.
  flushSync(() => root.render(null))
  clearFilters()
  activatePhone(result)
  roleEpoch++
  const start = target || (result.boot.rights.senior ? 'admin' : 'home')
  put(safeRoute(result.boot, start), true)
  root.render(<App initial={result.boot} previous={previous} />)
}
root.render(<App />)
