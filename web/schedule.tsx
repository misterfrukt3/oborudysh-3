import { useRef, useState } from 'react'
import { Clock, ImagePlus, Plus, Trash2 } from 'lucide-react'
import { Button, Loading, Modal, Notice, PageTitle, useApp, useLoad } from './ui'
import { TextField } from './fields'
import {
  type Kind,
  type Room,
  type Schedule,
  type Policy,
  type RoomPolicy,
  day,
  kinds,
  local,
  period,
} from './bookingTypes'
import { Choices } from './forms'
import { When } from './planning'
import { StudioPhoto, photoPath, type PhotoInfo, type StudioPhotos } from './studioPhoto'
import { prepare } from './talk-photos'
const labels = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']

function Numeric({ value, change, title }: { value: number; change: (n: number) => void; title: string }) {
  return (
    <label className="field">
      {title}
      <input
        type="number"
        inputMode="numeric"
        min="0"
        value={value || value === 0 ? value : ''}
        onChange={(e) => change(e.target.valueAsNumber)}
      />
    </label>
  )
}
function LocalMode({ s, patch }: { s: Policy; patch: (p: Partial<Policy>) => void }) {
  return (
    <div className="subcard stack">
      <label className="field">
        Доступность
        <select value={s.mode} onChange={(e) => patch({ mode: e.target.value })}>
          <option value="open">Открыто</option>
          <option value="pause">Пауза новых заявок</option>
          <option value="admin">Только администрация</option>
        </select>
      </label>
      {s.mode !== 'open' && (
        <>
          <TextField
            label="Причина для участников"
            limit={500}
            rows={2}
            value={s.reason}
            onChange={(reason) => patch({ reason })}
          />
          {(['from', 'until'] as const).map((f) => (
            <label className="field" key={f}>
              {f === 'from' ? 'С какого времени' : 'Предполагаемое открытие'}
              <input
                type="datetime-local"
                value={local(s[f] || '')}
                onChange={(e) => patch({ [f]: e.target.value ? e.target.value + ':00+03:00' : null })}
              />
            </label>
          ))}
          <small>Пустые поля означают «сейчас» и «без срока». Время по Москве.</small>
        </>
      )}
    </div>
  )
}
function Lines({ value, set, title }: { value: string[]; set: (v: string[]) => void; title: string }) {
  const [text, change] = useState(value.join('\n'))
  return (
    <TextField
      label={title}
      value={text}
      limit={7260}
      rows={4}
      onChange={(v) => {
        change(v)
        set(
          v
            .split('\n')
            .map((s) => s.trim())
            .filter(Boolean),
        )
      }}
    />
  )
}
function RoomInfo({ s, patch }: { s: RoomPolicy; patch: (p: Partial<RoomPolicy>) => void }) {
  const { b } = useApp()
  return (
    <>
      <Numeric title="Минимум, мин" value={s.minimum} change={(minimum) => patch({ minimum })} />
      <Numeric title="Перерыв, мин" value={s.gap} change={(gap) => patch({ gap })} />
      <label className="field">
        Кто принимает решение
        <select
          value={s.approval}
          onChange={(e) => patch({ approval: e.target.value as RoomPolicy['approval'] })}
        >
          <option value="senior">Старший</option>
          <option value="admin">Любой администратор</option>
        </select>
      </label>
      <div className="field">
        <b>Разрешённые уровни</b>
        <Choices items={b.config.levels} value={s.levels} onChange={(levels) => patch({ levels })} />
      </div>
      <Lines
        value={s.needs}
        set={(needs) => patch({ needs })}
        title="Подготовка · по одному варианту в строке"
      />
      {(['location', 'equipment', 'instructions'] as const).map((field, i) => (
        <TextField
          key={field}
          label={['Как найти', 'Оснащение', 'Завершение съёмки'][i]}
          limit={1200}
          rows={3}
          value={s[field]}
          onChange={(v) => patch({ [field]: v })}
        />
      ))}
    </>
  )
}
function RoomPhotoEditor({ room, info, reload }: { room: Room; info: PhotoInfo; reload: () => void }) {
  const { send, busy } = useApp()
  const picker = useRef<HTMLInputElement>(null)
  const selectedAt = useRef<number | null>(null)
  const [reading, setReading] = useState(false)
  const [saved, record] = useState<PhotoInfo>()
  const [draft, stage] = useState<{ version: number; image: string | null }>()
  const [error, warn] = useState('')
  const current = saved && saved.version > info.version ? saved : info
  const stale = draft && draft.version !== current.version
  const choose = async (input: HTMLInputElement) => {
    const file = input.files?.[0]
    input.value = ''
    if (!file) return
    const version = selectedAt.current ?? current.version
    selectedAt.current = null
    setReading(true)
    warn('')
    try {
      stage({ version, image: await prepare(file) })
    } catch (e) {
      warn(e instanceof Error ? e.message : 'Не удалось прочитать фото.')
    } finally {
      setReading(false)
    }
  }
  const close = () => {
    if (busy) return
    stage(undefined)
    warn('')
  }
  const publish = async () => {
    if (!draft || stale || busy) return
    warn('')
    const result = await send(photoPath(room), draft, {
      method: 'PUT',
      message: draft.image ? 'Фото студии ' + room + ' опубликовано' : 'Фото студии ' + room + ' удалено',
      onError: (e) => {
        warn(e.message)
        if (e.status === 409) reload()
      },
    })
    if (result?.version) {
      record({ version: result.version, available: !!draft.image })
      stage(undefined)
      reload()
    }
  }
  return (
    <section className="panel stack">
      <h2>Фото студии {room}</h2>
      <StudioPhoto room={room} info={current} />
      <small>Фото в карточке студии меняется отдельно от графика. Выбери снимок до 32 МБ.</small>
      <input
        ref={picker}
        type="file"
        hidden
        aria-label={'Файл фотографии студии ' + room}
        accept="image/jpeg,image/png,image/webp,image/avif,image/heic,image/heif"
        onChange={(e) => void choose(e.currentTarget)}
      />
      {error && !draft && <Notice tone="error">{error}</Notice>}
      <Button
        kind="secondary"
        disabled={busy || reading}
        onClick={() => {
          selectedAt.current = current.version
          picker.current?.click()
        }}
      >
        <ImagePlus size={18} />
        {reading ? 'Готовим фото…' : current.available ? 'Заменить фото' : 'Добавить фото'}
      </Button>
      {current.available && (
        <Button
          kind="plain"
          disabled={busy || reading}
          onClick={() => {
            warn('')
            stage({ version: current.version, image: null })
          }}
        >
          <Trash2 size={17} />
          Удалить фото
        </Button>
      )}
      {draft && (
        <Modal
          title={draft.image ? 'Фото студии ' + room : 'Удалить фото студии ' + room + '?'}
          close={close}
        >
          {draft.image ? (
            <img className="studio-photo-full" src={draft.image} alt={'Новое фото студии ' + room} />
          ) : (
            <p>План студии останется в карточке. Снимки сдачи сохранятся.</p>
          )}
          {stale ? (
            <Notice tone="error">Коллега уже изменил фото. Закрой окно и проверь новый снимок.</Notice>
          ) : (
            error && <Notice tone="error">{error}</Notice>
          )}
          <Button disabled={busy || stale} onClick={() => void publish()}>
            {draft.image ? 'Опубликовать фото' : 'Удалить фото'}
          </Button>
          <Button kind="secondary" disabled={busy} onClick={close}>
            Отмена
          </Button>
        </Modal>
      )}
    </section>
  )
}
function Blocks({ room, s, reload }: { room: Room; s: Schedule; reload: () => void }) {
  const { send, busy } = useApp()
  const [a, start] = useState(''),
    [z, end] = useState(''),
    [reason, set] = useState('')
  const [err, warn] = useState('')
  const conflicts = s.active.filter(
    (x) => x.kind === room && Date.parse(a) < Date.parse(x.end) && Date.parse(x.start) < Date.parse(z),
  )
  const post = async (remove?: number) => {
    const r = await send('/rental/blocks', remove ? { remove } : { room, start: a, end: z, reason }, {
      onError: (e) => warn(Object.values(e.fields)[0] || e.message),
      message: remove ? 'Окно открыто' : 'Блокировка добавлена',
    })
    if (r) {
      warn('')
      set('')
      start('')
      end('')
      reload()
    }
  }
  return (
    <div className="panel stack">
      <h2>Служебное закрытие {room}</h2>
      {s.blocks
        .filter((x) => x.room === room)
        .map((x) => (
          <div key={x.id} className="subcard">
            <b>{period(x)}</b>
            <p>
              {x.reason} · {x.actor}
            </p>
            <Button disabled={busy} kind="plain" onClick={() => void post(x.id)}>
              Снять блокировку
            </Button>
          </div>
        ))}
      <When value={a} label="Начало" set={start} id="block-start" />
      <When value={z} label="Конец" set={end} id="block-end" />
      <TextField label="Причина" limit={400} rows={2} value={reason} onChange={set} />
      {!!conflicts.length && (
        <Notice>
          Потребуют решения{' '}
          {conflicts.map((x) => kinds[x.kind] + ' №' + x.displayNo + ' · ' + x.title).join(', ')}. Занятые
          брони сохранятся.
        </Notice>
      )}
      {err && <Notice tone="error">{err}</Notice>}
      <Button kind="secondary" disabled={busy || !a || !z || !reason.trim()} onClick={() => void post()}>
        <Clock size={17} />
        Закрыть интервал
      </Button>
    </div>
  )
}

