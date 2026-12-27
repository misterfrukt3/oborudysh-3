import { useState, type ReactNode } from 'react'
import { Download, Upload, LockOpen } from 'lucide-react'
import { Modal, Notice, Button, useApp, date, Tag } from './ui'
import { read, asError } from './api'
import { TextField } from './fields'
import type { Close, ListData, Booking, Block } from './inventoryCommon'
import {
  Actions,
  Delta,
  at,
  Impact,
  Moscow,
  Toggle,
  fileData,
  Pick,
  useSave,
  matches,
} from './inventoryCommon'

type Plan = { models: { id: number; name: string }[]; bookings: Booking[]; token: string }
type BlockForm = {
  models: number[]
  categories: number[]
  starts: string | null
  until: string | null
  reason: string
  hidden: boolean
}
type Preview = Plan & { body: BlockForm }
const toggle = (array: number[], n: number) =>
  array.includes(n) ? array.filter((i) => i !== n) : [...array, n]

export function CloseModels({ data, modelId, close }: { data: ListData; modelId?: number } & Close) {
  const { send, busy } = useApp()
  const [categories, setCategories] = useState<number[]>([]),
    [models, setModels] = useState<number[]>(modelId ? [modelId] : [])
  const [search, setSearch] = useState(''),
    [reason, setReason] = useState(''),
    [start, setStart] = useState(''),
    [when, setWhen] = useState('')
  const [term, setTerm] = useState('none'),
    [hide, setHide] = useState(false),
    [preview, setPreview] = useState<Preview>()
  const { save, error, setError } = useSave(close)
  const choices = data.models.filter((m) => !m.archived && matches(m.search, search))
  const verify = async () => {
    setError('')
    if (!models.length && !categories.length) {
      setError('Выбери модель или категорию.')
      return
    }
    const starts = at(start)
    const until =
      term === 'when'
        ? at(when)
        : term === 'none'
          ? null
          : new Date((starts ? Date.parse(starts) : Date.now()) + Number(term) * 3600000).toISOString()
    const body = { models, categories, starts, until, reason, hidden: hide && !categories.length }
    const receipt = await send('/stock/blocks/preview', body, { onError: (e) => setError(e.message) })
    if (receipt) setPreview({ ...(receipt as unknown as Plan), body })
  }
  return (
    <Modal title={preview ? 'Проверь, кого затронет закрытие' : 'Приостановить выдачу'} close={close}>
      {preview ? (
        <div className="inv-stack">
          <p>
            {preview.body.starts ? date(preview.body.starts) : 'Сейчас'} — {date(preview.body.until)}
          </p>
          <strong>{preview.body.reason}</strong>
          {!!models.length && (
            <Notice>
              Отдельные модели открывает старший вручную. Дата окончания для них ориентировочная.
            </Notice>
          )}
          <details className="inv-fold" open>
            <summary>Модели · {preview.models.length}</summary>
            <p>{preview.models.map((m) => m.name).join(' · ')}</p>
          </details>
          <Impact rows={preview.bookings} />
          {preview.bookings.length > 0 && (
            <small>Оформленные брони сохранятся. Из карточки брони можно связаться с автором.</small>
          )}
          {error && <Notice tone="error">{error}</Notice>}
          <Button
            kind="secondary"
            disabled={busy}
            onClick={() => {
              setPreview(undefined)
              setError('')
            }}
          >
            Изменить выбор
          </Button>
          <Button
            disabled={busy}
            onClick={() =>
              void save('blocks', { ...preview.body, token: preview.token }, 'Закрытие сохранено')
            }
          >
            Подтвердить закрытие
          </Button>
        </div>
      ) : (
        <form
          className="inv-stack"
          onSubmit={(e) => {
            e.preventDefault()
            void verify()
          }}
        >
          <details className="inv-fold" open={!modelId}>
            <summary>Категории · {categories.length}</summary>
            {data.categories.map((g) => (
              <Toggle
                key={g.id}
                label={g.name}
                checked={categories.includes(g.id)}
                onChange={() => setCategories(toggle(categories, g.id))}
              />
            ))}
          </details>
          <details className="inv-fold" open={!!modelId}>
            <summary>Отдельные модели · {models.length}</summary>
            <TextField search label="Найти модель" value={search} onChange={setSearch} />
            <div className="inv-select">
              {choices.map((m) => (
                <Toggle
                  key={m.id}
                  label={m.name}
                  checked={models.includes(m.id)}
                  onChange={() => setModels(toggle(models, m.id))}
                />
              ))}
            </div>
          </details>
          {!categories.length && !!models.length && (
            <Toggle label="Полностью скрыть из каталога" checked={hide} onChange={setHide} />
          )}
          <TextField
            label="Причина для участников"
            required
            rows={2}
            limit={500}
            value={reason}
            onChange={setReason}
          />
          <Moscow label="Начало" value={start} onChange={setStart} />
          <small>Без даты закрытие начнётся сразу.</small>
          <Pick
            label="Срок"
            options={{
              none: 'Без срока',
              '1': '1 час',
              '6': '6 часов',
              '12': '12 часов',
              when: 'Указать окончание',
            }}
            value={term}
            onChange={setTerm}
          />
          {term === 'when' && <Moscow label="Окончание" required value={when} onChange={setWhen} />}
          <Actions label="Проверить брони" error={error} />
        </form>
      )}
    </Modal>
  )
}

