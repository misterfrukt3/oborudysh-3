import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import { AlertCircle, ArrowLeftRight, Check, ChevronDown } from 'lucide-react'
import { Button, Notice, Tag, date, useApp } from './ui'
import {
  Note,
  PieceImage,
  Surface,
  label,
  moment,
  serverTime,
  useDraft,
  type Props,
  type Piece,
} from './work-common'
import { Photos, usePictures } from './work-media'

const reasons: Record<string, string> = {
  damage: 'Механическое повреждение',
  fault: 'Неисправность',
  missing: 'Отсутствует',
  incomplete: 'Неполная комплектация',
  mismatch: 'Различие номеров',
  dirt: 'Загрязнение',
  other: 'Другое',
}
type Finding = { kind: string; description: string; location: string; number?: string; photo?: number }
type ReturnMap = Record<string, Finding | undefined>

export function Held({ piece: p, exchange }: { piece: Piece; exchange?: () => void }) {
  return (
    <article className="wk-line">
      <strong>{label(p)}</strong>
      <small>Выдано {date(p.issued)}</small>
      {p.contents && <p>{p.contents}</p>}
      {p.left && <p>Оставили в рубке · {p.left}</p>}
      {p.pinned && <Notice>{p.pinned}</Notice>}
      <Surface src={p.pinnedPhoto} />
      {p.condition && <p>{p.condition}</p>}
      {(p.guide || p.guideUrl.startsWith('https://')) && (
        <details className="wk-more">
          <summary>Как пользоваться</summary>
          {p.guide && <p>{p.guide}</p>}
          {p.guideUrl.startsWith('https://') && (
            <a target="_blank" rel="noopener noreferrer" href={p.guideUrl}>
              Открыть инструкцию
            </a>
          )}
        </details>
      )}
      {exchange && (
        <Button kind="secondary" onClick={exchange}>
          <ArrowLeftRight size={17} /> Заменить
        </Button>
      )}
    </article>
  )
}
export function Receive({ card, save }: Props) {
  const { busy } = useApp()
  const self = card.status === 'returned'
  const [results, set] = useDraft<ReturnMap>(card, 'check', {})
  const [expanded, setExpanded] = useState<Record<number, boolean>>({})
  const [note, setNote] = useDraft(card, 'receive-note', '')
  const mark = (uid: number, kind: string) =>
    set({ ...results, [uid]: kind ? { kind, description: '', location: '' } : undefined })
  const recovered = card.held.filter((p) => results[p.unit]?.kind === 'ok')
  const issues = card.held.filter((p) => results[p.unit] && results[p.unit]?.kind !== 'ok')
  const received = (p: Piece) =>
    !!results[p.unit] && !['missing', 'mismatch'].includes(results[p.unit]!.kind)
  const left = card.held.filter((p) => !received(p))
  const damage = issues.filter((p) => results[p.unit]?.kind === 'damage')
  const pics = usePictures(
    damage.length && !self ? { ...card, limit: Math.max(card.limit, 2) } : card,
    'receive',
  )
  const extra = new Set(damage.map((p) => results[p.unit]?.photo))
  const valid =
    issues.every((p) => {
      const v = results[p.unit]!
      return (
        !!v.description.trim() &&
        (!['damage', 'fault', 'incomplete'].includes(v.kind) || !!v.location.trim()) &&
        (v.kind !== 'mismatch' || (Number(v.number) > 0 && Number(v.number) !== p.number)) &&
        (v.kind !== 'damage' || pics.ids.includes(v.photo || 0))
      )
    }) &&
    extra.size === damage.length &&
    pics.ids.length >= damage.length + (self ? 0 : 1) &&
    !!(recovered.length + issues.length)
  return (
    <div className="panel stack wk-sheet wk-receive">
      <div className="stack compact">
        <small>
          №{card.displayNo} · {card.title}
        </small>
        <h2>Сдаёт {card.holder}</h2>
        <small>Срок возврата · {date(card.end)}</small>
      </div>
      <div className="stack compact">
        <div className="row wrap">
          <h3>Сверь номера</h3>
          <strong className="wk-total" aria-live="polite">
            К приёму {card.held.length - left.length} из {card.held.length}
          </strong>
        </div>
        <small>Отметь, что принесли. Нажми на название, чтобы сверить комплект или указать проблему.</small>
      </div>
      <div className="wk-pieces">
        {card.held.map((p) => {
          const v = results[p.unit]
          const problem = !!v && v.kind !== 'ok'
          const open = expanded[p.unit] ?? problem
          const match = card.models?.find((model) => model.id === p.model)
          const photo = match && modelPhoto(match)
          const patch = (edit: Partial<Finding>) => {
            if (v) set({ ...results, [p.unit]: { ...v, ...edit } })
          }
          return (
            <article key={p.unit} className={'wk-line ' + (v?.kind === 'ok' ? 'wk-checked' : '')}>
              <div className="wk-check-row">
                <button
                  type="button"
                  className="wk-check"
                  aria-label={label(p)}
                  aria-pressed={v?.kind === 'ok'}
                  onClick={() => mark(p.unit, v?.kind === 'ok' ? '' : 'ok')}
                >
                  <span>{v?.kind === 'ok' && <Check size={18} />}</span>
                </button>
                <button
                  type="button"
                  className="wk-inspect"
                  aria-label={label(p) + ' · Сверить комплект или указать проблему'}
                  aria-expanded={open}
                  aria-controls={'wk-inspect-' + p.unit}
                  onClick={() => setExpanded({ ...expanded, [p.unit]: !open })}
                >
                  <PieceImage src={photo} />
                  <span className="wk-inspect-item">
                    <strong>{p.name}</strong>
                    {p.number && <span className="wk-unit-tag">№{p.number}</span>}
                  </span>
                  <ChevronDown size={16} aria-hidden="true" />
                </button>
              </div>
              {(p.condition || p.pinned || p.pinnedPhoto || p.photos.length > 0) && (
                <div className="wk-prior">
                  <div className="stack compact">
                    <strong>Было при выдаче</strong>
                    {(p.condition || p.pinned) && (
                      <p>{[p.pinned, p.condition].filter(Boolean).join(' · ')}</p>
                    )}
                  </div>
                  {(p.pinnedPhoto || p.photos.length > 0) && (
                    <div className="wk-prior-photos">
                      <Surface src={p.pinnedPhoto} />
                      <Photos booking={card.number} ids={p.photos} />
                    </div>
                  )}
                </div>
              )}
              {p.left && <small>Не выдавали · {p.left}</small>}
              {problem && !open && <strong className="wk-problem-label">{reasons[v.kind]}</strong>}
              <div id={'wk-inspect-' + p.unit} className="stack tight" hidden={!open}>
                {p.contents && <small>Состав · {p.contents}</small>}
                <label className="field wk-compact">
                  Есть расхождение
                  <select
                    value={v?.kind === 'ok' ? '' : v?.kind || ''}
                    onChange={(e) => mark(p.unit, e.target.value)}
                  >
                    <option value="">Не отмечено</option>
                    {Object.entries(reasons)
                      .filter(([k]) => p.number || k !== 'mismatch')
                      .map(([key, title]) => (
                        <option key={key} value={key}>
                          {title}
                        </option>
                      ))}
                  </select>
                </label>
                {v && v.kind !== 'ok' && (
                  <>
                    {v.kind === 'mismatch' && (
                      <label className="field">
                        Ожидаем №{p.number}. Какой номер принесли?
                        <input
                          inputMode="numeric"
                          pattern="[0-9]+"
                          maxLength={6}
                          value={v.number || ''}
                          onChange={(e) => {
                            if (/^\d{0,6}$/.test(e.target.value)) patch({ number: e.target.value })
                          }}
                        />
                      </label>
                    )}
                    <Note
                      value={v.description}
                      onChange={(description) => patch({ description })}
                      label="Что случилось"
                      placeholder="Укажи детали для старшего"
                    />
                    {['damage', 'fault', 'incomplete'].includes(v.kind) && (
                      <label className="field">
                        Где оставили вещь
                        <input
                          maxLength={120}
                          value={v.location}
                          onChange={(e) => patch({ location: e.target.value })}
                        />
                      </label>
                    )}
                    {v.kind === 'damage' && (
                      <label className="field">
                        Крупный план повреждения
                        <select value={v.photo || ''} onChange={(e) => patch({ photo: +e.target.value })}>
                          <option value="">Загрузи снимок ниже</option>
                          {pics.ids.map((id, j) => (
                            <option key={id} value={id}>
                              Кадр {j + 1}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </>
                )}
              </div>
            </article>
          )
        })}
      </div>
      <Notice>
        {self
          ? 'Автор уже прислал общий снимок. Дополнительные материалы можно приложить ниже.'
          : 'Сделай общий снимок того, что принёс получатель.'}{' '}
        {damage.length > 0 && 'Добавь крупный план каждого повреждения и выбери его в строке вещи.'}
      </Notice>
      {pics.field}
      <Note
        label="Заметка о приёме"
        value={note}
        onChange={setNote}
        placeholder="Проблему отмечай в строке вещи"
      />
      <div className="subcard stack tight">
        <div className="row wrap">
          <h2>Проверка возврата</h2>
          <Tag>{self ? 'По фото автора' : 'Лично'}</Tag>
        </div>
        <strong>Принято · {card.held.length - left.length}</strong>
        <p>{card.held.filter(received).map(label).join(', ') || 'Пока ничего'}</p>
        {issues.length > 0 && (
          <>
            <strong>На проверку старшему</strong>
            <p>{issues.map((p) => label(p) + ' · ' + reasons[results[p.unit]!.kind]).join(', ')}</p>
          </>
        )}
        <strong>Останется у получателя · {left.length}</strong>
        <p>{card.holder}</p>
        <p>{left.map(label).join(', ') || 'Ничего не осталось'}</p>
      </div>
      <div className={recovered.length + issues.length ? 'wk-sticky' : 'wk-sticky wk-idle'}>
        <Tag>
          {recovered.length + issues.length} из {card.held.length}
        </Tag>
        <Button
          disabled={busy || !valid || pics.uploading}
          onClick={() =>
            void save(
              'receive',
              {
                units: recovered.map((p) => p.unit),
                issues: issues.map((p) => ({
                  ...results[p.unit],
                  unit: p.unit,
                  number: results[p.unit]?.number ? Number(results[p.unit]?.number) : undefined,
                })),
                photos: pics.ids,
                note,
              },
              'Результат сверки записан',
            )
          }
        >
          {issues.length ? 'Зафиксировать результат' : left.length ? 'Принять часть' : 'Принять комплект'}
        </Button>
      </div>
    </div>
  )
}

export function SubmitReturn({ card, save }: Props) {
  const { busy } = useApp()
  const studio = card.kind !== 'equipment'
  const pics = usePictures(card, 'submit')
  const [note, setNote] = useDraft(card, 'submit-note', '')
  return (
    <div className="panel stack">
      <h2>{studio ? 'Завершить съёмку' : 'Самостоятельная сдача'}</h2>
      {card.permit && (
        <div className="subcard">
          <strong>{card.permit.place}</strong>
          <p>До {date(card.permit.until)}</p>
          <p>{card.permit.instruction}</p>
        </div>
      )}
      <p>
        {studio
          ? 'Покажи состояние студии после съёмки. Сдачу подтвердит сотрудник.'
          : 'Приложи снимки оставленных вещей. Разрешение действует один раз.'}
      </p>
      {pics.field}
      <Note limit={400} value={note} onChange={setNote} />
      <Button
        disabled={busy || pics.uploading || !pics.ids.length}
        onClick={() =>
          void save('submit', { photos: pics.ids, note }, 'Материалы получены. Ожидается приём')
        }
      >
        Отправить на проверку
      </Button>
    </div>
  )
}

export function Permit({ card, save }: Props) {
  const { busy } = useApp()
  const templates = card.places || []
  const [place, setPlace] = useState(templates[0]?.place || '')
  const [instructions, setInstructions] = useState(templates[0]?.instruction || '')
  const [until, setUntil] = useState(
    moment(
      Date.parse(card.end) > Date.parse(card.now)
        ? card.end
        : new Date(Date.parse(card.now) + 3600000).toISOString(),
    ),
  )
  if (card.permit)
    return (
      <div className="panel stack tight">
        <h2>Разрешена самостоятельная сдача</h2>
        <strong>{card.permit.place}</strong>
        <p>До {date(card.permit.until)}</p>
        <p>{card.permit.instruction}</p>
        <Button
          kind="danger"
          disabled={busy}
          onClick={() => void save('revoke', {}, 'Разрешение отозвано')}
        >
          Отозвать разрешение
        </Button>
      </div>
    )
  return (
    <details className="panel wk-more">
      <summary>Разрешить самостоятельную сдачу</summary>
      <div className="stack">
        <div className="toolbar">
          {templates.map((t) => (
            <Button
              kind="secondary"
              key={t.place}
              onClick={() => {
                setPlace(t.place)
                setInstructions(t.instruction)
              }}
            >
              {t.place}
            </Button>
          ))}
        </div>
        <label className="field">
          Место
          <input maxLength={120} value={place} onChange={(e) => setPlace(e.target.value)} />
        </label>
        <label className="field">
          Действует до, мск
          <input type="datetime-local" value={until} onChange={(e) => setUntil(e.target.value)} />
        </label>
        <Note label="Инструкция" value={instructions} onChange={setInstructions} />
        <Button
          disabled={busy || !place.trim() || !until}
          onClick={() =>
            void save(
              'permit',
              { place, instruction: instructions, until: serverTime(until) },
              'Разрешение отправлено',
            )
          }
        >
          Разрешить одну сдачу
        </Button>
      </div>
    </details>
  )
}

export function ETA({ card, save }: Props) {
  const { busy } = useApp()
  const [value, setValue] = useState(moment(new Date(Date.parse(card.now) + 1800000).toISOString()))
  return (
    <details className="panel wk-more">
      <summary>Сообщить время прибытия</summary>
      <div className="stack">
        <label className="field">
          Буду на месте, мск
          <input type="datetime-local" value={value} onChange={(e) => setValue(e.target.value)} />
        </label>
        <p>Срок возврата не меняется.</p>
        <Button
          disabled={busy || !value}
          onClick={() => void save('eta', { eta: serverTime(value) }, 'Время передано куратору')}
        >
          Сообщить куратору
        </Button>
      </div>
    </details>
  )
}

export function Studio({ card, save }: Props) {
  const { busy } = useApp()
  const [opener, setOpener] = useState(card.opener || 0)
  const [outcome, setOutcome] = useState('')
  const [effect, setEffect] = useState('')
  const [feature, setFeature] = useState('')
  const [note, setNote] = useDraft(card, 'studio-note', '')
  const pics = usePictures(card, 'studio')
  const problem = outcome === 'problem'
  return (
    <div className="panel stack">
      <h2>Приём студии {card.kind}</h2>
      <label className="field">
        Кто открыл студию
        <select value={opener} onChange={(e) => setOpener(+e.target.value)}>
          <option value="">Выбери сотрудника</option>
          {card.opener && !card.team?.some((m) => m.id === card.opener) && (
            <option value={card.opener}>{card.openerName}</option>
          )}
          {card.team?.map((p) => (
            <option value={p.id} key={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <p>Приём запишем на тебя. Проверь помещение и снимки автора.</p>
      {['Принять студию', 'Принять с замечанием', 'Сообщить о проблеме'].map((title, i) => {
        const choice = ['accept', 'note', 'problem'][i]
        return (
          <Button
            key={title}
            aria-pressed={choice === outcome}
            kind={choice === outcome ? 'primary' : 'secondary'}
            onClick={() => setOutcome(choice)}
          >
            {title}
          </Button>
        )
      })}
      {problem && (
        <>
          <label className="field">
            Что будет доступно дальше
            <select value={effect} onChange={(e) => setEffect(e.target.value)}>
              <option value="">Выбери последствия</option>
              <option value="none">Не мешает работе</option>
              <option value="feature">Ограничить одну услугу</option>
              <option value="room">Временно закрыть помещение</option>
            </select>
          </label>
          {effect === 'feature' && (
            <label className="field">
              Какая услуга недоступна
              <select value={feature} onChange={(e) => setFeature(e.target.value)}>
                <option value="">Выбери услугу</option>
                {card.features?.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
          )}
          <Notice>Будущие брони сохранятся. Затронутые съёмки будут видны в карточке проблемы.</Notice>
          {pics.field}
        </>
      )}
      {outcome && outcome !== 'accept' && (
        <Note
          label={problem ? 'Описание проблемы' : 'Замечание'}
          placeholder="Укажи детали"
          value={note}
          onChange={setNote}
        />
      )}
      <Button
        disabled={
          busy ||
          !opener ||
          !outcome ||
          (outcome !== 'accept' && !note.trim()) ||
          (problem && (!effect || (effect === 'feature' && !feature) || pics.uploading))
        }
        onClick={() =>
          void save(
            'studio',
            {
              opener,
              outcome,
              note: outcome === 'accept' ? '' : note,
              ...(problem
                ? { effect, feature: effect === 'feature' ? feature : undefined, photos: pics.ids }
                : {}),
            },
            'Проверка записана',
          )
        }
      >
        {problem ? (
          <>
            <AlertCircle size={18} />
            Передать старшему
          </>
        ) : (
          'Подтвердить приём'
        )}
      </Button>
    </div>
  )
}

export function Accessory({ card, save, caseId }: { caseId: number } & Props) {
  const pics = usePictures(card, 'part')
  const { busy } = useApp()
  const [note, setNote] = useDraft(card, 'part-note', '')
  return (
    <details className="wk-more">
      <summary>Принять недостающую деталь</summary>
      <div className="stack tight">
        {pics.field}
        <Note value={note} onChange={setNote} />
        <Button
          disabled={busy || !pics.ids.length || pics.uploading}
          onClick={() =>
            void save(
              'part',
              { case: caseId, photos: pics.ids, note },
              'Деталь принята. Дождись проверки старшего',
            )
          }
        >
          Принять деталь
        </Button>
      </div>
    </details>
  )
}
