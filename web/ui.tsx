import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { PropsWithChildren, ReactNode, ButtonHTMLAttributes } from 'react'
import {
  ArrowRight,
  ChevronLeft,
  Check,
  Sun,
  Moon,
  MonitorSmartphone,
  CircleHelp,
  CirclePlay,
  AlertCircle,
  ArrowUpRight,
  Copy,
  X,
  Send,
  Camera,
  Clapperboard,
  Link,
  Aperture,
  ChevronDown,
  RefreshCw,
} from 'lucide-react'
import type { PersonData, Diff, Shell, Rule, Contact, Staff, Help, HelpMaterial, HelpPhoto } from './types'
import { helpUrl } from './helpUrl'
import './help.css'
import { asError, read, tg, connectedClient, demo, reviewer, objectLink } from './api'

declare const __LOCAL_ART__: boolean

export const Ctx = createContext<Shell>(null!)
export const useApp = () => useContext(Ctx)
export const labels: Record<string, string> = {
  last: 'Фамилия',
  first: 'Имя',
  middle: 'Отчество',
  org: 'Организации',
  faculty: 'Факультет',
  squad: 'Отряд',
  unit: 'Отделы Media BMSTU',
  head: 'Роль',
  other: 'Название организации',
  level: 'Уровень',
  note: 'Комментарий для старшего',
  username: 'Ник',
  telegram: 'Связь с Telegram',
  explanation: 'Пояснение для старшего',
}
export const affiliations = [
  { parent: 'ССФ', field: 'faculty', choices: 'faculties', prompt: 'Выбери факультет' },
  { parent: 'ССО', field: 'squad', choices: 'squads', prompt: 'Выбери отряд' },
] as const
// Keep the stable API codes in forms and filters. Shorten labels only for display.
export const unitName = (code: string) =>
  (({ Видеоотдел: 'Видео', Фотоотдел: 'Фото' }) as Record<string, string>)[code] || code
export const levelName = (code: string) => (code === 'СО/ССФ' ? 'ССФ' : code)
const fieldValue = (key: string, value: unknown) =>
  key === 'level'
    ? levelName(display(value))
    : key === 'unit' && Array.isArray(value)
      ? display(value.map(unitName))
      : display(value)
export const staffName: Record<Staff, string> = {
  none: 'Участник',
  admin: 'Админ',
  senior: 'Старший админ',
}
export const titles: Record<string, string> = {
  home: 'Главная',
  profile: 'Профиль',
  admin: 'Админка',
  people: 'Участники',
  queue: 'Проверка анкет',
  settings: 'Настройки',
  sync: 'Сверка с таблицей',
  notification: 'Уведомления',
  tasks: 'Мои задачи',
  day: 'Расписание · День',
  orders: 'Все заявки',
  'talk/inbox': 'Обращения',
  week: 'Расписание · Неделя',
  state: 'Состояние техники',
}
export const scopes: Record<string, string> = {
  account: 'Аккаунт',
  all: 'Все новые брони',
  equipment: 'Техника',
  '626': 'Студия 626',
  '628': 'Студия 628',
}
export const fullName = (d: Partial<PersonData> | null) =>
  [d?.last, d?.first, d?.middle].filter(Boolean).join(' ')
export const shortName = (d: Partial<PersonData> | null) => [d?.first, d?.last].filter(Boolean).join(' ')
export const initials = (d: Partial<PersonData> | null, f = '') =>
  [(d?.first || f)[0], d?.last?.[0]].filter(Boolean).join('').toUpperCase()
export function date(t?: string | null, full = false) {
  if (!t) return 'Без срока'
  return (
    new Intl.DateTimeFormat('ru-RU', {
      timeZone: 'Europe/Moscow',
      day: 'numeric',
      month: full ? 'long' : 'short',
      hour: '2-digit',
      minute: '2-digit',
      ...(full ? { year: 'numeric' } : {}),
    }).format(new Date(t)) + ' мск'
  )
}
export function display(v: unknown) {
  return Array.isArray(v) ? v.join(', ') : typeof v === 'boolean' ? (v ? 'Да' : 'Нет') : String(v || '—')
}
export function Brand({ clock }: { clock?: string } = {}) {
  return (
    <span className="brand">
      <span className="mark">
        <img width={22} height={27} alt="" src={__LOCAL_ART__ ? '/art/brand.png' : '/art/iris.svg'} />
      </span>
      <span>
        Оборудыш
        <small
          className="build-label"
          data-offset={clock ? 'true' : undefined}
          title={clock ? date(clock, true) : undefined}
        >
          {connectedClient
            ? 'Media BMSTU'
            : clock
              ? 'Тест · ' + date(clock).replace(' мск', '').replace(' в ', ' ')
              : 'Тестовая версия'}
        </small>
      </span>
    </span>
  )
}

