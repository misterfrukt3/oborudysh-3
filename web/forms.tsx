import { beforeRoleSwitch, tabKey, tabStorage } from './tabStorage'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Check, CloudCheck, CloudOff, RotateCcw } from 'lucide-react'
import { asError, command, demo, tg } from './api'
import type { Application, Diff, Draft, Errors, Mode, PersonData, PublicConfig } from './types'
import {
  affiliations,
  date,
  DiffRows,
  focusField,
  labels,
  levelName,
  unitName,
  Loading,
  Notice,
  useApp,
  useLoad,
  Submit,
  Button,
} from './ui'

const MB = 'Media BMSTU',
  OTHER = 'Другая'
const empty = (): PersonData => ({
  last: '',
  first: '',
  middle: '',
  org: [],
  unit: [],
  note: '',
  other: '',
})
const trim = (x?: string) => (x || '').normalize('NFC').trim().replace(/\s+/gu, ' ')
const validName = (v: string) => /\p{L}/u.test(v) && /^[\p{L}\p{M} '’ʼ‐‑-]+$/u.test(v) && v.length <= 80
const same = (a: unknown, b: unknown) => {
  if (Array.isArray(a) && Array.isArray(b))
    return [...new Set(a)].sort().join('\n') === [...new Set(b)].sort().join('\n')
  return trim(String(a || '')).toLowerCase() === trim(String(b || '')).toLowerCase()
}
export function normalized(d: PersonData, change: boolean) {
  const data: PersonData = { last: trim(d.last), first: trim(d.first), org: d.org }
  if (trim(d.middle)) data.middle = trim(d.middle)
  for (const { parent, field } of affiliations) {
    if (d.org.includes(parent) && d[field]) data[field] = d[field]
  }
  if (d.org.includes(MB)) data.unit = d.unit || []
  if (d.org.includes(OTHER)) data.other = trim(d.other)
  if (d.note?.trim()) data.note = d.note.trim()
  if (!change) data.level = d.org.length && !d.org.includes(MB) ? 'СО/ССФ' : d.level
  return data
}
export function compare(before: PersonData | null, after: PersonData): Diff {
  const diff: Diff = {}
  if (!before) return diff
  for (const key of ['last', 'first', 'middle', 'org', 'faculty', 'squad', 'unit', 'other'] as const) {
    if (!same(before[key], after[key])) diff[key] = [before[key] ?? null, after[key] ?? null]
  }
  return diff
}

function validate(
  data: PersonData,
  c: PublicConfig,
  change: boolean,
  a?: Application,
  explanation?: string,
) {
  const errors: Errors = {}
  for (const [k, v] of [
    ['last', 'фамилии'],
    ['first', 'имени'],
    ['middle', 'отчества'],
  ] as const) {
    const n = data[k]
    if (!n && k !== 'middle') errors[k] = k === 'last' ? 'Укажи фамилию' : 'Укажи имя'
    else if (n && !validName(n)) errors[k] = 'Проверь написание ' + v
  }
  if (!data.org.length) errors.org = 'Выбери хотя бы одну организацию'
  else if (data.org.some((s) => !c.organizations.includes(s) || c.disabledOrgs.includes(s)))
    errors.org = 'Проверь выбор организаций. Регистрация для одной из них закрыта.'
  for (const { parent, field, choices, prompt } of affiliations) {
    if (!data.org.includes(parent)) continue
    const selected = data[field]
    if (!selected) errors[field] = prompt
    else if (!c[choices].includes(selected)) errors[field] = prompt + ' из актуального списка'
  }
  if (data.org.includes(OTHER) && !data.other) errors.other = 'Укажи название организации'
  if (data.org.includes(MB) && !data.unit?.length) errors.unit = 'Выбери хотя бы один отдел Media BMSTU'
  if (data.unit?.some((s) => !c.departments.includes(s))) errors.unit = 'Проверь выбранные отделы'
  if (!change && !c.levels.includes(data.level || '')) errors.level = 'Выбери уровень'
  if (c.requireNote && !data.note) errors.note = 'Оставь комментарий для старшего'
  if (a?.review && !explanation?.trim())
    for (const k of a.review.fields as (keyof PersonData)[]) {
      if (affiliations.some(({ parent, field }) => field === k && !data.org.includes(parent))) continue
      if (!errors[k] && same(a.data[k], data[k]))
        errors[k] = 'Ты пока не исправил данные, которые отметил старший'
    }
  return errors
}

export function attrs(name: string, errors: Errors, desc = false) {
  return {
    id: 'field-' + name,
    'aria-invalid': !!errors[name],
    'aria-describedby':
      [desc ? 'hint-' + name : '', errors[name] ? 'err-' + name : ''].filter(Boolean).join(' ') ||
      undefined,
  }
}
export function Field({
  name,
  title,
  errors,
  children,
  hint,
  group = false,
  remark,
}: {
  name: string
  title: string
  errors: Errors
  children: ReactNode
  hint?: string
  group?: boolean
  remark?: string
}) {
  const common = (
    <>
      {(hint || remark) && (
        <div id={'hint-' + name} className="hint">
          {hint}
          {remark && (
            <div className="remark">
              <b>Необходимо исправить</b>
              {remark}
            </div>
          )}
        </div>
      )}
      {children}
      {errors[name] && (
        <div className="error" role="alert" id={'err-' + name}>
          {errors[name]}
        </div>
      )}
    </>
  )
  return group ? (
    <fieldset className="field" {...attrs(name, errors, !!(hint || remark))}>
      <legend>{title}</legend>
      {common}
    </fieldset>
  ) : (
    <div className="field">
      <label htmlFor={'field-' + name}>{title}</label>
      {common}
    </div>
  )
}

export function Choices({
  items,
  value,
  onChange,
  disabled = [],
  short = false,
  format,
}: {
  items: string[]
  value: string[]
  onChange: (v: string[]) => void
  disabled?: string[]
  short?: boolean
  format?: (v: string) => string
}) {
  return (
    <div className="chips">
      {items.map((s) => (
        <button
          type="button"
          aria-pressed={value.includes(s)}
          disabled={disabled.includes(s) && !value.includes(s)}
          key={s}
          onClick={() => onChange(value.includes(s) ? value.filter((k) => k !== s) : [...value, s])}
        >
          {value.includes(s) && <Check size={16} />}
          {short ? unitName(s) : format ? format(s) : s}
        </button>
      ))}
    </div>
  )
}
export function Radio({
  items,
  value,
  onChange,
  name,
}: {
  items: string[]
  value?: string
  onChange: (v: string) => void
  name: string
}) {
  return (
    <div className="radios">
      {items.map((v) => (
        <label key={v}>
          <input type="radio" name={name} value={v} checked={value === v} onChange={() => onChange(v)} />
          {name === 'level' || name === 'approved-level' ? levelName(v) : v}
        </label>
      ))}
    </div>
  )
}

// Hidden choices live only in the open form. A saved draft must be valid even
// if a catalogue entry was removed after the form was opened.
function draftContent(value: PersonData, config: PublicConfig) {
  const data = { ...value }
  for (const { parent, field, choices } of affiliations) {
    const selected = value[field]
    if (!value.org.includes(parent) || !selected || !config[choices].includes(selected)) delete data[field]
  }
  return data
}

type Backup = { version: number; data: PersonData }
// Real accounts keep unsaved edits within this document only. On reload the
// authenticated server draft is the source of truth. Local demo data is synthetic.
const pageDrafts = new Map<string, Backup>()
const localDemo = demo && !tg?.initData
function backup(id: string, value?: Backup) {
  if (!localDemo) {
    if (value) pageDrafts.set(id, value)
    else pageDrafts.delete(id)
    return
  }
  try {
    if (value) tabStorage.setItem(id, JSON.stringify(value))
    else tabStorage.removeItem(id)
  } catch {
    // The server draft is independent of browser storage.
  }
}

const draftKey = (data: PersonData | null) => JSON.stringify(data, Object.keys(data || {}).sort())
type EditProps = { scenario: string; change: boolean; application?: Application; initial: PersonData }
function readBackup(id: string): Backup | null {
  try {
    return localDemo ? JSON.parse(tabStorage.getItem(id) || 'null') : pageDrafts.get(id) || null
  } catch {
    return null
  }
}
function useDraft({ scenario, change, initial, application }: EditProps, server: Draft) {
  const { b, switchRole, route } = useApp()
  const prefix = tabKey('draft-' + b.me.id + '-' + scenario + '-')
  const id = prefix + server.baseVersion
  const previous =
    server.baseVersion > 0 && (scenario === 'profile' || !!application?.review)
      ? prefix + (server.baseVersion - 1)
      : ''
  const path = '/registration/drafts/' + scenario
  const [state, setState] = useState<'ready' | 'saved' | 'saving' | 'offline' | 'conflict'>('ready')
  const version = useRef(server.version),
    pending = useRef<Promise<void> | null>(null)
  const active = useRef(true),
    cleared = useRef(false),
    dirty = useRef(false)
  const fallback = useRef<Backup | null>(null)
  const [data, setData] = useState<PersonData>(() => {
    fallback.current = readBackup(id) || (previous ? readBackup(previous) : null)
    const value = { ...empty(), ...(fallback.current?.data || server.data || initial) }
    if (change) delete value.level

    return value
  })
  const current = useRef(data)
  const conflict = useRef(false)
  const markConflict = () => {
    conflict.current = true
    if (active.current) {
      local()
      setState('conflict')
    }
  }
  const local = () =>
    backup(id, { data: draftContent(current.current, b.config), version: version.current })
  const clear = () => {
    dirty.current = false
    cleared.current = true
    backup(id)
  }
  const save = async (keepalive = false) => {
    if (cleared.current || !dirty.current || conflict.current) return
    if (pending.current) {
      await pending.current
      return
    }
    pending.current = (async () => {
      while (dirty.current && !cleared.current) {
        const payload = current.current
        if (active.current) setState('saving')
        try {
          const r = await command(
            path,
            {
              version: version.current,
              baseVersion: server.baseVersion,
              data: draftContent(payload, b.config),
            },
            'PUT',
            keepalive,
          )
          version.current = r.version!
          if (cleared.current) return
          // The old instance can receive its reply after another form has
          // already saved a different local edit in the same tab.
          if (
            !active.current &&
            draftKey(readBackup(id)?.data || null) !== draftKey(draftContent(current.current, b.config))
          )
            return
          if (payload === current.current) {
            dirty.current = false
            backup(id)
            if (active.current) setState('saved')
          } else local()
        } catch (e) {
          if (cleared.current) return
          conflict.current = asError(e).status === 409
          if (active.current) setState(conflict.current ? 'conflict' : 'offline')
          return
        }
      }
    })()
    await pending.current
    pending.current = null
  }
  const set = (v: PersonData) => {
    setData(v)
    current.current = v
    dirty.current = true
    local()
    if (!conflict.current) setState('saving')
  }
  useEffect(() => {
    active.current = true
    if (fallback.current) {
      if (draftKey(fallback.current.data) === draftKey(server.data)) backup(id)
      else if (fallback.current.version !== server.version) {
        // Keep the version the author actually saw. Reopening or typing while
        // in conflict must not make an older edit current.
        version.current = fallback.current.version
        markConflict()
      } else {
        dirty.current = true
        local()
      }
      if (previous) backup(previous)
    }
    const hide = () => {
      void save(true)
    }
    const resume = () => {
      void save()
    }
    const stop = beforeRoleSwitch(async () => {
      await save()
      if (dirty.current && !conflict.current)
        throw new Error('Не удалось сохранить анкету. Проверь связь и повтори.')
    })
    window.addEventListener('pagehide', hide)
    window.addEventListener('online', resume)
    return () => {
      stop()
      active.current = false
      window.removeEventListener('pagehide', hide)
      window.removeEventListener('online', resume)
      hide()
    }
  }, [])
  useEffect(() => {
    const t = setTimeout(() => void save(), 240)
    return () => clearTimeout(t)
  }, [data])
  const reset = () => {
    clear()
    if (b.phoneRole) void switchRole(b.phoneRole, route)
    else window.location.reload()
  }
  return { data, set, save, state, clear, reset, conflict, markConflict, version, active }
}

export function RegistrationPause({ mode }: { mode: Mode }) {
  return (
    <Notice>
      <strong>Регистрация приостановлена</strong>
      {mode.reason && <p>{mode.reason}</p>}
      <p>{mode.until ? 'Планируем открыть ' + date(mode.until, true) : 'Дата открытия пока неизвестна.'}</p>
      <p>Черновик можно редактировать. Отправить анкету повторно получится после паузы.</p>
    </Notice>
  )
}

export function Editor({
  scenario,
  change = false,
  application,
}: {
  scenario: string
  change?: boolean
  application?: Application
}) {
  const { b } = useApp()
  const draft = useLoad<Draft>(
    '/registration/drafts/' + scenario,
    scenario + ':' + (application?.version || (change ? b.me.profileVersion : 0)),
  )
  const initial =
    application?.data || (change ? b.me.profile : scenario === 'wrong' ? b.match?.data : null) || empty()
  if (!draft.data) return <Loading error={draft.error} retry={draft.retry} />
  return (
    <EditorForm
      key={[b.me.id, b.training?.generation, scenario, draft.data.baseVersion].join('-')}
      server={draft.data}
      scenario={scenario}
      change={change}
      application={application}
      initial={initial}
    />
  )
}

function EditorForm(props: EditProps & { server: Draft }) {
  const { scenario, change, application: a, server } = props
  const { b, busy, send } = useApp()
  const {
    data: d,
    set,
    save,
    state,
    clear,
    reset,
    conflict,
    markConflict,
    version,
    active,
  } = useDraft(props, server)
  const [errs, errors] = useState<Errors>({})
  const [compared, setCompared] = useState<number>()
  const needsComparison = !!a?.stale || server.previousBase !== undefined
  const rebased = compared !== undefined && compared === b.me.profileVersion
  const switching = server.baseVersion !== (a?.version ?? (change ? b.me.profileVersion : 0))
  const [lock, setLock] = useState(false)
  const paused = a?.kind === 'registration' && !b.rights.register
  const submitDisabled = paused || lock || busy || switching || state === 'conflict'
  const c = b.config
  const normalizedData = normalized(d, change)
  const validation = (v: PersonData) => validate(normalized(v, change), c, change, a, v.explanation)
  const patch = (k: keyof PersonData, value: string | string[]) => {
    const v = { ...d, [k]: value }
    set(v)
    const fresh = validation(v)
    errors((last) =>
      Object.fromEntries(
        Object.entries(last).filter(
          ([field]) => !!fresh[field] && !(k === 'org' && ['unit', 'other'].includes(field)),
        ),
      ),
    )
  }
  const changeList = compare(b.me.profile, normalizedData)
  const remark = (k: string) => (a?.review?.fields.includes(k) ? a.review.reason : undefined)
  const [target] = useState(() =>
    a?.review?.fields.find(
      (k) => !affiliations.some(({ parent, field }) => field === k && !d.org.includes(parent)),
    ),
  )
  useLayoutEffect(() => {
    if (target) focusField(target)
  }, [target])
  const bad = (e: Errors) => {
    errors(e)
    focusField(Object.keys(e)[0])
  }
  const textField = (
    k: 'last' | 'first' | 'middle' | 'other' | 'note' | 'explanation',
    title = labels[k],
    hint?: string,
  ) => {
    const common = {
      ...attrs(k, errs, !!(hint || remark(k))),
      value: d[k] || '',
      autoComplete: 'off',
      name: k,
    }
    return (
      <Field key={k} name={k} errors={errs} title={title} hint={hint} remark={remark(k)}>
        {k === 'note' || k === 'explanation' ? (
          <>
            <textarea {...common} rows={3} maxLength={2000} onChange={(e) => patch(k, e.target.value)} />
            <small className="counter">{(d[k] || '').length} / 2000</small>
          </>
        ) : (
          <input
            {...common}
            maxLength={k === 'other' ? 100 : 80}
            type="text"
            onChange={(e) => patch(k, e.target.value)}
          />
        )}
      </Field>
    )
  }
  const submit = async () => {
    if (submitDisabled) return
    const issues = validation(d)
    if (change && !Object.keys(changeList).length && !Object.keys(issues).length)
      issues.form = 'Укажи, какие данные должны измениться.'
    if (needsComparison && !rebased)
      issues.rebase = 'Сравни новые данные с предложением и подтверди отправку'
    if (Object.keys(issues).length) {
      bad(issues)
      return
    }
    setLock(true)
    try {
      await save()
      if (conflict.current || !active.current) return
      const body = a
        ? {
            action: 'resubmit',
            data: normalizedData,
            explanation: d.explanation?.trim() || '',
            version: a.version,
            ...(a.stale ? { profileVersion: compared } : {}),
          }
        : change
          ? {
              data: normalizedData,
              version: server.baseVersion,
              ...(needsComparison ? { comparedVersion: compared } : {}),
            }
          : { action: 'submit', scenario, version: b.me.version, data: normalizedData }
      const outcome = await send(
        a ? '/applications/' + a.number + '/actions' : change ? '/me/changes' : '/registration/actions',
        { ...body, draftVersion: version.current },
        {
          then: change ? 'status' : 'entry',
          onError: (e) =>
            e.code === 'DRAFT_CHANGED'
              ? markConflict()
              : bad(Object.keys(e.fields).length ? e.fields : { form: e.message }),
        },
      )
      if (outcome) clear()
    } finally {
      setLock(false)
    }
  }
  return (
    <form
      id="member-form"
      inert={lock || busy}
      data-pending={lock || undefined}
      className="stack member-form"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <div className="readonly">
        <span>Имя в Telegram</span>
        <strong>{b.me.username ? '@' + b.me.username : 'Не указано'}</strong>
      </div>
      {a?.review?.reason && (
        <Notice>
          <strong>{a.status === 'rejected' ? 'Причина отказа' : 'Замечание старшего'}</strong>
          <p>{a.review.reason}</p>
        </Notice>
      )}
      {change && (
        <Notice>
          До решения старшего действуют прежние данные и права. Ник и уровень здесь изменить нельзя.
        </Notice>
      )}
      {errs.form && (
        <div role="alert" className="error" id="field-form" tabIndex={-1}>
          {errs.form}
        </div>
      )}
      {textField('last')}
      {textField('first')}
      {textField('middle', 'Отчество, если есть')}
      <Field
        name="org"
        title="Организации"
        errors={errs}
        group
        hint="Можно выбрать несколько организаций. Действует самый высокий подтверждённый допуск."
        remark={remark('org')}
      >
        <Choices
          items={[...new Set([...c.organizations, ...d.org])]}
          value={d.org}
          disabled={c.disabledOrgs}
          onChange={(v) => patch('org', v)}
        />
      </Field>
      {affiliations.map(({ parent, field, choices, prompt }) => {
        if (!d.org.includes(parent)) return null
        const options = c[choices]
        const selected = d[field] || ''
        const stale = !!selected && !options.includes(selected)
        return (
          <Field
            key={field}
            name={field}
            title={labels[field]}
            errors={errs}
            remark={remark(field)}
            hint={stale ? 'Список изменился. ' + prompt + ' заново.' : undefined}
          >
            <select
              {...attrs(field, errs, stale || !!remark(field))}
              name={field}
              value={selected}
              required
              onChange={(e) => patch(field, e.target.value)}
            >
              <option value="" disabled>
                {prompt}
              </option>
              {stale && (
                <option value={selected} disabled>
                  {selected} · недоступно
                </option>
              )}
              {options.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            {selected.length > 20 && <small>{selected}</small>}
          </Field>
        )
      })}
      {d.org.includes(OTHER) && textField('other')}
      {d.org.includes(MB) && (
        <Field
          name="unit"
          title={labels.unit}
          errors={errs}
          group
          hint="Можно выбрать несколько отделов."
          remark={remark('unit')}
        >
          <Choices
            items={[...new Set([...c.departments, ...(d.unit || [])])]}
            disabled={(d.unit || []).filter((s) => !c.departments.includes(s))}
            value={d.unit || []}
            onChange={(v) => patch('unit', v)}
            short
          />
        </Field>
      )}
      {!change && (
        <Field
          name="level"
          title="Какой у тебя уровень?"
          errors={errs}
          group
          hint={
            d.org.length && !d.org.includes(MB)
              ? 'Для сторонних организаций действует допуск ССФ.'
              : 'Уровень доступа подтвердит старший администратор.'
          }
          remark={remark('level')}
        >
          <Radio
            items={d.org.length && !d.org.includes(MB) ? ['СО/ССФ'] : c.levels}
            value={normalizedData.level}
            onChange={(v) => patch('level', v)}
            name="level"
          />
        </Field>
      )}
      {textField(
        'note',
        labels.note + (c.requireNote ? '' : ' · необязательно'),
        'Объясни, что не совпало с найденными данными, или расскажи о своей ситуации.',
      )}
      {a?.review &&
        textField(
          'explanation',
          labels.explanation,
          'Если отмеченные сведения верны, объясни почему. Одного пояснения достаточно для всех полей.',
        )}
      {change && (
        <section className="subcard">
          <h3>Сравнение с профилем</h3>
          <DiffRows diff={changeList} after="Предлагается" />
        </section>
      )}
      {needsComparison && (
        <Field group name="rebase" title="Профиль обновился" errors={errs}>
          <label className="check">
            <input
              type="checkbox"
              checked={rebased}
              onChange={(e) => {
                setCompared(e.target.checked ? b.me.profileVersion : undefined)
                errors(({ rebase, ...rest }) => rest)
              }}
            />
            Я сверил изменения с новым профилем
          </label>
        </Field>
      )}
      {state === 'conflict' ? (
        <Notice tone="error">
          Другую версию черновика уже сохранили. Твой текст остался в этой вкладке. Скопируй нужное перед
          загрузкой новой версии.
          <Button kind="secondary" onClick={reset}>
            <RotateCcw />
            Загрузить сохранённый
          </Button>
        </Notice>
      ) : (
        <div className="statusline" role="status">
          {state === 'offline' ? (
            <>
              <CloudOff size={17} />
              {localDemo
                ? 'Сохранили ввод на устройстве.'
                : 'Сохранить не удалось. Не закрывай вкладку.'}{' '}
              <button type="button" className="textlink" onClick={() => void save()}>
                Повторить
              </button>
            </>
          ) : (
            <>
              <CloudCheck size={17} />
              {state === 'saving'
                ? 'Сохраняем…'
                : state === 'saved'
                  ? 'Черновик сохранён'
                  : 'Ввод сохраняется автоматически'}
            </>
          )}
        </div>
      )}
      {paused && <RegistrationPause mode={c.registration} />}
      <div className="sticky-action">
        <Submit disabled={submitDisabled}>
          {a ? 'Отправить повторно' : change ? 'Отправить изменения' : 'Отправить на проверку'}
        </Submit>
      </div>
    </form>
  )
}