function Edit({
  initial,
  s,
  reload,
}: {
  initial: Schedule
  s: Schedule & StudioPhotos
  reload: () => void
}) {
  const { send, busy, b, route } = useApp()
  const requested = route.split('/')[1]
  const [cfg, save] = useState(initial.data)
  const [version, setVersion] = useState(initial.version)
  const [k, select] = useState<Kind>(requested === '626' || requested === '628' ? requested : 'equipment')
  const [dirty, mark] = useState(false),
    [error, warn] = useState('')
  const [exception, setDay] = useState(day(b.now))
  const [confirm, show] = useState(false)
  const rule = cfg[k]
  const patch = (patch: object) => {
    save({ ...cfg, [k]: { ...rule, ...patch } })
    mark(true)
    warn('')
  }
  const ex = rule.exceptions[exception]
  const affected = s.active.filter((r) => JSON.stringify(cfg[r.kind]) !== JSON.stringify(s.data[r.kind]))
  const submit = async () => {
    const r = await send(
      '/rental/config',
      { version, data: cfg },
      {
        method: 'PUT',
        message: 'График сохранён',
        onError: (e) => warn(Object.values(e.fields)[0] || e.message),
      },
    )
    if (r) {
      mark(false)
      setVersion(r.version!)
      reload()
    }
    show(false)
  }
  return (
    <div data-unsaved={dirty || undefined} className="stack">
      <div className="tab-strip">
        {(['equipment', '626', '628'] as Kind[]).map((id) => (
          <button key={id} aria-pressed={id === k} onClick={() => select(id)}>
            {kinds[id]}
          </button>
        ))}
      </div>
      <div className="cols" key={k}>
        <div className="panel stack" inert={busy}>
          <h2>Условия · {kinds[k]}</h2>
          <LocalMode s={rule} patch={patch} />
          <Numeric
            title="Шаг быстрого выбора, мин"
            value={rule.quickStep}
            change={(quickStep) => patch({ quickStep })}
          />
          <small>От 1 до 1440 минут. Точное время всегда можно ввести вручную.</small>
          <Numeric title="Подача за сколько дней" value={rule.days} change={(days) => patch({ days })} />
          {k === 'equipment' ? (
            <>
              <Numeric
                title="Длительность, сутки"
                value={cfg.equipment.duration}
                change={(duration) => patch({ duration })}
              />
              <h3>Ожидание решения</h3>
              {(['waiting', 'late', 'soon'] as const).map((name, i) => (
                <Numeric
                  key={name}
                  title={
                    ['Отметить через, ч', 'В приоритет через, ч', 'Срочно, если до начала меньше, ч'][i]
                  }
                  value={cfg.priority[name]}
                  change={(v) => {
                    save({ ...cfg, priority: { ...cfg.priority, [name]: v } })
                    mark(true)
                  }}
                />
              ))}
              <Lines
                value={cfg.refusals}
                title="Причины отказа · по одной в строке"
                set={(refusals) => {
                  save({ ...cfg, refusals })
                  mark(true)
                }}
              />
            </>
          ) : (
            <RoomInfo s={cfg[k]} patch={patch} />
          )}
        </div>
        <div className="stack">
          {k !== 'equipment' && s.photos?.[k] && (
            <RoomPhotoEditor room={k} info={s.photos[k]} reload={reload} />
          )}
          <div className="panel stack" inert={busy}>
            <h2>Часы по Москве</h2>
            <p>
              Пустая строка означает выходной. Для отдельной даты можно задать несколько интервалов через
              запятую.
            </p>
            {rule.hours.map((value, i) => (
              <TextField
                key={i}
                label={labels[i]}
                value={value}
                onChange={(v) => patch({ hours: rule.hours.map((x, j) => (i === j ? v : x)) })}
                limit={11}
                placeholder="09:00–19:00"
              />
            ))}
            <h3>Исключения на дату</h3>
            <div className="chips">
              {Object.keys(rule.exceptions)
                .sort()
                .map((v) => (
                  <button key={v} onClick={() => setDay(v)} aria-pressed={exception === v}>
                    {v}
                  </button>
                ))}
            </div>
            <label className="field">
              Дата
              <input type="date" value={exception} onChange={(e) => setDay(e.target.value)} />
            </label>
            {ex ? (
              <>
                {(k === 'equipment' ? ['issue', 'receive'] : ['open']).map((field) => (
                  <TextField
                    key={field}
                    label={field === 'issue' ? 'Выдача' : field === 'receive' ? 'Приём' : 'Окна работы'}
                    value={ex[field] || ''}
                    onChange={(v) =>
                      patch({ exceptions: { ...rule.exceptions, [exception]: { ...ex, [field]: v } } })
                    }
                    placeholder="12:00–15:00, 17:00–19:00"
                    limit={160}
                  />
                ))}
                <Button
                  kind="danger"
                  onClick={() => {
                    const e = { ...rule.exceptions }
                    delete e[exception]
                    patch({ exceptions: e })
                  }}
                >
                  <Trash2 size={18} />
                  Убрать исключение
                </Button>
              </>
            ) : (
              <Button
                kind="secondary"
                disabled={!exception}
                onClick={() =>
                  patch({
                    exceptions: {
                      ...rule.exceptions,
                      [exception]: k === 'equipment' ? { issue: '', receive: '' } : { open: '' },
                    },
                  })
                }
              >
                <Plus />
                Добавить исключение
              </Button>
            )}
          </div>
          {k !== 'equipment' && <Blocks room={k} s={s} reload={reload} />}
        </div>
      </div>
      {s.version > version && (
        <Notice tone="error">График уже обновил коллега. Обнови страницу перед сохранением.</Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <div className="sticky-action">
        <Button
          disabled={!dirty || busy || version < s.version}
          onClick={() => (affected.length ? show(true) : void submit())}
        >
          Сохранить график
        </Button>
      </div>
      {confirm && (
        <Modal title="Проверить действующие брони" close={() => !busy && show(false)}>
          <p>Проверь заявки на изменяемые ресурсы. Сохранение расписания не отменит их.</p>
          {affected.map((r) => (
            <p key={r.number}>
              {kinds[r.kind]} №{r.displayNo} · {r.title} · {period(r)}
            </p>
          ))}
          <Button kind="secondary" disabled={busy} onClick={() => show(false)}>
            Вернуться
          </Button>
          <Button disabled={busy} onClick={() => void submit()}>
            Применить расписание
          </Button>
        </Modal>
      )}
    </div>
  )
}

export default function RentalSettings() {
  const { b, route } = useApp()
  const { data, error, retry } = useLoad<Schedule & StudioPhotos>('/rental/config', b.revision)
  return (
    <div className="wide stack">
      <PageTitle title="График и студии" back />
      {data ? (
        <Edit key={route} initial={data} s={data} reload={retry} />
      ) : (
        <Loading error={error} retry={retry} />
      )}
    </div>
  )
}