export function Mascot({ pose = 'hand' }: { pose?: 'hand' | 'rest' | 'down' | 'focus' | 'check' }) {
  const ref = useRef<HTMLImageElement>(null)
  const url = (i: number) => '/art/' + pose + '-' + String(i).padStart(2, '0') + '.webp'
  const [count, end] = { hand: [55, 18], down: [17, 16], focus: [19, 16], rest: [16, 3], check: [19, 18] }[
    pose
  ]
  useEffect(() => {
    if (!__LOCAL_ART__) return
    let active = true,
      frame = 0
    const reduce = matchMedia('(prefers-reduced-motion: reduce)')
    const still = () => {
      if (ref.current) ref.current.src = url(end)
    }
    const animate = async () => {
      cancelAnimationFrame(frame)
      if (reduce.matches) {
        still()
        return
      }
      const images = Array.from({ length: count }, (_, i) => {
        const a = new Image()
        a.src = url(i)
        return a
      })
      await Promise.all(images.map((i) => i.decode().catch(() => {})))
      if (!active || reduce.matches) return
      const start = performance.now()
      let last = -1
      const loop = (t: number) => {
        if (!active || !ref.current || reduce.matches) return
        const step = Math.floor((t - start) / (pose === 'rest' ? 100 : 48))
        const n = Math.min(
          count - 1,
          pose === 'check' || pose === 'down' ? step : step % (count + (pose === 'hand' ? 42 : 10)),
        )
        if (n !== last && n >= 0) ref.current.src = images[n].src
        last = n
        if (n === count - 1 && (pose === 'check' || pose === 'down')) return
        frame = requestAnimationFrame(loop)
      }
      frame = requestAnimationFrame(loop)
    }
    void animate()
    reduce.addEventListener('change', animate)
    return () => {
      active = false
      cancelAnimationFrame(frame)
      reduce.removeEventListener('change', animate)
    }
  }, [pose])
  return (
    <span className="mascot" aria-hidden="true">
      <img src={__LOCAL_ART__ ? url(end) : '/art/equipment-camera.svg'} alt="" ref={ref} />
    </span>
  )
}

export function Scene({
  intro = false,
  pose = 'hand',
}: {
  intro?: boolean
  pose?: 'hand' | 'down' | 'rest' | 'focus' | 'check'
}) {
  return (
    <aside className="scene">
      <div className="scene-bar">
        <Brand />
        {intro && <HelpButton />}
      </div>
      <div className="stage">
        <svg className="stars" viewBox="0 0 400 320" aria-hidden="true">
          <path d="M37 78Q41 99 55 102Q40 108 37 124Q33 107 19 102Q34 97 37 78ZM350 212Q354 228 369 231Q355 235 350 253Q347 235 332 231Q346 227 350 212Z" />
          <circle cx="64" cy="50" r="5" />
          <circle cx="378" cy="195" r="3.5" />
        </svg>
        <Mascot pose={pose} />
      </div>
    </aside>
  )
}