export function Blocks({ items }: { items: Block[] }) {
  const { b } = useApp()
  const [selected, setSelected] = useState<Block>()
  const { save, error, busy, setError } = useSave(() => setSelected(undefined))
  return (
    <div className="inv-stack">
      {!items.length && (
        <div className="panel">
          <p>Действующих и запланированных закрытий нет.</p>
        </div>
      )}
      {items.map((item) => (
        <article key={item.id} className="panel inv-stack">
          <div className="inv-bar">
            <b>{item.name}</b>
            <Tag tone="attention">{item.model ? (item.hidden ? 'Скрыта' : 'Модель') : 'Категория'}</Tag>
          </div>
          <p>{item.reason}</p>
          <small>
            {date(item.starts, true)} — {date(item.until, true)}
          </small>
          {item.model ? (
            <small>Вернуть в рентал может только старший вручную.</small>
          ) : (
            item.until && <small>Откроется по сроку при отсутствии других запретов.</small>
          )}
          {b.rights.senior && (
            <Button
              kind="secondary"
              onClick={() => {
                setError('')
                setSelected(item)
              }}
            >
              <LockOpen size={17} /> Снять закрытие
            </Button>
          )}
        </article>
      ))}
      {selected && (
        <Modal title="Снять закрытие" close={() => setSelected(undefined)}>
          <div className="inv-stack">
            <h3>{selected.name}</h3>
            <Notice>
              Снимется только выбранное ограничение. Состояние экземпляров, выдачи и остальные запреты
              сохранятся.
            </Notice>
            {error && <Notice tone="error">{error}</Notice>}
            <Button
              disabled={busy}
              onClick={() => void save('blocks/' + selected.id, { confirmed: true }, 'Закрытие снято')}
            >
              Подтвердить открытие
            </Button>
          </div>
        </Modal>
      )}
    </div>
  )
}

type SheetPlan = {
  rows: {
    row: number
    name: string
    number?: number
    brand?: string
    categoryId?: number
    status: string
    error?: string
    diff?: Record<string, [unknown, unknown]>
  }[]
  absent: string[]
  token: string
}
type SheetRow = SheetPlan['rows'][number]
const writes = [
  {
    status: 'newModel',
    title: 'Новые модели',
    note: 'Для выбранных номеров создадим паспорта. Модель останется черновиком до публикации.',
  },
  {
    status: 'new',
    title: 'Новые экземпляры',
    note: 'Эти паспорта относятся к моделям, которые уже есть в реестре.',
  },
  {
    status: 'change',
    title: 'Изменения характеристик',
    note: 'Слева указаны текущие значения, справа — значения из файла.',
  },
]
const applicable = (r: SheetRow) => !r.error && writes.some((g) => g.status === r.status)
const rowLabel = (r: SheetRow) =>
  'Строка ' + r.row + (r.name ? ' · ' + r.name : '') + (r.number ? ' №' + r.number : '')

