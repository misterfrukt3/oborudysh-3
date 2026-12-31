import { useLayoutEffect, useRef, useState } from 'react'
import { ChartColumn, ChevronDown, ChevronRight, Coins, Send } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, useApp, useLoad } from './ui'
import {
  Choices,
  day,
  dayText,
  DownloadBook,
  hex,
  Restore,
  Screen,
  Select,
  useSelection,
} from './reports-common'

type Metric = string | number | null
type Source = {
  link: string
  label?: string
  actor?: string
  action: string
  at: string | null
  day?: string
  reason?: string
  version?: number
  units?: number
  points?: number
  score?: string
}
type Table = {
  note?: string
  sourceKeys?: string[]
  sources?: Record<string, number[]>[]
  title: string
  columns: string[]
  rows: Metric[][]
  links: string[][]
  linkLabels: Record<string, string>
  heat?: boolean
}
type Report = {
  from: string
  to: string
  previousFrom: string
  previousTo: string
  updated: string
  section: string
  metrics: [string, number | null, number | null][]
  tables: Table[]
  records?: Source[]
  months?: { values: [string, ...number[]] }[]
  catalog?: Category[]
}
type Category = { id: number; label: string; models: number; units: number; rental: number }
type Options = { from: string; orgs: string[]; units: string[] }
type Filters = {
  period: string
  start: string
  end: string
  before: string
  until: string
  kind: string
  org: string
  unit: string
  comparison: string
}
const choices = {
  overview: 'Обзор',
  gear: 'Техника',
  rooms: 'Студии',
  people: 'Пользователи и организации',
  staff: 'Сотрудники',
  support: 'Обращения',
  quality: 'Проблемы и ремонты',
}
const periods = {
  today: 'Сегодня',
  week: 'Неделя',
  month: 'Месяц',
  term: 'Семестр',
  study: 'Учебный год',
  year: 'Календарный год',
  all: 'Всё время',
  range: 'Свой период',
}
const labels = ['Закрыты', 'Отказы', 'Отмены', 'Истёк срок', 'Другие', 'В работе']
const fy = (s: string) => new Date(s + 'T00:00:00Z')
const iso = (d: Date) => d.toISOString().slice(0, 10)
const shift = (s: string, n: number) => iso(new Date(fy(s).valueOf() + n * 86400000))
const ymd = (y: number, m: number, d = 1) => iso(new Date(Date.UTC(y, m - 1, d)))
function range(today: string, first: string, f: Filters) {
  const t = fy(today)
  const year = t.getUTCFullYear()
  const month = t.getUTCMonth() + 1
  let start = today,
    end = today,
    before = '',
    until = ''
  switch (f.period) {
    case 'week':
      start = shift(today, -((t.getUTCDay() + 6) % 7))
      break
    case 'month':
      start = ymd(year, month)
      before = ymd(year, month - 1)
      until = shift(start, -1)
      break
    case 'term':
      start = month >= 9 ? ymd(year, 9) : month < 2 ? ymd(year - 1, 9) : ymd(year, 2)
      break
    case 'study':
      start = ymd(month >= 9 ? year : year - 1, 9)
      break
    case 'year':
      start = ymd(year, 1)
      before = ymd(year - 1, 1)
      until = shift(start, -1)
      break
    case 'all':
      start = first
      break
    case 'range':
      start = f.start
      end = f.end
      break
  }
  if (f.comparison === 'custom') {
    before = f.before
    until = f.until
  }
  return { start, end, before, until }
}
const format = (v: Metric) =>
  typeof v === 'number' ? v.toLocaleString('ru-RU', { maximumFractionDigits: 3 }) : (v ?? '—')