export function Button({
  children,
  kind = 'primary',
  className = '',
  arrow = false,
  ...p
}: PropsWithChildren<ButtonHTMLAttributes<HTMLButtonElement> & { kind?: string; arrow?: boolean }>) {
  return (
    <button type="button" className={'button ' + kind + ' ' + className} {...p}>
      {children}
      {arrow && <ArrowRight size={20} />}
    </button>
  )
}
export function Submit({
  children,
  form,
  disabled = false,
}: {
  children: ReactNode
  form?: string
  disabled?: boolean
}) {
  const { busy } = useApp()
  return (
    <Button arrow={!busy} type="submit" form={form} disabled={disabled || busy} aria-busy={busy}>
      <span aria-live="polite">{busy ? 'Отправляем…' : children}</span>
    </Button>
  )
}
export function HelpButton() {
  const { openHelp } = useApp()
  return (
    <button className="simple" onClick={openHelp}>
      <CircleHelp size={18} />
      Помощь
    </button>
  )
}
export function Back({ onClick, title = 'Назад' }: { onClick?: () => void; title?: string }) {
  const { back } = useApp()
  return (
    <button className="simple" onClick={onClick || back}>
      <ChevronLeft size={20} />
      {title}
    </button>
  )
}
export function Progress({ n }: { n: 1 | 2 }) {
  return (
    <div className={'progress s' + n}>
      <span>Шаг {n} из 2</span>
      <i />
      <i />
    </div>
  )
}
export function Tag({ children, tone = 'accent' }: PropsWithChildren<{ tone?: string }>) {
  return <span className={'tag ' + tone}>{children}</span>
}
export function Notice({ children, tone = 'info' }: PropsWithChildren<{ tone?: string }>) {
  return (
    <div className={'notice ' + tone} role={tone === 'error' ? 'alert' : 'status'}>
      {tone === 'success' ? <Check size={18} /> : <AlertCircle size={18} />}
      <div>{children}</div>
    </div>
  )
}
export function ObjectLink({ route }: { route: string }) {
  const { toast } = useApp()
  const [manual, show] = useState(false)
  const link = objectLink(route)
  if (!link) return null
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link)
      toast('Ссылка скопирована')
    } catch {
      show(true)
    }
  }
  return (
    <>
      <button
        className="round"
        type="button"
        aria-label="Скопировать ссылку"
        title="Скопировать ссылку"
        onClick={() => void copy()}
      >
        <Link size={19} />
      </button>
      {manual && (
        <Modal title="Ссылка на запись" close={() => show(false)}>
          <div className="stack">
            <p>Скопируй ссылку вручную. Для открытия потребуются права на эту запись.</p>
            <input
              aria-label="Ссылка"
              value={link}
              readOnly
              onFocus={(e) => e.currentTarget.select()}
              onClick={(e) => e.currentTarget.select()}
            />
            <Button kind="secondary" onClick={() => show(false)}>
              Готово
            </Button>
          </div>
        </Modal>
      )}
    </>
  )
}
export function PageTitle({
  title,
  back = false,
  share,
  children,
}: {
  title: string
  back?: boolean
  share?: string
  children?: ReactNode
}) {
  return (
    <div className="page-title">
      {share ? (
        <div className="row">
          {back ? <Back /> : <span />}
          <ObjectLink route={share} />
        </div>
      ) : (
        back && <Back />
      )}
      <div className="title-line">
        <h1 tabIndex={-1}>{title}</h1>
        {children}
      </div>
    </div>
  )
}
export function Avatar({
  data,
  fallback,
  photo,
}: {
  data?: Partial<PersonData> | null
  fallback?: string
  photo?: string | null
}) {
  const [broken, setBroken] = useState('')
  return (
    <span className="avatar" aria-hidden="true">
      {photo && broken !== photo ? (
        <img src={photo} alt="" referrerPolicy="no-referrer" onError={() => setBroken(photo)} />
      ) : (
        initials(data || null, fallback) || 'О'
      )}
    </span>
  )
}
export function Facts({
  data,
  username,
  label,
  hideName = false,
  personal = false,
  photo,
}: {
  data: PersonData
  username?: string
  label?: string
  hideName?: boolean
  personal?: boolean
  photo?: string | null
}) {
  return (
    <div className="facts">
      {!hideName && (
        <div className="identity">
          <Avatar data={data} photo={photo} />
          <div>
            <b>
              {personal ? [data.first, data.middle, data.last].filter(Boolean).join(' ') : fullName(data)}
            </b>
            {username && <small>@{username}</small>}
          </div>
        </div>
      )}
      <dl>
        {(['org', 'faculty', 'squad', 'other', 'unit', 'level', 'note'] as const).map((k) => {
          const detail = affiliations.find(({ field }) => field === k)
          if (detail && !data.org.includes(detail.parent)) return null
          const value = k === 'level' && label ? label : data[k] || (detail && 'Не указан')
          if (!value || !value.length) return null
          return (
            <div key={k} data-fact={k}>
              <dt>{k === 'level' && label === 'Глава' ? 'Роль' : labels[k]}</dt>
              <dd>{fieldValue(k, value)}</dd>
            </div>
          )
        })}
      </dl>
    </div>
  )
}
export function DiffRows({
  diff,
  before = 'Было',
  after = 'Стало',
}: {
  diff: Diff
  before?: string
  after?: string
}) {
  if (!Object.keys(diff).length) return <p className="muted">Данные без изменений</p>
  return (
    <div className="diff">
      {Object.entries(diff).map(([k, [a, b]]) => (
        <div key={k}>
          <strong>{labels[k] || k}</strong>
          <div>
            <span>
              <small>{before}</small>
              {fieldValue(k, a)}
            </span>
            <span>
              <small>{after}</small>
              {fieldValue(k, b)}
            </span>
          </div>
        </div>
      ))}
    </div>
  )
}
export function Docs({ rules }: { rules: Rule[] }) {
  return (
    <div className="docs">
      {rules.map((r, i) => {
        const Icon = [Camera, Clapperboard, Aperture][i % 3]
        return (
          <details key={r.id + ':' + r.version}>
            <summary>
              <span className="glyph">
                <Icon size={20} />
              </span>
              <span>
                <b>{r.title}</b>
                <small>{r.summary}</small>
              </span>
              <ChevronDown size={18} />
            </summary>
            <p>{r.body}</p>
            <small>Редакция {r.version}</small>
          </details>
        )
      })}
    </div>
  )
}
export function Contacts({ onlyFallback = false }: { onlyFallback?: boolean }) {
  const { b, toast } = useApp()
  const configured = (x: Contact) => Boolean(x.username)
  const contacts = onlyFallback ? [] : b.config.contacts.filter(configured)
  if (!contacts.length && configured(b.config.fallback)) contacts.push(b.config.fallback)
  if (!contacts.length) return <p>Напиши команде через «Помощь» или отправь /ask в личном чате с ботом.</p>
  const contact = (x: Contact) => {
    if (!demo && tg?.openTelegramLink && (b.connected || !x.username.startsWith('demo_'))) {
      tg.openTelegramLink('https://t.me/' + x.username)
      return
    }
    if (!navigator.clipboard) return toast('@' + x.username)
    void navigator.clipboard
      .writeText('@' + x.username)
      .then(() => toast(b.connected ? 'Ник скопирован.' : 'Ник скопирован. Контакт вымышленный.'))
      .catch(() => toast('@' + x.username))
  }
  return (
    <div className="contacts">
      {contacts.map((x) => (
        <button type="button" className="contact" key={x.username} onClick={() => contact(x)}>
          <span className="glyph">
            <Send size={17} />
          </span>
          <span>
            {x.name}
            <small>@{x.username}</small>
          </span>
          {demo ? <Copy size={17} /> : <ArrowUpRight size={17} />}
        </button>
      ))}
    </div>
  )
}
export function ThemeSwitch({ mini = false }: { mini?: boolean }) {
  const { theme, setTheme } = useApp()
  const themes = [
    ['auto', 'Как в Telegram', MonitorSmartphone],
    ['light', 'Светлая', Sun],
    ['dark', 'Тёмная', Moon],
  ] as const
  if (mini)
    return (
      <button
        type="button"
        className="round"
        aria-label="Сменить тему"
        onClick={() => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')}
      >
        {document.documentElement.dataset.theme === 'dark' ? <Sun /> : <Moon />}
      </button>
    )
  return (
    <div role="group" aria-label="Оформление" className="themes">
      {themes.map(([k, label, Icon]) => (
        <button type="button" key={k} aria-pressed={theme === k} onClick={() => setTheme(k)}>
          <Icon size={18} />
          {label}
        </button>
      ))}
    </div>
  )
}
export function Modal({
  title,
  children,
  close,
}: {
  title: string
  children: ReactNode
  close: () => void
}) {
  const dlg = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const el = dlg.current!
    el.showModal()
    return () => {
      el.close()
    }
  }, [])
  return (
    <dialog
      ref={dlg}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      aria-label={title}
      onClick={(e) => {
        if (e.target === dlg.current) close()
      }}
    >
      <div className="modal-body">
        <div className="row">
          <h2>{title}</h2>
          <button className="round" type="button" autoFocus aria-label="Закрыть" onClick={close}>
            <X size={21} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function Glossary() {
  return (
    <details className="rental-glossary">
      <summary>
        Рубка, рентал и куратор <ChevronDown size={16} />
      </summary>
      <p>
        <b>Рубка.</b> Комната, где ты получаешь и возвращаешь технику.
      </p>
      <p>
        <b>Рентал.</b> Сервис Media BMSTU, где можно взять технику для съёмки.
      </p>
      <p>
        <b>Куратор.</b> Администратор, который ведёт твою заявку. Ему можно написать в чате по брони.
      </p>
    </details>
  )
}

export function HelpPicture({ item }: { item: HelpPhoto }) {
  const photo = useLoad<{ image: string }>(item.photo ? '/help/photos/' + item.photo : null, 0)
  const src = item.image || photo.data?.image
  if (photo.error)
    return (
      <Button kind="secondary" onClick={photo.retry}>
        Загрузить фото заново
      </Button>
    )
  if (!src?.startsWith('data:image/jpeg;base64,')) return <small role="status">Загружаем фото…</small>
  return (
    <figure className="help-photo">
      <img src={src} alt={item.title || 'Выбранное фото'} />
      {item.title && <figcaption>{item.title}</figcaption>}
    </figure>
  )
}

function HelpAttachment({ item }: { item: HelpMaterial }) {
  if (item.kind === 'photo') return <HelpPicture item={item} />
  const url = helpUrl(item.url)
  if (!url) return <small>Эта ссылка недоступна.</small>
  const video = item.kind === 'video'
  const Icon = video ? CirclePlay : Link
  return (
    <a
      className="help-external"
      href={url.href}
      rel="noopener noreferrer"
      target="_blank"
      referrerPolicy="no-referrer"
    >
      <Icon aria-hidden="true" size={22} />
      <span>
        <b>{item.title}</b>
        <small>
          {video ? 'Смотреть видео' : 'Открыть ссылку'} · {url.hostname}
        </small>
      </span>
      <ArrowUpRight aria-hidden="true" size={17} />
    </a>
  )
}

function HelpQuestion({ item }: { item: Help }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="question help-question" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <span>{item.question}</span>
        <ChevronDown size={17} />
      </summary>
      <p>{item.answer}</p>
      {open && !!item.materials?.length && (
        <div className="help-materials">
          {item.materials.map((m, i) => (
            <HelpAttachment item={m} key={i} />
          ))}
        </div>
      )}
    </details>
  )
}

