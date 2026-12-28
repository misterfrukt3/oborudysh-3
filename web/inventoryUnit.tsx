import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import {
  MapPin,
  NotebookPen,
  ShieldAlert,
  Pencil,
  Wrench,
  CheckCircle,
  Archive,
  Trash2,
} from 'lucide-react'
import { Button, date, Loading, Modal, Notice, PageTitle, Tag, useApp, useLoad } from './ui'
import { TextField } from './fields'
import type { Booking, Close, EventItem, Model, Unit } from './inventoryCommon'
import {
  Actions,
  at,
  History,
  Impact,
  Moscow,
  Num,
  Pick,
  Picture,
  states,
  Toggle,
  useSave,
} from './inventoryCommon'

type Repair = {
  destination: string
  person: string
  sent: string
  fault: string
  discovered: string
  note: string
  result: string
  cost: number | null
  finished: string | null
  photo: string
  expected: string | null
  booking_id: number | null
  displayNo: number | null
}
type Passport = Unit & {
  model_id: number
  version: number
  contents: string
  pinned: string
  pinnedPhoto: string
  photo: string
  warranty: string
  purchased: string
  cost: number | null
  holder: string | null
  issues: number
  days: number
  lastService: string | null
  events: EventItem[]
  repairs: Repair[]
}
type Data = { unit: Passport; team: { id: number; name: string }[]; bookings: Booking[]; token: string }
const labels = {
  note: 'Добавить заметку',
  move: 'Переместить',
  problem: 'Сообщить о неисправности',
  edit: 'Изменить паспорт',
  unpin: 'Открепить заметку',
  ready: 'Подтвердить исправность',
  repair: 'Отправить в ремонт',
  fault: 'Отметить отсутствие',
  retired: 'Списать экземпляр',
  remove: 'Удалить ошибочную запись',
}
type Action = keyof typeof labels

