import { modelPhoto } from './modelPhoto'
import { accessoryReview } from './own'
import { useEffect, useState } from 'react'
import { Check, ChevronRight, MapPin, MoreHorizontal, Pencil, Plus, Trash2 } from 'lucide-react'
import { Button, Notice, Tag, date, useApp } from './ui'
import {
  Compatibility,
  Note,
  PieceImage,
  Surface,
  type Unit,
  label,
  useDraft,
  type Props,
  type Model,
  type Card,
  type Blocker,
} from './work-common'
import { PictureChoice, usePictures } from './work-media'

type Line = { model: number; unit?: number; left?: string; condition?: string; pic?: number }
function opening(items: Card['items']) {
  return Object.entries(items || {}).flatMap(([model, qty]) =>
    Array.from({ length: qty }, (): Line => ({ model: +model })),
  )
}
function counts(lines: Line[]) {
  const totals: Record<string, number> = {}
  for (const line of lines) totals[line.model] = (totals[line.model] || 0) + 1
  return totals
}
function lineDiff(models: Model[], before: Card['items'], after: Record<string, number>) {
  return Array.from(new Set([...Object.keys(before || {}), ...Object.keys(after)]))
    .filter((id) => before?.[id] !== after[id])
    .map(
      (id) =>
        (models.find((m) => m.id === +id)?.name || 'Модель ' + id) +
        ' · ' +
        (before?.[id] || 0) +
        ' → ' +
        (after[id] || 0),
    )
}
function Delayed({ blockers }: { blockers: Blocker[] }) {
  const { go } = useApp()
  return blockers.length ? (
    <details className="wk-more">
      <summary>
        Занятые номера и подготовка <ChevronRight size={17} />
      </summary>
      <div className="stack tight">
        {blockers.map((x) => (
          <div className="subcard" key={x.booking + '-' + x.number}>
            <strong>
              №{x.number} · {x.owner}
            </strong>
            {x.estimated ? (
              <>
                <p>Срок возврата · {date(x.end)}</p>
                {x.submitted ? (
                  <p>Сдача заявлена · {date(x.submitted)}. Нужна проверка сотрудника.</p>
                ) : x.eta ? (
                  <p>Планирует приехать · {date(x.eta)}</p>
                ) : (
                  <p>Сдача пока не подтверждена</p>
                )}
                <p>Прогноз готовности · {date(x.ready)}</p>
              </>
            ) : (
              <p>Подготовка до {date(x.ready)}</p>
            )}
            <Button kind="plain" onClick={() => go('booking/' + x.booking)}>
              Открыть · Техника №{x.displayNo}
            </Button>
            <Button kind="plain" onClick={() => go('chat/' + x.booking)}>
              Связаться
            </Button>
          </div>
        ))}
      </div>
    </details>
  ) : null
}