export function HelpDialog({ close }: { close: () => void }) {
  const { b, go } = useApp()
  const [q, setQ] = useState(''),
    [selected, setCategory] = useState('')
  const source = b.config.help
  const category = source.some((item) => item.category === selected) ? selected : ''
  const query = q.trim().toLowerCase()
  // Keep the open state of <details> attached to its question across searches.
  const filtered = source
    .map((item, index) => ({ ...item, key: JSON.stringify([index, item.category, item.question]) }))
    .filter(
      (x) =>
        (!category || x.category === category) &&
        [x.category, x.question, x.answer, ...(x.materials || []).map((m) => m.title)]
          .join(' ')
          .toLowerCase()
          .includes(query),
    )
  return (
    <Modal title="Помощь" close={close}>
      <ThemeSwitch />
      <input
        type="search"
        maxLength={100}
        aria-label="Поиск по помощи"
        placeholder="Поиск по помощи"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="chips help-categories">
        {['', ...new Set(source.map((x) => x.category))].map((k) => (
          <button key={k} type="button" aria-pressed={category === k} onClick={() => setCategory(k)}>
            {k || 'Все'}
          </button>
        ))}
      </div>
      {filtered.map((x) => (
        <HelpQuestion item={x} key={x.key} />
      ))}
      {!filtered.length && <p>По этому запросу ничего нет.</p>}
      {!query && !category && <Glossary />}
      <h3>Правила</h3>
      <Docs rules={b.rules} />
      <h3>Задать вопрос</h3>
      <Button
        onClick={() => {
          close()
          go('ask')
        }}
      >
        Написать команде
      </Button>
      <Button
        kind="secondary"
        onClick={() => {
          close()
          go('talk/mine')
        }}
      >
        Мои обращения
      </Button>
      <Contacts onlyFallback />
      {demo && (
        <p className="muted">Контакты вымышленные. Нажатие копирует ник, сообщения не отправляются.</p>
      )}
      {demo && !reviewer && !b.phoneRole && (
        <a href="/" className="textlink">
          К тестовым аккаунтам
        </a>
      )}
    </Modal>
  )
}