function EditUnit({ record, mode, close }: { record: Data; mode: Action } & Close) {
  const { go, b } = useApp()
  const [data] = useState(record)
  const u = data.unit
  const [reason, setReason] = useState(''),
    [picture, setPicture] = useState(mode === 'edit' ? u.photo : ''),
    [pin, setPin] = useState(false)
  const [number, setNumber] = useState(String(u.number)),
    [serial, setSerial] = useState(u.serial),
    [inv, setInv] = useState(u.inventory)
  const [place, setPlace] = useState(mode === 'ready' && u.state === 'repair' ? '' : u.place)
  const [contents, setContents] = useState(u.contents),
    [purchase, setPurchase] = useState(u.purchased),
    [warranty, setWarranty] = useState(u.warranty)
  const [cost, setCost] = useState(
    String((mode === 'edit' ? u.cost : mode === 'ready' ? u.repairs[0]?.cost : null) ?? ''),
  )
  const [resp, setResp] = useState(String(b.me.id)),
    [dest, setDest] = useState(''),
    [expected, setExpected] = useState(''),
    [detected, setDetected] = useState(''),
    [note, setNote] = useState('')
  const [checked, setChecked] = useState(false),
    [confirmed, setConfirmed] = useState(false)
  const { save, error } = useSave(close)
  const transition = Object.hasOwn(states, mode)
  const confirm = transition || mode === 'remove'
  const amount = cost ? Number(cost) : null
  return (
    <Modal title={labels[mode]} close={close}>
      <form
        className="inv-stack"
        onSubmit={async (e) => {
          e.preventDefault()
          let body: object = { action: mode, version: u.version }
          if (mode === 'edit')
            body = {
              ...body,
              data: {
                number: Number(number),
                serial,
                inventory: inv,
                contents,
                purchased: purchase,
                warranty,
                cost: amount,
                photo: picture,
              },
            }
          if (mode === 'move') body = { ...body, place }
          if (mode === 'note') body = { ...body, note: reason, pin, photo: picture }
          if (mode === 'problem') body = { ...body, reason, photo: picture }
          if (mode === 'remove') body = { ...body, reason, confirmed }
          if (transition)
            body = {
              ...body,
              action: 'state',
              state: mode,
              reason,
              checked,
              confirmed,
              token: data.token,
              ...(mode === 'fault' ? { missing: true } : {}),
              ...(mode === 'ready' && u.state === 'repair' ? { place, cost: amount } : {}),
              ...(mode === 'repair'
                ? {
                    repair: {
                      responsible: Number(resp),
                      destination: dest,
                      expected: at(expected),
                      discovered: at(detected),
                      cost: amount,
                      note,
                      photo: picture,
                    },
                  }
                : {}),
            }
          const r = await save(
            'units/' + u.id,
            body,
            mode === 'remove' ? 'Запись удалена' : 'Паспорт обновлён',
          )
          if (r && mode === 'remove') go('inventory/' + u.model_id, true)
        }}
      >
        {mode === 'edit' && (
          <>
            <Num label="Номер наклейки" value={number} onChange={setNumber} required />
            <TextField label="Серийный номер" value={serial} onChange={setSerial} />
            <TextField label="Инвентарный номер" value={inv} onChange={setInv} />
            <TextField
              label="Фактическая комплектация"
              value={contents}
              onChange={setContents}
              rows={2}
              limit={500}
            />
            <label className="field">
              Дата приобретения
              <input type="date" value={purchase} onChange={(e) => setPurchase(e.target.value)} />
            </label>
            <label className="field">
              Гарантия до
              <input type="date" value={warranty} onChange={(e) => setWarranty(e.target.value)} />
            </label>
          </>
        )}
        {mode === 'unpin' && (
          <Notice>Запись останется в истории. Уже оформленные выдачи не изменятся.</Notice>
        )}
        {mode === 'problem' && (
          <Notice>
            Экземпляр станет недоступен для новых выдач. Для потёртости, не мешающей работе, достаточно
            заметки.
          </Notice>
        )}
        {mode === 'remove' && <Notice>Удалить можно только ошибочную запись без истории.</Notice>}
        {mode === 'fault' && <Notice>Вещь не найдена при сверке. До проверки её нельзя выдать.</Notice>}
        {mode === 'retired' && (
          <Notice>Экземпляр попадёт в архив. Остальные вещи модели останутся в рентале.</Notice>
        )}
        {!['move', 'edit', 'unpin'].includes(mode) && (
          <TextField
            label={
              mode === 'note'
                ? 'Заметка'
                : mode === 'repair' || mode === 'problem'
                  ? 'Неисправность'
                  : mode === 'ready'
                    ? 'Результат проверки'
                    : 'Причина'
            }
            value={reason}
            onChange={setReason}
            required={mode !== 'note'}
            rows={3}
            limit={500}
          />
        )}
        {mode === 'note' && (
          <Toggle label="Показывать заметку при выдаче и приёме" checked={pin} onChange={setPin} />
        )}
        {mode === 'repair' && (
          <>
            <Pick
              label="Ответственный"
              value={resp}
              onChange={setResp}
              options={Object.fromEntries(data.team.map((p) => [p.id, p.name]))}
            />
            <TextField label="Куда передали" required value={dest} onChange={setDest} limit={120} />
            <Moscow label="Обнаружено" value={detected} onChange={setDetected} />
            <Moscow label="Ожидаемый возврат" value={expected} onChange={setExpected} />
            <TextField label="Комментарий" value={note} onChange={setNote} rows={2} limit={500} />
          </>
        )}
        {(mode === 'edit' || mode === 'repair' || (mode === 'ready' && u.state === 'repair')) && (
          <Num
            label={mode === 'edit' ? 'Стоимость покупки, ₽' : 'Стоимость ремонта, ₽'}
            value={cost}
            onChange={setCost}
            max={9}
          />
        )}
        {(mode === 'move' || (mode === 'ready' && u.state === 'repair')) && (
          <TextField label="Место хранения" required value={place} onChange={setPlace} limit={120} />
        )}
        {['edit', 'note', 'problem', 'repair'].includes(mode) && (
          <Picture value={picture} onChange={setPicture} label="Фото экземпляра" />
        )}
        {mode === 'ready' && (
          <Toggle label="Работоспособность проверена" checked={checked} onChange={setChecked} />
        )}
        {confirm && (
          <>
            {mode !== 'ready' && <Impact rows={data.bookings} />}
            <Toggle
              label={'Подтверждаю действие с экземпляром №' + u.number}
              checked={confirmed}
              onChange={setConfirmed}
            />
          </>
        )}
        <Actions
          label={labels[mode]}
          error={error}
          disabled={(confirm && !confirmed) || (mode === 'ready' && !checked)}
        />
      </form>
    </Modal>
  )
}