function SheetCheck({
  label,
  count,
  total,
  onChange,
}: {
  label: string
  count: number
  total: number
  onChange: (on: boolean) => void
}) {
  return (
    <label className="inv-toggle">
      <input
        type="checkbox"
        checked={count === total}
        ref={(node) => {
          if (node) node.indeterminate = count > 0 && count < total
        }}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span>{label}</span>
    </label>
  )
}

// A workbook may contain 2,000 rows. Render only open groups, in small batches.
// Selection lives outside the groups and survives closing or expanding them.
function SheetGroup<T>({
  title,
  items,
  count = items.length,
  note,
  progress,
  control,
  children,
}: {
  title: string
  items: T[]
  count?: number
  note: string
  progress?: string
  control?: ReactNode
  children: (item: T) => ReactNode
}) {
  const [open, expand] = useState(false)
  const [limit, show] = useState(30)
  if (!items.length) return null
  return (
    <details className="inv-fold inv-sheet-group" onToggle={(e) => expand(e.currentTarget.open)}>
      <summary>
        <span>
          {title} · {count}
        </span>
        {progress && <small>{progress}</small>}
      </summary>
      {open && (
        <div className="inv-stack">
          <small>{note}</small>
          {control}
          <div className="inv-select" role="region" aria-label={title} tabIndex={0}>
            {items.slice(0, limit).map((item, i) => (
              <article className="subcard stack tight" key={i}>
                {children(item)}
              </article>
            ))}
            {limit < items.length && (
              <Button kind="secondary" onClick={() => show((n) => n + 30)}>
                Показать ещё · {items.length - limit}
              </Button>
            )}
          </div>
        </div>
      )}
    </details>
  )
}

