import { useEffect, useId, useLayoutEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { asError, taskQuery } from './api'
import './tasks.css'
import { useApp, date, Notice, PageTitle } from './ui'
import { useFilter } from './fields'
import { type Kind, type Visit as Slot, kinds } from './bookingTypes'

export type Appointment = {
  key: string
  version: number
  number: number
  displayNo: number
  kind: Kind
  action: 'issue' | 'return' | 'open' | 'receive' | 'check'
  label: string
  at: string
  slot: Slot
  owner: number | null
  staff: string | null
  title: string
  user: string
  applicant: number
  amount: number
}
export type Visit = Appointment & {
  reason?: string
  signature?: string
  clash?: Appointment[]
  busy?: boolean
}
export type FilterOption = { id: number; name: string }
export type Person = { id: number; name: string; username: string; org: string[]; units: string[] }

export function Screen({
  title,
  children,
  narrow = false,
  actions,
}: {
  title: string
  children: ReactNode
  narrow?: boolean
  actions?: ReactNode
}) {
  return (
    <div className={'task-screen stack ' + (narrow ? 'narrow' : 'wide')}>
      <PageTitle title={title} back>
        {actions}
      </PageTitle>
      {children}
    </div>
  )
}

// Query bodies contain names or search terms and never become URL or receipt fields.
export function useQuery<T>(body: object | null, refresh = 0) {
  const { b } = useApp()
  const request = body ? JSON.stringify(body) : ''
  const [turn, retry] = useState(0)
  const [state, set] = useState<{ key: string; data?: T; error?: string }>({ key: '' })
  useEffect(() => {
    if (!request) return
    let active = true
    const timeout = setTimeout(
      () =>
        void taskQuery<T>(JSON.parse(request))
          .then((data) => {
            if (active) set({ key: request, data })
          })
          .catch((e) => {
            if (active) set({ key: request, error: asError(e).message })
          }),
      90,
    )
    return () => {
      active = false
      clearTimeout(timeout)
    }
  }, [request, b.revision, refresh, turn])
  return { ...(request && state.key === request ? state : {}), retry: () => retry((x) => x + 1) }
}

export function useClock(period = 30000) {
  const [tick, set] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden) set((v) => v + 1)
    }, period)
    return () => clearInterval(timer)
  }, [period])
  return tick
}

// A route can reopen before async results have filled the scroll container.
export function usePosition(key: string, ready: boolean) {
  const [position] = useFilter('tasks.anchor.' + key, { top: 0 })
  useLayoutEffect(() => {
    if (!ready) return
    const el = document.querySelector<HTMLElement>('main.work')
    if (!el) return
    const remember = () => {
      position.top = el.scrollTop
    }
    el.scrollTop = position.top
    el.addEventListener('scroll', remember, { passive: true })
    return () => el.removeEventListener('scroll', remember)
  }, [ready, position])
  return () => {
    position.top = 0
  }
}

export function Select({
  label,
  value,
  change,
  options,
  empty = 'Все',
}: {
  label: string
  value: string
  change: (v: string) => void
  options: Record<string, string> | FilterOption[]
  empty?: string
}) {
  return (
    <label className="field">
      {label}
      <select aria-label={label} value={value} onChange={(e) => change(e.target.value)}>
        {empty && <option value="">{empty}</option>}
        {Array.isArray(options)
          ? options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))
          : Object.entries(options).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
      </select>
    </label>
  )
}

export function Chips({
  label,
  value,
  change,
  options,
  counts,
}: {
  label: string
  value: string
  change: (v: string) => void
  options: Record<string, string>
  counts?: Record<string, number>
}) {
  return (
    <div className="chips task-chips" role="group" aria-label={label}>
      {Object.entries(options)
        .sort(([a], [b]) => Number(/^\d/.test(a)) - Number(/^\d/.test(b)))
        .map(([k, v]) => (
          <button type="button" key={k} aria-pressed={value === k} onClick={() => change(k)}>
            {v}
            {counts?.[k] !== undefined && <span>{counts[k]}</span>}
          </button>
        ))}
    </div>
  )
}

export function VisitText({ v }: { v: Appointment }) {
  return (
    <div className="stack compact task-visit-text">
      <b>
        {date(v.at)} · {v.label}
      </b>
      <span>
        {kinds[v.kind]} №{v.displayNo} · {v.title}
      </span>
      <small>
        {v.user}
        {v.kind === 'equipment' ? ' · ' + v.amount + ' шт.' : ''} ·{' '}
        <span className="task-owner" key={v.owner || 'unassigned'}>
          {v.staff || 'Без куратора'}
        </span>
      </small>
    </div>
  )
}
export function Warnings({
  v,
  more = [],
  other = false,
}: {
  v: Visit
  more?: Appointment[]
  other?: boolean
}) {
  const rows = [...(v.clash || []), ...more]
  return (
    <>
      {v.busy && (
        <Notice>{other ? 'В это время коллега занят.' : 'На это время ты отметил занятость.'}</Notice>
      )}
      {!!rows.length && (
        <div className="task-clash stack tight">
          <b>В то же время</b>
          {rows.map((x) => (
            <VisitText key={x.key} v={x} />
          ))}
        </div>
      )}
    </>
  )
}

export function MobileFilters({ title, children }: { title: string; children: ReactNode }) {
  const { route } = useApp()
  const id = useId()
  const [open, toggle] = useFilter(route + '.showFilters', false)
  return (
    <>
      <button
        type="button"
        className="task-disclosure"
        aria-controls={id}
        aria-expanded={open}
        onClick={() => toggle(!open)}
      >
        {title}
        <span aria-hidden="true">{open ? '−' : '+'}</span>
      </button>
      <div id={id} className="stack tight task-filter-body" data-active={open}>
        {children}
      </div>
    </>
  )
}

export type Assignment = { visits: Visit[]; warning: boolean; signature: string }

export function assignmentSlot(check: Assignment | undefined, slot: string): Assignment | undefined {
  if (!check || slot === 'both') return check
  const visits = check.visits.filter((v) => v.slot === slot)
  return {
    visits,
    warning: visits.some((v) => v.busy || v.clash?.length),
    signature: visits[0]?.signature || '',
  }
}

export function AssignmentPreview({
  check,
  other = false,
  invite = false,
}: {
  check: Assignment
  other?: boolean
  invite?: boolean
}) {
  return (
    <section className="stack tight task-assignment" key={check.signature}>
      <h3>
        {check.visits.length === 1 ? 'Визит' : 'Визиты'} · {check.visits.length}
      </h3>
      {check.visits.map((v) => (
        <div key={v.key} className="subcard stack tight">
          <VisitText v={v} />
          <Warnings v={v} other={other} />
        </div>
      ))}
      {check.warning && (
        <Notice>
          {other ? 'У коллеги есть пересечение.' : 'У тебя есть пересечение.'} Проверь время перед
          подтверждением.
        </Notice>
      )}
      {invite && <small>Пока коллега не примет предложение, ответственность остаётся за тобой.</small>}
    </section>
  )
}