function SourceList({
  table: t,
  records,
  selection: [row, col],
  close,
}: {
  table: Table
  records: Source[]
  selection: [number, number]
  close: () => void
}) {
  const { go } = useApp()
  const [limit, more] = useState(20)
  const [, filterJournal] = useSelection('journal', { q: '', from: '', to: '', kind: '', state: '' })
  const key = t.sourceKeys![col]
  const ids = [...(t.sources?.[row]?.[key] || [])].sort((a, b) => a - b)
  const title =
    key === 'reviewed'
      ? 'Рассмотренные заявки'
      : key === 'declined'
        ? 'Отказы'
        : col === 0
          ? 'Исходные записи'
          : t.columns[col]
  const open = (source: Source) => {
    if (source.score) filterJournal({ q: source.score, from: '', to: '', kind: '', state: '' })
    close()
    go(source.link)
  }
  return (
    <Modal title={title} close={close}>
      <div className="rp-sources stack tight">
        <strong>{t.rows[row][0]}</strong>
        <small>
          {col > 0 && t.columns[col] + ' · ' + format(t.rows[row][col]) + '. '}
          Записей · {ids.length}
        </small>
        {key === 'reviewed' && <small>Последнее решение сотрудника по каждой заявке за период.</small>}
        {key === 'days' && <small>Последнее действие каждого сотрудника за рабочий день.</small>}
        {ids.slice(0, limit).map((id) => {
          const s = records[id]
          return (
            <button type="button" className="rp-source" key={id} onClick={() => open(s)}>
              <span className="stack compact">
                <strong>{s.label || (s.day ? 'Итоги за ' + dayText(s.day) : 'Начисление')}</strong>
                <span>
                  {s.action}
                  {s.units !== undefined && ' · ' + s.units + ' шт.'}
                  {s.points !== undefined && ' · ' + format(s.points)}
                  {s.version && ' · версия ' + s.version}
                </span>
                {s.actor && s.actor !== t.rows[row][0] && <small>{s.actor}</small>}
                <small>
                  {s.at ? date(s.at, true) : 'Бронь на ' + dayText(s.day!) + ' · время открытия неизвестно'}
                </small>
                {s.reason && <span>{s.reason}</span>}
                {s.score && <small>Открыть в журнале баллов</small>}
              </span>
              <ChevronRight size={18} />
            </button>
          )
        })}
        {limit < ids.length && (
          <Button kind="secondary" onClick={() => more(limit + 20)}>
            Показать ещё
          </Button>
        )}
      </div>
    </Modal>
  )
}

// При возврате из карточки восстанавливаем только геометрию четырёх таблиц.
// Смена пользователя, ревизии или фильтров исключает прежние номера строк.
const positions = new Map<
  string,
  {
    scope: string
    sections: boolean[]
    left: number
    top: number
    limit: number
  }
>()