// These marks belong only to this staff member's local preparation list. Issuing
// still requires a separate scan of the actual numbers and the server's checks.
export function Assembly({ card }: { card: Card }) {
  const [collected, setCollected] = useDraft<string[]>(card, 'assembly', [])
  if (!card.assembly?.length) return null
  const shelves = card.assembly.map((group) => {
    const pieces = group.lines.flatMap((line) => {
      const model = card.models?.find((m) => m.id === line.model)
      const candidates = model?.units.filter(
        (u) => (u.place?.trim() || 'Место не указано') === (group.place || 'Место не указано'),
      )
      return Array.from({ length: line.quantity }, (_, i) => {
        const missing = i >= line.quantity - line.missing
        const candidate = missing ? undefined : candidates?.[i]
        return {
          key: JSON.stringify([group.place, line.model, i, candidate?.id, missing]),
          name: line.name,
          photo: model && modelPhoto(model),
          hint: missing
            ? 'Нужно подобрать замену'
            : candidate && model?.numbered
              ? 'Предложен №' + candidate.number
              : model?.numbered === false
                ? 'Без номера'
                : 'Сверь при выдаче',
        }
      })
    })
    return { place: group.place, pieces }
  })
  const pieces = shelves.flatMap((s) => s.pieces)
  const checked = new Set(collected)
  const count = pieces.filter((p) => checked.has(p.key)).length
  return (
    <details className="panel wk-more wk-assembly">
      <summary>
        Собрать комплект <MapPin size={17} />
      </summary>
      <div className="stack tight">
        <small>Отметь, что уже нашлось. Номера нужно будет сверить при выдаче.</small>
        <div className="wk-shelves">
          {shelves.map(({ place, pieces }, idx) => (
            <section className="subcard" key={idx}>
              <div className="row wrap">
                <strong>{place || 'Место не указано'}</strong>
                <small>{pieces.length} шт.</small>
              </div>
              {pieces.map((p) => (
                <button
                  key={p.key}
                  className="wk-pack"
                  type="button"
                  aria-pressed={checked.has(p.key)}
                  onClick={() =>
                    setCollected((old) =>
                      old.includes(p.key) ? old.filter((k) => k !== p.key) : [...old, p.key],
                    )
                  }
                >
                  <span className="wk-box" aria-hidden="true">
                    {checked.has(p.key) && <Check size={17} />}
                  </span>
                  <PieceImage src={p.photo} />
                  <span>
                    <b>{p.name}</b>
                    <small>{p.hint}</small>
                  </span>
                </button>
              ))}
            </section>
          ))}
        </div>
        <div className="wk-tally" role="status">
          Собрано{' '}
          <span key={count} className="wk-digit">
            {count}
          </span>{' '}
          из {pieces.length}
        </div>
      </div>
    </details>
  )
}
function UnitNumbers({
  free,
  chosen,
  model,
  compact,
  choose,
}: {
  free: Unit[]
  chosen?: Unit
  model?: Model
  compact: boolean
  choose: (unit?: number) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const fold = compact && free.length > 4
  const visible = fold ? free.filter((n, i) => i < 3 || (!expanded && n === chosen)) : free
  const renderNumber = (n: Unit) => (
    <button
      type="button"
      key={n.id}
      aria-pressed={chosen === n}
      onClick={() => choose(chosen === n ? undefined : n.id)}
    >
      {model?.numbered ? '№' + n.number : 'Сверить'}
      {chosen === n && (
        <span className="wk-choice-mark" aria-hidden="true">
          <Check size={11} strokeWidth={3} />
        </span>
      )}
    </button>
  )
  return (
    <div className="wk-numbers">
      {visible.map(renderNumber)}
      {fold && (
        <button
          type="button"
          className="wk-expand"
          aria-label={expanded ? 'Свернуть номера' : 'Все номера'}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? 'Свернуть' : <MoreHorizontal size={17} />}
        </button>
      )}
      {fold && expanded && <div className="wk-revealed">{free.slice(3).map(renderNumber)}</div>}
      {!free.length && <small>{model?.reason || 'Свободных номеров нет. Проверь замену.'}</small>}
    </div>
  )
}