// Ephemeral, per-document copies only. Never keep a response across access or revision changes.
const viewed = new Map<string, { revision: number; data: unknown }>()
let lastScope = ''
export function useLoad<T>(path: string | null, rev: number | string) {
  const { b } = useApp()
  // A registration pause blocks submission, not an active applicant's own draft.
  // Keep the editor mounted while the submit action changes state.
  const rights = path?.startsWith('/registration/drafts/') ? { ...b.rights, register: undefined } : b.rights
  const scope = JSON.stringify([b.me.id, b.stage, rights, b.training?.generation])
  const [state, set] = useState<{ path: string; scope: string; data?: T; error?: string }>({
    path: '',
    scope: '',
  })
  const [turn, rerun] = useState(0)
  const retry = () => rerun((i) => i + 1)
  // A completed write makes the old controls unsafe, even if the next GET fails.
  // Invalidate in-flight reads synchronously before React runs effect clean-up.
  const generation = useRef(0)
  const invalidate = () => {
    generation.current++
    if (path) viewed.delete(path)
    set({ path: '', scope: '' })
    retry()
  }
  useEffect(() => {
    if (scope !== lastScope) {
      viewed.clear()
      lastScope = scope
    }
    if (!path) return
    let active = true
    const requestGeneration = generation.current
    const remember = /^\/rental\/(?:booking\/\d+|mine(?:\/.*)?|draft)$/.test(path)
    const revision = b.revision
    const again = () => retry()
    window.addEventListener('ob3-reconnected', again)
    read<T>(path)
      .then((data) => {
        if (!active || requestGeneration !== generation.current) return
        if (remember) {
          viewed.delete(path)
          if (viewed.size >= 16) viewed.delete(viewed.keys().next().value!)
          viewed.set(path, { revision, data })
        }
        set({ path, scope, data })
      })
      .catch((e) => {
        if (!active || requestGeneration !== generation.current) return
        const failure = asError(e)
        if (failure.status) viewed.delete(path)
        const stored = remember && viewed.get(path)
        set((prev) => {
          if (!failure.status) {
            if (stored && stored.revision === revision) return { path, scope, data: stored.data as T }
            if (!remember && prev.path === path && prev.scope === scope && prev.data) return prev
          }
          return { path, scope, error: failure.message }
        })
      })
    return () => {
      active = false
      window.removeEventListener('ob3-reconnected', again)
    }
  }, [path, rev, turn, scope])
  return { ...(state.path === path && state.scope === scope ? state : {}), retry, invalidate }
}
export function Loading({ error, retry }: { error?: string; retry?: () => void }) {
  return (
    <div className="loading" role="status">
      {error ? (
        <>
          <Notice tone="error">{error}</Notice>
          <Button kind="secondary" onClick={retry}>
            <RefreshCw />
            Обновить
          </Button>
        </>
      ) : (
        <>
          <span className="spin" />
          Загружаем…
        </>
      )}
    </div>
  )
}
let pendingFocus: AbortController | undefined