export function Exchange({ close }: Close) {
  const { send } = useApp()
  const [source, setSource] = useState(''),
    [loading, setLoading] = useState(false),
    [plan, setPlan] = useState<SheetPlan>()
  const [rows, setRows] = useState<Set<number>>(() => new Set())
  const { save, busy, error, setError } = useSave(close)
  const download = async () => {
    setLoading(true)
    setError('')
    try {
      const r = await read<{ file: string }>('/stock/export')
      const a = document.createElement('a')
      a.href = 'data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,' + r.file
      a.download = 'Реестр Оборудыша.xlsx'
      document.body.appendChild(a)
      a.click()
      a.remove()
    } catch (e) {
      setError(asError(e).message)
    } finally {
      setLoading(false)
    }
  }
  const choose = async (f?: File) => {
    if (!f) return
    setPlan(undefined)
    setSource('')
    setRows(new Set())
    setError('')
    if (!f.name.toLowerCase().endsWith('.xlsx') || f.size > 88 * 1024) {
      setError('Нужна таблица XLSX до 88 КБ.')
      return
    }
    setLoading(true)
    try {
      const file = (await fileData(f)).split(',')[1]
      const result = await send('/stock/import/preview', { file }, { onError: (e) => setError(e.message) })
      if (result) {
        setPlan(result as unknown as SheetPlan)
        setSource(file)
      }
    } catch {
      setError('Не удалось прочитать файл.')
    } finally {
      setLoading(false)
    }
  }
  const all = plan?.rows || []
  const same = all.filter((r) => r.status === 'same' && !r.error)
  const valid = all.filter(applicable)
  const issues = all.filter((r) => !applicable(r) && (r.status !== 'same' || !!r.error))
  const selected = valid.filter((r) => rows.has(r.row)).map((r) => r.row)
  const mark = (group: SheetRow[], on: boolean) =>
    setRows((current) => {
      const next = new Set(current)
      for (const r of group) {
        if (on) next.add(r.row)
        else next.delete(r.row)
      }
      return next
    })
  return (
    <Modal title="Сверка с Excel" close={close}>
      <div className="inv-stack">
        <p>
          Скачай образец с текущими паспортами. У новых экземпляров оставь ID пустым. Даты записывай текстом
          в формате ГГГГ-ММ-ДД.
        </p>
        <Button disabled={loading || busy} kind="secondary" onClick={() => void download()}>
          <Download size={18} />
          Скачать реестр
        </Button>
        <label className="inv-file">
          <Upload size={18} />
          {loading ? 'Читаем файл…' : 'Выбрать файл XLSX'}
          <input
            type="file"
            accept=".xlsx"
            disabled={loading || busy}
            onChange={(e) => {
              void choose(e.target.files?.[0])
              e.target.value = ''
            }}
          />
        </label>
        <small>
          Первый лист · до 2000 строк · 88 КБ. Новые модели остаются черновиками. Состояние меняется в
          паспорте.
        </small>
        {plan && (
          <div className="inv-stack" inert={busy || loading}>
            <h3>
              Совпали {same.length} из {all.length} строк
            </h3>
            {issues.length > 0 && (
              <Notice tone="error">
                Строки с ошибками не будут применены. Причины указаны в группе «Ошибки и возможные дубли».
              </Notice>
            )}
            {!valid.length && (
              <Notice tone={issues.length ? 'info' : 'success'}>
                {issues.length
                  ? 'Нет корректных изменений. Исправь файл и выбери его снова.'
                  : 'Изменений нет.'}
              </Notice>
            )}
            {!!valid.length && (
              <>
                <SheetCheck
                  label={'Выбрать все корректные строки · ' + valid.length}
                  total={valid.length}
                  count={selected.length}
                  onChange={(on) => mark(valid, on)}
                />
                <small role="status">
                  К применению выбрано {selected.length} из {valid.length} строк.
                </small>
              </>
            )}
            {writes.map(({ status, title, note }) => {
              const items = valid.filter((r) => r.status === status)
              if (!items.length) return null
              const count = items.filter((r) => rows.has(r.row)).length
              // Mirror the server's model identity: different numbers on one
              // new model create separate passports, not separate models.
              const models =
                status === 'newModel'
                  ? new Set(items.map((r) => JSON.stringify([r.name, r.categoryId, r.brand]))).size
                  : undefined
              return (
                <SheetGroup
                  key={status}
                  title={title}
                  count={models}
                  items={items}
                  note={note}
                  progress={'Выбрано строк · ' + count + ' из ' + items.length}
                  control={
                    <SheetCheck
                      label={'Выбрать группу «' + title + '»'}
                      total={items.length}
                      count={count}
                      onChange={(on) => mark(items, on)}
                    />
                  }
                >
                  {(r) => (
                    <>
                      <Toggle
                        label={rowLabel(r)}
                        checked={rows.has(r.row)}
                        onChange={(on) => mark([r], on)}
                      />
                      {status === 'newModel' && r.brand && <small>Производитель · {r.brand}</small>}
                      <Delta diff={r.diff} />
                    </>
                  )}
                </SheetGroup>
              )
            })}
            <SheetGroup
              title="Ошибки и возможные дубли"
              items={issues}
              note="Исправь эти строки в Excel и выбери файл снова. Пока можно применить другие корректные изменения."
            >
              {(r) => (
                <>
                  <b>{rowLabel(r)}</b>
                  <small className="error">{r.error || 'Проверь данные строки.'}</small>
                </>
              )}
            </SheetGroup>
            <SheetGroup
              title="Без совпадения в файле"
              items={plan.absent}
              note="Эти паспорта сохранятся в реестре. Здесь могут быть и позиции, которые не удалось распознать из-за ошибок."
            >
              {(label) => <span>{label}</span>}
            </SheetGroup>
            <SheetGroup title="Без изменений" items={same} note="Эти строки уже совпадают с реестром.">
              {(r) => <span>{rowLabel(r)}</span>}
            </SheetGroup>
          </div>
        )}
        {error && <Notice tone="error">{error}</Notice>}
        {plan && !!valid.length && (
          <Button
            disabled={busy || loading || !selected.length}
            onClick={() =>
              void save(
                'import/apply',
                { file: source, selected, token: plan.token },
                'Выбранные строки применены',
              )
            }
          >
            Применить выбранные · {selected.length}
          </Button>
        )}
      </div>
    </Modal>
  )
}