function DataTable({
  table: t,
  open = false,
  records,
  path,
}: {
  table: Table
  open?: boolean
  records?: Source[]
  path?: string
}) {
  const { b, go } = useApp()
  const [selected, select] = useState<string[]>()
  const [selection, inspect] = useState<[number, number]>()
  const root = useRef<HTMLDetailsElement>(null)
  const scope = records ? JSON.stringify([b.me.id, b.training?.generation, b.revision, path]) : ''
  const saved = positions.get(t.title)
  const [limit, more] = useState(saved?.scope === scope ? saved.limit : 40)
  useLayoutEffect(() => {
    const el = root.current
    if (!scope || !el) return
    const scroll = el.querySelector<HTMLElement>('.rp-scroll')
    const sections = [el, ...el.querySelectorAll<HTMLDetailsElement>('details')]
    const prior = positions.get(t.title)
    if (prior?.scope === scope) {
      sections.forEach((s, i) => {
        s.open = prior.sections[i] ?? s.open
      })
      scroll?.scrollTo(prior.left, prior.top)
    }
    return () => {
      positions.set(t.title, {
        scope,
        sections: [el, ...el.querySelectorAll<HTMLDetailsElement>('details')].map((s) => s.open),
        left: scroll?.scrollLeft || 0,
        top: scroll?.scrollTop || 0,
        limit: Math.max(40, el.querySelectorAll('tbody tr').length),
      })
    }
  }, [scope, t.title])
  const staff = !!t.sourceKeys?.includes('days')
  const count = staff && t.rows.length ? t.rows.length - 1 : t.rows.length
  const indices = Array.from({ length: Math.min(count, limit) }, (_, i) => i)
  if (staff && t.rows.length) indices.unshift(count)
  const metric = (row: number, col: number, compact = false) => {
    const value = format(t.rows[row][col])
    const label = col ? t.columns[col] : t.title
    const text =
      compact && col ? (
        <>
          <span>{label}</span>
          <strong>{value}</strong>
        </>
      ) : (
        value
      )
    const key = t.sourceKeys![col]
    return t.sources?.[row][key]?.length ? (
      <button
        type="button"
        className="rp-metric"
        aria-label={col ? t.rows[row][0] + ' · ' + label + ' · ' + value : label + ' · ' + value}
        aria-haspopup="dialog"
        onClick={() => inspect([row, col])}
      >
        {text}
        {!col && <ChevronRight size={14} />}
      </button>
    ) : (
      <span className="rp-metric">{text}</span>
    )
  }
  const max = t.heat ? Math.max(1, ...t.rows.flatMap((r) => r.slice(1).map(Number))) : 1
  const openLinks = (links: string[]) => {
    const targets = [...new Set(links)]
    if (targets.length === 1) go(targets[0])
    else select(targets)
  }
  return (
    <details
      ref={root}
      className={'panel rp-details' + (t.sources ? ' rp-breakdown' : '')}
      open={open || undefined}
    >
      <summary>
        {t.title} · {count}
        {t.sources && <ChevronDown size={18} />}
      </summary>
      {t.note && <p className="rp-note">{t.note}</p>}
      {!t.rows.length ? (
        <p>Нет данных за этот период.</p>
      ) : (
        <>
          {t.sources && (
            <div className="rp-compact-rows" aria-label={t.title}>
              {indices.map((idx) => {
                const row = t.rows[idx]
                const fields = (
                  <div className="rp-compact-fields">
                    {row.slice(1).map((_, i) => (
                      <div key={i}>{metric(idx, i + 1, true)}</div>
                    ))}
                  </div>
                )
                return staff ? (
                  <details className="rp-staff-card" key={idx}>
                    <summary>
                      <span>
                        {row[0]}
                        <small>
                          Выдачи · {row[t.sourceKeys!.indexOf('issue')]} · Приёмы ·{' '}
                          {row[t.sourceKeys!.indexOf('take')]}
                        </small>
                      </span>
                      <ChevronDown size={18} />
                    </summary>
                    {fields}
                  </details>
                ) : (
                  <div key={idx} className="rp-staff-card">
                    {metric(idx, 0)}
                    {fields}
                  </div>
                )
              })}
            </div>
          )}
          <div
            className={'rp-scroll' + (t.heat ? ' rp-heat' : '')}
            role="region"
            aria-label={t.title}
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  {t.columns.map((h, i) => (
                    <th key={i} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {indices.map((idx) => (
                  <tr key={idx}>
                    {t.rows[idx].map((v, i) => (
                      <td
                        key={i}
                        style={
                          t.heat && i && v
                            ? {
                                background:
                                  'color-mix(in srgb, var(--solid) ' +
                                  Math.round(15 + (Number(v) / max) * 70) +
                                  '%, var(--paper))',
                                color: Number(v) / max > 0.55 ? 'white' : 'var(--ink)',
                              }
                            : undefined
                        }
                      >
                        {t.sources ? (
                          metric(idx, i)
                        ) : !i && t.links[idx]?.length ? (
                          <button
                            type="button"
                            className="textlink"
                            onClick={() => openLinks(t.links[idx])}
                          >
                            {v}
                            <ChevronRight size={14} />
                          </button>
                        ) : (
                          (v ?? '—')
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {limit < count && (
            <Button kind="secondary" onClick={() => more(limit + 80)}>
              Показать ещё
            </Button>
          )}
        </>
      )}
      {selection && records && t.sources?.[selection[0]] && (
        <SourceList records={records} table={t} selection={selection} close={() => inspect(undefined)} />
      )}
      {selected && (
        <Modal title="Исходные записи" close={() => select(undefined)}>
          <div className="stack tight">
            {selected.map((url) => (
              <Button kind="secondary" key={url} onClick={() => go(url)}>
                {t.linkLabels[url] ||
                  (url.startsWith('talk/') ? 'Обращение №' + url.split('/').pop() : 'Открыть заявку')}
              </Button>
            ))}
          </div>
        </Modal>
      )}
    </details>
  )
}
function Outcome({ months }: { months: NonNullable<Report['months']> }) {
  const total = labels.map((_, i) => months.reduce((n, m) => n + Number(m.values[i + 1]), 0))
  const result = total.slice(0, -1).reduce((a, b) => a + b, 0)
  return (
    <section className="panel stack">
      <h2>Исходы по месяцам</h2>
      {!months.length ? (
        <p>За этот период заявок нет.</p>
      ) : (
        <>
          <p>
            {result} с конечным исходом · ещё в работе {total[5]}
          </p>
          <div className="rp-legend">
            {labels.slice(0, -1).map((l, i) => (
              <small key={l}>
                <i className={'rp-bar-' + i} />
                {l} · {total[i]} ({result ? Math.round((total[i] * 1000) / result) / 10 : 0}%)
              </small>
            ))}
          </div>
          {months.map(({ values: [title, ...counts] }) => {
            const all = counts.slice(0, -1).reduce((a, b) => a + b, 0)
            return (
              <div key={title} className="stack compact">
                <div className="rp-emphasis">
                  <span>{title}</span>
                  <strong>{all}</strong>
                </div>
                <div
                  className="rp-bar"
                  role="img"
                  aria-label={counts.map((n, i) => labels[i] + ' ' + n).join(', ')}
                >
                  {counts.slice(0, -1).map((v, i) => (
                    <span
                      className={'rp-bar-' + i}
                      key={i}
                      style={{ width: all ? (v * 100) / all + '%' : 0 }}
                    />
                  ))}
                </div>
              </div>
            )
          })}
          <DataTable
            table={{
              title: 'Итоги по месяцам',
              columns: ['Месяц', ...labels],
              rows: [...months.map((m) => m.values), ['Всего', ...total]],
              links: [],
              linkLabels: {},
            }}
            open
          />
        </>
      )}
    </section>
  )
}
function CategoryModels({ category, close }: { category: Category; close: () => void }) {
  const { b, go } = useApp()
  const q = useLoad<{ models: { categoryId: number; id: number; name: string }[] }>('/stock', b.revision)
  return (
    <Modal title={category.label} close={close}>
      {q.data ? (
        <div className="stack tight">
          {q.data.models
            .filter((m) => m.categoryId === category.id)
            .map((m) => (
              <Button key={m.id} kind="secondary" onClick={() => go('inventory/' + m.id)}>
                {m.name}
              </Button>
            ))}
        </div>
      ) : (
        <Loading error={q.error} retry={q.retry} />
      )}
    </Modal>
  )
}
function Catalog({ list, at }: { list: Category[]; at: string }) {
  const [measure, pick] = useSelection<'units' | 'models'>('catalog', 'models')
  const [selected, select] = useState<Category>()
  const sum = list.reduce((s, x) => s + x[measure], 0)
  const order = [...list].sort((a, b) => b[measure] - a[measure])
  const max = Math.max(1, order[0]?.[measure] || 0)
  return (
    <section className="panel stack">
      <h2>Каталог по категориям</h2>
      <small>Текущий срез · {date(at)}</small>
      <Choices
        label="Единица подсчёта"
        value={measure}
        options={{ models: 'Позиции', units: 'Экземпляры' }}
        change={(key) => pick(key as 'models' | 'units')}
      />
      <p>
        Всего · {sum}. В рентале · {list.reduce((s, x) => s + x.rental, 0)} экз.
      </p>
      {order.map((x) => (
        <button type="button" key={x.id} className="rp-category stack compact" onClick={() => select(x)}>
          <span className="rp-emphasis">
            <span>{x.label}</span>
            <strong>
              {x[measure]} · {sum ? Math.round((x[measure] * 1000) / sum) / 10 : 0}%
            </strong>
          </span>
          <span className="rp-bar">
            <span style={{ width: (x[measure] * 100) / max + '%' }} />
          </span>
        </button>
      ))}
      {selected && <CategoryModels category={selected} close={() => select(undefined)} />}
    </section>
  )
}
function Dates({ a, b, edit }: { a: string; b: string; edit: (start: string, end: string) => void }) {
  return (
    <div className="rp-grid">
      <label className="field">
        Начало
        <input type="date" value={a} onChange={(e) => edit(e.target.value, b)} />
      </label>
      <label className="field">
        Конец
        <input type="date" value={b} onChange={(e) => edit(a, e.target.value)} />
      </label>
    </div>
  )
}
function ReportScreen({ options }: { options: Options }) {
  const { b, send, busy, go } = useApp()
  const today = day(b.now)
  const initial: Filters = {
    period: 'month',
    start: today,
    end: today,
    before: shift(today, -1),
    until: shift(today, -1),
    kind: 'all',
    org: '',
    unit: '',
    comparison: 'previous',
  }
  const [section, choose] = useSelection('analytics', 'overview')
  const [f, apply] = useSelection('filters', initial)
  const edit = (delta: Partial<Filters>) => apply({ ...f, ...delta })
  const { start, end, before, until } = range(today, options.from, f)
  const support = section === 'support'
  const ok =
    start && end && start <= end && (f.comparison !== 'custom' || (before && until && before <= until))
  const path = [
    section,
    start,
    end,
    support ? 'all' : f.kind,
    hex(support ? '' : f.org),
    hex(support ? '' : f.unit),
    ...(before && until ? [before, until] : []),
  ].join('/')
  const q = useLoad<Report>(ok ? '/reports/stats/' + path : null, b.revision)
  const x = q.data
  const select = (values: string[]) => Object.fromEntries(['', ...values].map((k) => [k, k || 'Все']))
  return (
    <>
      <Choices label="Раздел отчёта" options={choices} value={section} change={choose} />
      <div className="panel stack tight">
        <div className="rp-grid">
          <Select label="Период" value={f.period} options={periods} change={(period) => edit({ period })} />
          <Select
            label="Сравнить"
            value={f.comparison}
            options={{ previous: 'С предыдущим периодом', custom: 'С выбранным периодом' }}
            change={(comparison) => edit({ comparison })}
          />
        </div>
        {f.period === 'range' && (
          <Dates a={f.start} b={f.end} edit={(start, end) => edit({ start, end })} />
        )}
        {f.comparison === 'custom' && (
          <fieldset className="field">
            <legend>Период сравнения</legend>
            <Dates a={f.before} b={f.until} edit={(before, until) => edit({ before, until })} />
          </fieldset>
        )}
        {support ? (
          <Notice>
            Здесь только доступные тебе обращения. Группировка по участникам и оценки отдельных сотрудников
            исключены.
          </Notice>
        ) : (
          <>
            <Choices
              label="Тип брони"
              options={{
                all: 'Вместе',
                equipment: 'Оборудование',
                '626': 'Студия 626',
                '628': 'Студия 628',
              }}
              value={f.kind}
              change={(kind) => edit({ kind })}
            />
            <div className="rp-grid">
              <Select
                label="Организация мероприятия"
                options={select(options.orgs)}
                value={f.org}
                change={(org) => edit({ org })}
              />
              <Select
                label="Отдел"
                options={select(options.units)}
                value={f.unit}
                change={(unit) => edit({ unit })}
              />
            </div>
            {f.unit && <small>Показатели просрочек по отделам исключены.</small>}
            {section === 'staff' && (f.org || f.unit || f.kind !== 'all') && (
              <small>
                С этими фильтрами учитываем только работу и баллы по выбранным броням. Обращения и бонус дня
                исключены.
              </small>
            )}
          </>
        )}
        <button type="button" className="textlink" onClick={() => apply(initial)}>
          Сбросить фильтры
        </button>
      </div>
      {!ok ? (
        <Notice tone="error">Укажи периоды от более ранней даты к поздней.</Notice>
      ) : !x ? (
        <Loading error={q.error} retry={q.retry} />
      ) : (
        <Restore name={'statistics-' + path}>
          <div className="rp-emphasis">
            <h2>
              {dayText(x.from)} — {dayText(x.to)}
            </h2>
            <small>Обновлено · {date(x.updated)}</small>
          </div>
          <small>
            Сравнение · {dayText(x.previousFrom)} — {dayText(x.previousTo)}. Этапы одной заявки могут
            пересекаться.
          </small>
          <div className="rp-metrics">
            {x.metrics.map(([label, value, prior]) => (
              <div key={label} className="panel stack compact">
                <small>{label}</small>
                <strong>{value ?? '—'}</strong>
                <small>Было · {prior ?? '—'}</small>
              </div>
            ))}
          </div>
          {x.months && x.catalog && (
            <div className="rp-grid rp-chart-grid">
              <Outcome months={x.months} />
              <Catalog list={x.catalog} at={x.updated} />
            </div>
          )}
          {x.tables.map((t, i) => (
            <DataTable key={path + t.title} table={t} open={i === 0} records={x.records} path={path} />
          ))}
          <div className="rp-actions">
            <DownloadBook path={'/reports/excel/' + path} />
            <Button
              disabled={busy}
              kind="secondary"
              onClick={async () => {
                const r = await send('/reports/brief/' + path, {})
                if (r?.status === 'sent') go('inbox')
              }}
            >
              <Send size={17} />
              Краткий отчёт себе
            </Button>
          </div>
        </Restore>
      )}
    </>
  )
}
export default function Analytics() {
  const { b, go } = useApp()
  const q = useLoad<Options>('/reports/stats', b.revision)
  return (
    <Screen
      title="Статистика"
      wide
      actions={
        <div className="rp-actions">
          <Button kind="secondary" onClick={() => go('scores')}>
            <Coins size={18} />
            Баллы
          </Button>
          <Button kind="secondary" onClick={() => go('deliveries')}>
            <ChartColumn size={18} />
            Обмен
          </Button>
        </div>
      }
    >
      {q.data ? <ReportScreen options={q.data} /> : <Loading error={q.error} retry={q.retry} />}
    </Screen>
  )
}
