import { useState } from 'react'
import { BadgePlus, Check, SlidersHorizontal } from 'lucide-react'
import { Button, date, Loading, Modal, Notice, Submit, Tag, useApp, useLoad } from './ui'
import {
  Check as Checkbox,
  day,
  dayText,
  DownloadBook,
  hex,
  Restore,
  Screen,
  Select,
  useSelection,
} from './reports-common'
import type { Config } from './reports-common'
import { ExchangeStatus } from './reports-settings'
import type { Exchanges } from './reports-settings'
type Score = {
  id: string
  uid: number
  label: string
  at: string
  booking?: number
  bookingLabel?: string
  day?: string
  kind: string
  amount: number
  rate: number
  reason: string
  original?: string
  actor?: string
  title: string
  state: string
  error?: string
  sent?: string
}
type Winner = {
  uid: number
  name: string
  count: number
  actions: { kind: string; booking: number; bookingLabel: string; at?: number }[]
}
type RateKey = 'equipment' | 'open626' | 'receive626' | 'open628' | 'receive628' | 'bonus'
type Rates = Record<RateKey, number> & { enabled: boolean }
type Data = {
  rows: Score[]
  daily: { day: string; winners: Winner[] }[]
  exchange: Exchanges
  rates: Config<Rates>
  labels: Record<string, string>
}
const states = { sent: 'Передано', waiting: 'В очереди', error: 'Ошибка' }
const money = (n: number) => (n / 1000).toLocaleString('ru-RU', { maximumFractionDigits: 3 })
const parse = (s: string) =>
  /^[+-]?\d+([.,]\d{1,3})?$/.test(s) ? Math.round(Number(s.replace(',', '.')) * 1000) : NaN