export function Issue({
  card,
  save,
  mode,
  old,
  close,
}: Props & { mode: 'issue' | 'extra' | 'exchange'; old?: number; close: (refresh?: boolean) => void }) {
  const { busy } = useApp()
  const original = card.held.find((p) => p.unit === old)
  const exchange = mode === 'exchange',
    first = mode === 'issue'
  const before = first ? card.items : original ? { [original.model]: 1 } : {}
  const models = card.models || []
  const slot = mode + '-' + (exchange ? old : 0)
  const [lines, setLines, discardLines] = useDraft<Line[]>(card, slot, opening(before))
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState(!first)
  const [warning, setWarn] = useState('')
  const [note, setNote, discardNote] = useDraft(card, slot + '-note', '')
  const [damage, setDamage] = useDraft(card, slot + '-damage', '')
  const [where, setWhere] = useDraft(card, slot + '-where', '')
  const [damaged, setDamaged] = useDraft(card, slot + '-damaged', !!damage)
  const conditions = lines.filter((l) => l.condition?.trim())
  const assigned = new Set(conditions.flatMap((l) => (l.pic ? [l.pic] : [])))
  const pictures = usePictures(card, mode, {
    old,
    minimum: conditions.length + (exchange ? (damaged ? 2 : 1) : 0),
    conditionUnits: conditions.flatMap((l) => (l.unit ? [l.unit] : [])),
  })
  const cancelIssue = async () => {
    // Явная отмена относится к этой сверке. При обычном выходе черновик остаётся.
    if (!(await pictures.discard())) return
    discardLines()
    discardNote()
    close(!!(pictures.ids.length || card.staged.issue?.length))
  }
  const selected = new Set(lines.map((l) => l.unit).filter(Boolean))
  const changed = lineDiff(models, before, counts(lines))
  const modelFor = (l: Line) => models.find((m) => m.id === l.model)
  const ready = lines.every(
    (l) =>
      l.unit &&
      modelFor(l)?.units.some((u) => u.id === l.unit) &&
      (!l.condition?.trim() || pictures.ids.includes(l.pic || 0)),
  )
  const valid =
    lines.length > 0 &&
    ready &&
    selected.size === lines.length &&
    assigned.size === conditions.length &&
    pictures.ready &&
    !(exchange && damaged && (!damage.trim() || !where.trim()))
  const alter = (index: number, patch: Partial<Line>) =>
    setLines((list) => list.map((x, i) => (i === index ? { ...x, ...patch } : x)))
  const replace = (index: number, mid: number) =>
    setLines((list) => list.map((x, i) => (i === index ? { model: mid } : x)))
  useEffect(() => {
    const gone = lines.filter(
      (l) => l.unit && !models.find((m) => m.id === l.model)?.units.some((u) => u.id === l.unit),
    )
    if (gone.length) {
      setWarn('Выбранный номер уже недоступен. Остальные отметки сохранены. Выбери другой номер.')
      setLines(lines.map((l) => (gone.includes(l) ? { model: l.model } : l)))
    }
  }, [card])
  const options = models.filter((m) => m.allowed && m.units.length > 0 && m.available > 0)
  const submit = async () => {
    if (!valid) return
    const units = lines.map((l) => {
      const u = modelFor(l)!.units.find((x) => x.id === l.unit)!
      return {
        id: u.id,
        number: u.number,
        model: l.model,
        left: l.left || '',
        condition: l.condition || '',
        photo: l.condition?.trim() ? l.pic : undefined,
      }
    })
    const done = await save(
      mode,
      {
        units,
        photos: pictures.ids,
        note,
        ...(exchange ? { old, damage: damaged ? damage : '', location: damaged ? where : '' } : {}),
      },
      exchange ? 'Обмен записан' : first ? 'Комплект выдан' : 'Довыдача записана. Нужно согласование',
    )
    if (done) close()
  }
  return (
    <div className={first ? 'panel stack wk-sheet wk-issue' : 'panel stack'}>
      <div>
        <div className="row wrap">
          <h2>{first ? 'Что выдаёшь' : exchange ? 'Заменить вещь' : 'Выдать ещё'}</h2>
          {first ? (
            <Button
              kind="plain"
              className="wk-edit"
              aria-expanded={editing}
              onClick={() => setEditing(!editing)}
            >
              {editing ? (
                <>
                  Готово <Check size={15} />
                </>
              ) : (
                <>
                  Изменить <Pencil size={15} />
                </>
              )}
            </Button>
          ) : (
            <Button kind="plain" disabled={pictures.disabled} onClick={() => close(true)}>
              Отмена
            </Button>
          )}
        </div>
        {first && (
          <small className="wk-help">
            {editing
              ? 'Замени модель или убери вещь из списка.'
              : 'Нажми на номер с наклейки на каждой вещи.'}
          </small>
        )}
      </div>
      {exchange && original && (
        <div className="subcard stack tight">
          <strong>Принимаем · {label(original)}</strong>
          <div className="wk-choices" data-motion-track="">
            {['Исправна', 'Повреждена'].map((s, i) => (
              <Button
                key={s}
                kind={damaged === !!i ? 'primary' : 'secondary'}
                aria-pressed={damaged === !!i}
                onClick={() => setDamaged(!!i)}
              >
                {s}
              </Button>
            ))}
          </div>
          {damaged && (
            <>
              <Note
                label="Что повреждено"
                placeholder="Опиши повреждение"
                value={damage}
                onChange={setDamage}
              />
              <label className="field">
                Где оставили вещь
                <input maxLength={120} value={where} onChange={(e) => setWhere(e.target.value)} />
              </label>
            </>
          )}
          <p>
            {damaged ? 'Нужны общий кадр и крупный план повреждения.' : 'Приложи снимок возвращаемой вещи.'}
          </p>
        </div>
      )}
      {warning && <Notice tone="error">{warning}</Notice>}
      {first && !!card.ownReview?.length && (
        <Notice>{accessoryReview(card.ownReview, card.own)} Уточни это перед выдачей.</Notice>
      )}
      <div className={first ? 'wk-pieces' : 'stack'}>
        {lines.map((l, i) => {
          const m = modelFor(l),
            u = m?.units.find((p) => p.id === l.unit)
          const free = m?.units.filter((n) => !selected.has(n.id) || n.id === l.unit) || []
          const grouped = m && !m.numbered && !exchange
          if (grouped && lines.findIndex((x) => x.model === l.model) !== i) return null
          const peers = lines.filter((x) => x.model === l.model)
          const place = u?.place || (free.every((n) => n.place === free[0]?.place) && free[0]?.place)
          const inline = first && !grouped && !editing && free.length > 0 && free.length <= 2
          const replaceGroup = (qty: number, checked: boolean) => {
            if (!m) return
            const group = Array.from({ length: qty }, (_, j) => ({
              model: m.id,
              unit: checked ? m.units[j]?.id : undefined,
            }))
            setLines([...lines.filter((x) => x.model !== m.id), ...group])
          }
          return (
            <article className={'wk-line ' + (u ? 'wk-checked' : '')} key={i + '-' + l.model}>
              <div className={inline ? 'wk-unit-row wk-inline' : 'wk-unit-row'}>
                <div className="wk-head">
                  {first ? (
                    <PieceImage src={m && modelPhoto(m)} />
                  ) : (
                    <div className="wk-counter">{u ? <Check size={18} /> : i + 1}</div>
                  )}
                  <div>
                    <strong>
                      {m?.name || 'Позиция ' + l.model}
                      {grouped
                        ? ' × ' + peers.length
                        : first && peers.length > 1
                          ? ' · ' + (peers.indexOf(l) + 1) + ' из ' + peers.length
                          : ''}
                    </strong>
                    {first && free.length > 0 && (
                      <small>
                        {place || (grouped ? 'Сверь количество' : u ? 'Номер выбран' : 'Выбери номер')}
                      </small>
                    )}
                  </div>
                  {!exchange && editing && (
                    <button
                      type="button"
                      className="round"
                      aria-label={'Убрать ' + (m?.name || 'позицию')}
                      onClick={() =>
                        grouped ? replaceGroup(0, false) : setLines(lines.filter((_, idx) => idx !== i))
                      }
                    >
                      <Trash2 size={18} />
                    </button>
                  )}
                </div>
                {grouped ? (
                  <>
                    <div className="toolbar">
                      <Button
                        kind="secondary"
                        disabled={peers.length <= 1}
                        onClick={() => replaceGroup(peers.length - 1, false)}
                      >
                        −
                      </Button>
                      <strong>{peers.length} шт.</strong>
                      <Button
                        kind="secondary"
                        disabled={peers.length >= Math.min(m.units.length, m.available)}
                        onClick={() => replaceGroup(peers.length + 1, false)}
                      >
                        +
                      </Button>
                      <Button
                        kind={u ? 'primary' : 'secondary'}
                        disabled={peers.length > m.units.length}
                        aria-pressed={!!u}
                        onClick={() => replaceGroup(peers.length, !u)}
                      >
                        {u ? 'Сверено' : 'Сверить количество'}
                      </Button>
                    </div>
                  </>
                ) : (
                  <UnitNumbers
                    free={free}
                    chosen={u}
                    model={m}
                    compact={first}
                    choose={(unit) => alter(i, { unit, condition: '', left: '', pic: undefined })}
                  />
                )}
              </div>
              {u && (
                <div className="wk-record stack compact" key={u.id}>
                  {!first && (
                    <small>
                      <MapPin size={15} /> {u.place}
                    </small>
                  )}
                  {u.contents && <p>{u.contents}</p>}
                  {u.pinned && <Notice>{u.pinned}</Notice>}
                  <Surface src={u.pinnedPhoto} />
                  <details className="wk-more">
                    <summary>
                      Комплектность и состояние <ChevronRight size={16} />
                    </summary>
                    {(grouped ? peers : [l]).map((line, position) => {
                      const index = grouped ? lines.indexOf(line) : i
                      return (
                        <div className="stack tight" key={line.unit}>
                          {grouped && peers.length > 1 && (
                            <strong>
                              Вещь {position + 1} из {peers.length}
                            </strong>
                          )}
                          <Note
                            label="Что оставили в рубке"
                            value={line.left || ''}
                            onChange={(left) => alter(index, { left })}
                          />
                          <Note
                            label="Новое замечание о состоянии"
                            value={line.condition || ''}
                            onChange={(condition) =>
                              alter(index, { condition, pic: condition.trim() ? line.pic : undefined })
                            }
                            placeholder="При изменении приложи снимок ниже"
                          />
                          {line.condition?.trim() && (
                            <PictureChoice
                              label="Снимок этой вещи"
                              value={line.pic}
                              ids={pictures.ids}
                              assigned={assigned}
                              choose={(pic) => alter(index, { pic })}
                            />
                          )}
                        </div>
                      )
                    })}
                  </details>
                </div>
              )}
              <Delayed blockers={card.blockers?.filter((x) => x.model === l.model) || []} />
              {!grouped && editing && (
                <label className="field wk-compact">
                  Заменить модель
                  <select
                    aria-label={'Заменить модель ' + (i + 1)}
                    value={l.model}
                    onChange={(e) => {
                      if (+e.target.value !== l.model) replace(i, +e.target.value)
                    }}
                  >
                    <option value={l.model}>{m?.name || 'Позиция ' + l.model}</option>
                    {options
                      .filter((x) => x.id !== l.model)
                      .map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.name}
                        </option>
                      ))}
                  </select>
                </label>
              )}
            </article>
          )
        })}
      </div>
      {!exchange && (
        <details className="wk-more wk-add" open={!first || undefined}>
          <summary>
            <Plus size={18} /> Добавить вещь
          </summary>
          <div className="stack tight">
            <input
              type="search"
              aria-label="Поиск техники"
              maxLength={100}
              placeholder="Название или категория"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <div className="wk-picker">
              {options
                .filter((m) => (m.name + ' ' + m.category).toLowerCase().includes(query.toLowerCase()))
                .map((m) => {
                  const left =
                    Math.min(m.available, m.units.length) - lines.filter((x) => x.model === m.id).length
                  return (
                    <button
                      type="button"
                      key={m.id}
                      disabled={left <= 0}
                      onClick={() => setLines((x) => [...x, { model: m.id }])}
                    >
                      <img alt="" src={modelPhoto(m)} />
                      <span>
                        {m.name}
                        <small>Можно добавить · {Math.max(left, 0)}</small>
                      </span>
                      <Plus size={19} />
                    </button>
                  )
                })}
            </div>
          </div>
        </details>
      )}
      {conditions.length > 0 && (
        <Notice>
          {exchange
            ? 'Отдельно сфотографируй новую вещь. Выбери её кадр в разделе «Комплектность и состояние».'
            : 'Сфотографируй каждую вещь с замечанием. В разделе «Комплектность и состояние» выбери для каждой свой кадр.'}
        </Notice>
      )}
      {(exchange || pictures.ids.length > 0 || pictures.uploading || conditions.length > 0) &&
        pictures.field}
      {changed.length > 0 && (
        <div className="subcard stack compact">
          <strong>Изменения</strong>
          {changed.map((line, i) => (
            <p key={i}>{line}</p>
          ))}
          {first && (
            <Compatibility
              own={card.own}
              models={models.filter((m) => lines.some((l) => l.model === m.id))}
            />
          )}
          {!first && <small>После передачи потребуется согласование.</small>}
          {first &&
            card.actions.includes('offer') &&
            Object.keys(before || {}).some((k) => (before?.[k] || 0) > (counts(lines)[k] || 0)) &&
            lines.some((l) => (counts(lines)[l.model] || 0) > (before?.[l.model] || 0)) && (
              <Button
                kind="secondary"
                disabled={busy}
                onClick={() => void save('offer', { items: counts(lines) }, 'Предложение отправлено')}
              >
                Предложить замену получателю
              </Button>
            )}
        </div>
      )}
      {first ? (
        <details className="wk-more wk-note" open={editing || !!note || undefined}>
          <summary>
            Комментарий к выдаче <Plus size={18} />
          </summary>
          <Note label="Заметка о выдаче" value={note} onChange={setNote} />
        </details>
      ) : (
        <Note label="Заметка о выдаче" value={note} onChange={setNote} />
      )}
      {first && (
        <Button kind="plain" disabled={pictures.disabled} onClick={() => void cancelIssue()}>
          Отмена
        </Button>
      )}
      <div className="wk-sticky">
        {first ? (
          <div className="wk-progress">
            <small aria-live="polite">
              Выбрано{' '}
              <span key={selected.size} className="wk-digit">
                {selected.size}
              </span>{' '}
              из {lines.length}
            </small>
            <progress aria-label="Выбрано вещей" value={selected.size} max={Math.max(lines.length, 1)} />
          </div>
        ) : (
          <Tag>
            {selected.size} из {lines.length}
          </Tag>
        )}
        <Button disabled={!valid || busy} onClick={() => void submit()}>
          {first
            ? changed.length
              ? 'Изменить состав и выдать'
              : 'Выдать'
            : exchange
              ? 'Подтвердить обмен'
              : 'Выдать ещё'}
        </Button>
      </div>
    </div>
  )
}
