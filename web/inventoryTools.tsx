import { useState } from 'react'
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
    status: string
    error?: string
    diff?: Record<string, [unknown, unknown]>
  }[]
  absent: string[]
  token: string
}
const statuses: Record<string, string> = {
  new: 'Новый паспорт',
  newModel: 'Новая модель и паспорт',
  same: 'Совпадает',
  error: 'Проверь строку',
  change: 'Изменение',
}
export function Exchange({ close }: Close) {
  const { send } = useApp()
  const [source, setSource] = useState(''),
    [loading, setLoading] = useState(false),
    [plan, setPlan] = useState<SheetPlan>()
  const [rows, setRows] = useState<number[]>([])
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
    setRows([])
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
  const changes = plan?.rows.filter((x) => x.status !== 'same') || []
  const valid = changes.filter((x) => x.status !== 'error').map((x) => x.row)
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
          <>
            <h3>
              Совпали {plan.rows.length - changes.length} из {plan.rows.length} строк
            </h3>
            {!!plan.absent.length && (
              <details className="inv-fold">
                <summary>Без совпадения · {plan.absent.length}</summary>
                <p>Эти записи сохранятся в реестре.</p>
                <small>{plan.absent.join(' · ')}</small>
              </details>
            )}
            {!changes.length && <Notice tone="success">Изменений нет.</Notice>}
            {!!valid.length && (
              <Toggle
                label={'Выбрать все корректные строки · ' + valid.length}
                checked={valid.length === rows.length}
                onChange={(v) => setRows(v ? valid : [])}
              />
            )}
            <div className="inv-select">
              {changes.map((r) => (
                <article className="subcard" key={r.row}>
                  {r.error ? (
                    <Notice tone="error">
                      Строка {r.row}. {r.name} · {r.error}
                    </Notice>
                  ) : (
                    <>
                      <Toggle
                        label={'Строка ' + r.row + ' · ' + r.name + ' №' + r.number}
                        checked={rows.includes(r.row)}
                        onChange={() => setRows(toggle(rows, r.row))}
                      />
                      <b>{statuses[r.status]}</b>
                      <Delta diff={r.diff} />
                    </>
                  )}
                </article>
              ))}
            </div>
          </>
        )}
        {error && <Notice tone="error">{error}</Notice>}
        {plan && !!valid.length && (
          <Button
            disabled={busy || !rows.length}
            onClick={() =>
              void save(
                'import/apply',
                { file: source, selected: rows, token: plan.token },
                'Выбранные строки применены',
              )
            }
          >
            Применить выбранные · {rows.length}
          </Button>
        )}
      </div>
    </Modal>
  )
}