const actions: Record<string, string> = {
  issue: 'Выдача',
  take: 'Приём',
  approval: 'Согласование',
  repeat: 'Повторное согласование',
  open626: 'Открытие 626',
  open628: 'Открытие 628',
  receive626: 'Приём 626',
  receive628: 'Приём 628',
}
function ChangeRates({
  rates,
  labels,
  close,
}: {
  rates: Data['rates']
  labels: Data['labels']
  close: () => void
}) {
  const { send } = useApp()
  const [version] = useState(rates.version)
  const fields = Object.keys(rates.data).filter((k) => k !== 'enabled') as RateKey[]
  const [values, set] = useState(() =>
    Object.fromEntries(fields.map((k) => [k, String(rates.data[k] / 1000).replace('.', ',')])),
  )
  const [enabled, enable] = useState(rates.data.enabled)
  const [error, setError] = useState('')
  const invalid = fields.some(
    (k) => !Number.isFinite(parse(values[k])) || parse(values[k]) < 0 || parse(values[k]) > 1000000,
  )
  return (
    <Modal title="Ставки начислений" close={close}>
      <form
        className="stack"
        onSubmit={async (e) => {
          e.preventDefault()
          if (invalid) return
          const data = { enabled, ...Object.fromEntries(fields.map((k) => [k, parse(values[k])])) }
          if (
            await send(
              '/reports/rates',
              { version, data },
              { method: 'PUT', message: 'Ставки обновлены', onError: (e) => setError(e.message) },
            )
          )
            close()
        }}
      >
        <Notice>Новые значения применяются только к будущим начислениям.</Notice>
        <div className="rp-grid">
          {fields.map((k) => (
            <label key={k} className="field">
              {labels[k]}
              <input
                inputMode="decimal"
                required
                value={values[k]}
                onChange={(e) => set({ ...values, [k]: e.target.value })}
              />
            </label>
          ))}
        </div>
        <Checkbox label="Начислять бонус администратора дня" value={enabled} change={enable} />
        {invalid && (
          <Notice tone="error">Укажи от 0 до 1 000 баллов. Допускается до трёх цифр после запятой.</Notice>
        )}
        {error && <Notice tone="error">{error}</Notice>}
        <Submit disabled={invalid}>Сохранить ставки</Submit>
      </form>
    </Modal>
  )
}
function Correction({ row, close }: { row: Score; close: () => void }) {
  const { send } = useApp()
  const [value, setValue] = useState('')
  const [reason, why] = useState('')
  const [error, fail] = useState('')
  const amount = parse(value)
  const valid = !!amount && Number.isFinite(amount) && Math.abs(amount) <= 1000000 && !!reason.trim()
  return (
    <Modal title="Корректировка начисления" close={close}>
      <form
        className="stack"
        onSubmit={async (e) => {
          e.preventDefault()
          if (!valid) return
          if (
            await send(
              '/reports/correction',
              { id: row.id, amount, reason },
              { message: 'Добавлена корректировка', onError: (e) => fail(e.message) },
            )
          )
            close()
        }}
      >
        <p>
          {row.label} · {row.title} · {money(row.amount)}
        </p>
        <small>
          Исходное начисление сохранится. Для уменьшения укажи изменение со знаком минус, например −0,025.
        </small>
        <label className="field">
          Изменение в баллах
          <input
            type="text"
            autoComplete="off"
            placeholder="-0,025"
            required
            value={value}
            onChange={(e) => setValue(e.target.value.replace('−', '-'))}
          />
        </label>
        <label className="field">
          Причина
          <textarea
            value={reason}
            onChange={(e) => why(e.target.value)}
            maxLength={500}
            required
            rows={3}
          />
        </label>
        {value && !amount && <Notice>Нужно ненулевое число с точностью до тысячных.</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
        <Submit disabled={!valid}>Добавить корректировку</Submit>
      </form>
    </Modal>
  )
}
const initial = { q: '', from: '', to: '', kind: '', state: '' }
function Journal({ data: x }: { data: Data }) {
  const { go } = useApp()
  const [filter, apply] = useSelection('journal', initial)
  const [rates, showRates] = useState(false)
  const [correction, correct] = useState<Score>()
  const [origin, selectOrigin] = useState<Score>()
  const [leaders, showLeaders] = useState<Data['daily'][number]>()
  const search = filter.q.trim().toLowerCase()
  const rows = x.rows.filter(
    (r) =>
      (!filter.state || r.state === filter.state) &&
      (!filter.kind || r.kind === filter.kind) &&
      (!filter.from || day(r.at) >= filter.from) &&
      (!filter.to || day(r.at) <= filter.to) &&
      (!search || [r.label, r.id, r.bookingLabel || ''].join(' ').toLowerCase().includes(search)),
  )
  const totals = new Map<number, { label: string; amount: number }>()
  for (const r of rows)
    totals.set(r.uid, { label: r.label, amount: r.amount + (totals.get(r.uid)?.amount || 0) })
  return (
    <>
      <section className="panel stack">
        <div className="row wrap">
          <h2>Журнал начислений</h2>
          <button className="textlink" type="button" onClick={() => showRates(true)}>
            <SlidersHorizontal size={17} /> Ставки
          </button>
        </div>
        <label className="field">
          Сотрудник, заявка или событие
          <input
            type="search"
            maxLength={100}
            value={filter.q}
            onChange={(e) => apply({ ...filter, q: e.target.value })}
          />
        </label>
        <div className="rp-grid">
          <label className="field">
            С даты
            <input
              type="date"
              value={filter.from}
              onChange={(e) => apply({ ...filter, from: e.target.value })}
            />
          </label>
          <label className="field">
            По дату
            <input
              type="date"
              value={filter.to}
              onChange={(e) => apply({ ...filter, to: e.target.value })}
            />
          </label>
          <Select
            label="Основание"
            options={{ '': 'Все', ...x.labels }}
            value={filter.kind}
            change={(kind) => apply({ ...filter, kind })}
          />
          <Select
            label="Отправка"
            options={{ '': 'Все', ...states }}
            value={filter.state}
            change={(state) => apply({ ...filter, state })}
          />
        </div>
        <div className="rp-actions">
          <Button kind="secondary" onClick={() => apply(initial)}>
            Сбросить
          </Button>
          <DownloadBook
            path={
              '/reports/scores/export/' +
              [
                hex(filter.q),
                filter.from || '-',
                filter.to || '-',
                filter.kind || '-',
                filter.state || '-',
              ].join('/')
            }
          />
        </div>
        <div className="rp-emphasis">
          <span>{rows.length} записей</span>
          <strong>{money(rows.reduce((n, r) => n + r.amount, 0))} балла</strong>
        </div>
        {!!rows.length && (
          <details>
            <summary>По сотрудникам</summary>
            {Array.from(totals.entries(), ([uid, t]) => (
              <div key={uid} className="rp-emphasis">
                <span>
                  {t.label} · ID {uid}
                </span>
                <strong>{money(t.amount)}</strong>
              </div>
            ))}
          </details>
        )}
      </section>
      <Restore name="journal">
        {rows.length ? (
          rows.map((r) => (
            <article key={r.id} className="panel stack tight">
              <div className="rp-emphasis">
                <h3>{r.label}</h3>
                <strong>
                  {r.amount > 0 ? '+' : ''}
                  {money(r.amount)}
                </strong>
              </div>
              <p>
                {r.title} · {date(r.at, true)}
              </p>
              <div className="row wrap">
                <Tag>{states[r.state as keyof typeof states]}</Tag>
                {r.booking && (
                  <button type="button" className="textlink" onClick={() => go('booking/' + r.booking)}>
                    {r.bookingLabel}
                  </button>
                )}
                {r.day && (
                  <button
                    className="textlink"
                    type="button"
                    onClick={() => showLeaders(x.daily.find((d) => d.day === r.day))}
                  >
                    Итоги {dayText(r.day)}
                  </button>
                )}
              </div>
              {r.error && <Notice tone="error">{r.error}</Notice>}
              {r.original && (
                <>
                  <p>
                    {r.reason} · {r.actor}
                  </p>
                  <button
                    className="textlink"
                    type="button"
                    onClick={() => selectOrigin(x.rows.find((v) => v.id === r.original))}
                  >
                    Исходное начисление
                  </button>
                </>
              )}
              <details>
                <summary>Подробнее</summary>
                <div className="stack tight">
                  <small>
                    {r.id} · ID сотрудника {r.uid} · ставка {money(r.rate)}
                  </small>
                  {r.sent && <p>Передано · {date(r.sent)}</p>}
                  <Button kind="secondary" onClick={() => correct(r)}>
                    <BadgePlus size={17} />
                    Корректировать
                  </Button>
                </div>
              </details>
            </article>
          ))
        ) : (
          <div className="panel">
            <p>Начислений по этим условиям пока нет.</p>
          </div>
        )}
      </Restore>
      <ExchangeStatus data={x.exchange} />
      {rates && <ChangeRates labels={x.labels} rates={x.rates} close={() => showRates(false)} />}
      {correction && <Correction row={correction} close={() => correct(undefined)} />}
      {origin && (
        <Modal title="Исходное начисление" close={() => selectOrigin(undefined)}>
          <div className="stack">
            <p>
              {origin.label} · {money(origin.amount)}
            </p>
            <p>
              {origin.reason} · {date(origin.at)}
            </p>
            <small>{origin.id}</small>
          </div>
        </Modal>
      )}
      {leaders && (
        <Modal title={'Итоги · ' + dayText(leaders.day)} close={() => showLeaders(undefined)}>
          <div className="stack">
            {leaders.winners.map((w) => (
              <div className="stack tight" key={w.uid}>
                <h3>
                  {w.name} · {w.count}
                </h3>
                {w.actions.map((a, i) => (
                  <button
                    type="button"
                    key={i}
                    className="textlink"
                    onClick={() => go('booking/' + a.booking)}
                  >
                    {actions[a.kind]} · {a.bookingLabel} ·{' '}
                    {a.at ? date(new Date(a.at * 1000).toISOString()) : 'время неизвестно'}
                  </button>
                ))}
              </div>
            ))}
          </div>
        </Modal>
      )}
    </>
  )
}
export default function Scores() {
  const { b, go } = useApp()
  const q = useLoad<Data>('/reports/scores', b.revision)
  return (
    <Screen
      title="Баллы"
      actions={
        <button type="button" className="textlink" onClick={() => go('reports')}>
          <Check size={17} />
          Статистика
        </button>
      }
    >
      {q.data ? <Journal data={q.data} /> : <Loading error={q.error} retry={q.retry} />}
    </Screen>
  )
}