export function focusField(name: string) {
  // Validation can render the error just before a user tabs to a different
  // control. Never move their cursor back on the next animation frame.
  pendingFocus?.abort()
  const pending = new AbortController()
  pendingFocus = pending
  const options = { capture: true, signal: pending.signal }
  const cancel = () => pending.abort()
  document.addEventListener('pointerdown', cancel, options)
  document.addEventListener('input', cancel, options)
  document.addEventListener(
    'keydown',
    (event) => {
      if (!event.repeat) cancel()
    },
    options,
  )
  document.addEventListener(
    'focusin',
    (event) => {
      if (
        event.target instanceof Element &&
        event.target.matches('button,input,textarea,select,a,summary,[contenteditable=true]')
      )
        cancel()
    },
    options,
  )
  const before = document.getElementById('field-' + name)
  requestAnimationFrame(() => {
    if (pending.signal.aborted) return
    pending.abort()
    pendingFocus = undefined
    const target = document.getElementById('field-' + name)
    if (!target || (before && target !== before)) return
    const input = target.matches('input,textarea,select,button')
      ? target
      : target.querySelector<HTMLElement>('input,textarea,select,button') || target
    input.focus({ preventScroll: true })
    const group = input.closest('.field') || input
    group.scrollIntoView({ block: 'center', behavior: 'instant' })
  })
}