export default function UnitPage({ model, uid }: { model: Model; uid: number }) {
  const { b, go } = useApp()
  const { data, error, retry } = useLoad<Data>('/stock/units/' + uid, b.revision)
  const [mode, setMode] = useState<Action>()
  if (!data) return <Loading error={error} retry={retry} />
  const u = data.unit
  if (u.model_id !== model.id)
    return <Notice tone="error">Указанный паспорт не относится к этой модели.</Notice>
  const senior = b.rights.senior
  const retired = u.state === 'retired'
  const ready = u.state === 'ready' && !u.missing
  const status = u.missing ? 'Не найден' : states[u.state]
  const photo = u.photo || modelPhoto(model)
  const label = model.numbered ? '№' + u.number : 'Единица ' + u.number
  return (
    <div className="wide stack inv">
      <PageTitle title={model.name + ' · ' + label} back>
        <Tag tone={ready ? 'good' : 'attention'}>{status}</Tag>
      </PageTitle>
      <div className="inv-split">
        <div className="inv-stack">
          <section className="panel inv-stack">
            <div className="inv-lead">
              <img alt={model.name} src={photo} />
              <div>
                <small>Паспорт экземпляра</small>
                <h2>{u.inventory || 'Без инвентарного номера'}</h2>
                <p>{u.serial || 'Серийный номер не записан'}</p>
              </div>
            </div>
            <b className="inv-location">
              <MapPin size={17} />
              {u.place}
            </b>
            {u.booking && (
              <Button kind="secondary" onClick={() => go('booking/' + u.booking)}>
                Техника №{u.displayNo} · {u.holder} до {date(u.due)}
              </Button>
            )}
            <div className="inv-stats">
              <span>
                <strong>{u.issues}</strong>Выдач
              </span>
              <span>
                <strong>{u.days}</strong>Дней работы
              </span>
              <span>
                <strong>{u.repairs.length}</strong>Ремонтов
              </span>
            </div>
            <p>{u.contents || model.contents}</p>
            {u.lastService && <small>Обслуживание · {date(u.lastService, true)}</small>}
            {u.purchased && <small>Покупка · {u.purchased}</small>}
            {u.warranty && <small>Гарантия до {u.warranty}</small>}
            {u.cost !== null && <small>Стоимость · {u.cost.toLocaleString('ru-RU')} ₽</small>}
            {(u.pinned || u.pinnedPhoto) && (
              <div className="subcard inv-stack">
                <b>При выдаче и приёме</b>
                <p>{u.pinned}</p>
                {u.pinnedPhoto && <img className="inv-shot" alt="Закреплённое фото" src={u.pinnedPhoto} />}
                {senior && !retired && (
                  <Button kind="plain" onClick={() => setMode('unpin')}>
                    Открепить
                  </Button>
                )}
              </div>
            )}
          </section>
          {!retired && (
            <section className="panel inv-stack">
              <h2>Действия</h2>
              <div className="inv-actions">
                <Button onClick={() => setMode('note')}>
                  <NotebookPen size={18} />
                  Заметка или фото
                </Button>
                <Button kind="secondary" onClick={() => setMode('move')}>
                  <MapPin size={18} />
                  Переместить
                </Button>
                {senior && (
                  <Button kind="secondary" onClick={() => setMode('edit')}>
                    <Pencil size={18} />
                    Изменить паспорт
                  </Button>
                )}
                <Button kind="danger" onClick={() => setMode('problem')}>
                  <ShieldAlert size={18} />
                  Неисправность
                </Button>
              </div>
              {senior && !u.booking && (
                <div className="inv-actions">
                  {u.state !== 'repair' && (
                    <Button kind="secondary" onClick={() => setMode('repair')}>
                      <Wrench size={17} />В ремонт
                    </Button>
                  )}
                  {!ready && (
                    <Button kind="primary" onClick={() => setMode('ready')}>
                      <CheckCircle size={17} />
                      Проверить и вернуть
                    </Button>
                  )}
                  {ready && (
                    <Button kind="secondary" onClick={() => setMode('fault')}>
                      Не найден при сверке
                    </Button>
                  )}
                  <Button kind="danger" onClick={() => setMode('retired')}>
                    <Archive size={16} />
                    Списать
                  </Button>
                  {u.events.length === 1 && (
                    <Button kind="plain" onClick={() => setMode('remove')}>
                      <Trash2 size={16} />
                      Удалить ошибочную запись
                    </Button>
                  )}
                </div>
              )}
            </section>
          )}
        </div>
        <div className="inv-stack">
          {!!u.repairs.length && (
            <section className="panel inv-stack">
              <h2>Ремонт</h2>
              {u.repairs.map((r, i) => (
                <div className="subcard inv-stack" key={i}>
                  <strong>{r.fault}</strong>
                  <small>Обнаружено · {date(r.discovered, true)}</small>
                  <p>
                    {r.destination} · {r.person}
                  </p>
                  <small>Передано · {date(r.sent, true)}</small>
                  {r.finished ? (
                    <p>
                      {r.result} · {date(r.finished, true)}
                    </p>
                  ) : (
                    <small>Ожидаем · {date(r.expected, true)}</small>
                  )}
                  {r.cost !== null && <small>{r.cost} ₽</small>}
                  {r.note && <p>{r.note}</p>}
                  {r.photo && <img className="inv-shot" src={r.photo} alt="Фото неисправности" />}
                  {r.booking_id && (
                    <Button kind="plain" onClick={() => go('booking/' + r.booking_id)}>
                      Техника №{r.displayNo}
                    </Button>
                  )}
                </div>
              ))}
            </section>
          )}
          <section className="panel inv-stack">
            <h2>История экземпляра</h2>
            <History events={u.events.slice(0, 5)} />
            {u.events.length > 5 && (
              <details className="inv-fold">
                <summary>Раньше · {u.events.length - 5}</summary>
                <History events={u.events.slice(5)} />
              </details>
            )}
          </section>
        </div>
      </div>
      {mode && <EditUnit mode={mode} record={data} close={() => setMode(undefined)} />}
    </div>
  )
}
