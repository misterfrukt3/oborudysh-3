import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import { Eye, Search, Plus } from 'lucide-react'
import { Button, Modal, Notice, Tag, useApp } from './ui'
import { TextField } from './fields'
import type { Category, Model, Close, ModelData } from './inventoryCommon'
import {
  Actions,
  art,
  icons,
  Impact,
  levels,
  list,
  matches,
  Num,
  Pick,
  Picture,
  Toggle,
  useSave,
} from './inventoryCommon'

export function AddEquipment({ models, next, close }: { models: Model[]; next: () => void } & Close) {
  const { go } = useApp()
  const [query, setQuery] = useState('')
  const choices = models.filter((m) => !m.archived && matches(m.search, query))
  return (
    <Modal title="Добавить оборудование" close={close}>
      <div className="inv-stack">
        <p>Проверь, есть ли модель в реестре. Экземпляры добавляются в её карточке.</p>
        <TextField
          search
          label="Поиск модели"
          value={query}
          onChange={setQuery}
          placeholder="Название или производитель"
        />
        <div className="inv-select">
          {choices.map((m) => (
            <button
              type="button"
              className="inv-link"
              key={m.id}
              onClick={() => {
                close()
                go('inventory/' + m.id)
              }}
            >
              <span>
                {m.name}
                <small>
                  {m.category} · {m.accounted} шт.
                </small>
              </span>
              <Search size={16} />
            </button>
          ))}
          {!choices.length && <p>Такой модели в реестре нет.</p>}
        </div>
        <Button onClick={next}>
          <Plus />
          Новая модель
        </Button>
      </div>
    </Modal>
  )
}

// A saved name may contain a comma, e.g. «Разъём 3,5 мм». Stored values
// are single lines, so such a list can be edited without escaping the comma.
function useInventoryList(initial: string[] = [], title: string, max: number, rows: number) {
  const [lines, setLines] = useState(initial.some((item) => item.includes(',')))
  const [raw, setRaw] = useState(() => initial.join(lines ? '\n' : ', '))
  const values = lines
    ? raw
        .split(/\r?\n/)
        .map((v) => v.trim())
        .filter(Boolean)
    : list(raw)
  const limit = max * 120 + (max - 1) * (lines ? 1 : 2)
  const error =
    values.length > max
      ? 'Допустимо до ' + max + ' значений.'
      : values.some((v) => v.length > 120)
        ? 'Каждое значение должно быть не длиннее 120 символов.'
        : ''
  const input = (
    <>
      <TextField
        label={title + (lines ? ' по одному в строке' : ' через запятую')}
        value={raw}
        onChange={setRaw}
        limit={limit}
        rows={rows}
        error={error}
      />
      {lines && raw.includes(',') ? (
        <small>Запятые входят в текст. Каждое новое значение начинай с новой строки.</small>
      ) : (
        <Toggle
          label="Вводить по строкам, сохраняя запятые"
          checked={lines}
          onChange={(checked) => {
            setRaw(values.join(checked ? '\n' : ', '))
            setLines(checked)
          }}
        />
      )}
    </>
  )
  return { values, input, error }
}

export function CategoryForm({ value, close }: { value?: Category } & Close) {
  const [original] = useState(value)
  const [name, setName] = useState(value?.name || ''),
    [position, setPosition] = useState(String(value?.position ?? 10)),
    [visible, setVisible] = useState(value?.visible ?? true),
    [level, setLevel] = useState(value?.level || 'СО/ССФ'),
    [icon, setIcon] = useState(value?.icon || 'other')
  const fields = useInventoryList(original?.fields, 'Названия характеристик', 20, 3)
  const { save, error } = useSave(close)
  return (
    <Modal title={value ? 'Изменить категорию' : 'Новая категория'} close={close}>
      <form
        className="inv-stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (fields.error) return
          void save(
            original ? 'categories/' + original.id : 'categories',
            {
              version: original?.version,
              data: { name, position: Number(position), level, visible, icon, fields: fields.values },
            },
            'Категория сохранена',
            original ? 'PUT' : 'POST',
          )
        }}
      >
        <TextField label="Название" value={name} onChange={setName} limit={80} required />
        <div className="inv-pair">
          <Pick label="Значок" options={icons} value={icon} onChange={setIcon} />
          <Num label="Порядок" value={position} onChange={setPosition} required />
        </div>
        <Pick label="Минимальный доступ" value={level} onChange={setLevel} options={levels} />
        {fields.input}
        <Toggle label="Показывать категорию в каталоге" checked={visible} onChange={setVisible} />
        <Actions label="Сохранить категорию" error={error} disabled={!!fields.error} />
      </form>
    </Modal>
  )
}

export function EditModel({
  categories,
  initial,
  copy = false,
  close,
}: { categories: Category[]; initial?: Model; copy?: boolean } & Close) {
  const { go } = useApp()
  const [m] = useState(initial)
  const edit = !!m && !copy
  const [category, setCategory] = useState(m?.categoryId || categories[0].id)
  const cat = categories.find((c) => c.id === category) || categories[0]
  const [name, setName] = useState(copy ? '' : m?.name || ''),
    [full, setFull] = useState(m?.full || ''),
    [brand, setBrand] = useState(m?.brand || '')
  const [level, setLevel] = useState(m?.level || 'СО/ССФ'),
    [kind, setKind] = useState(m?.kind || 'other')
  const [desc, setDesc] = useState(m?.description || ''),
    [contents, setContents] = useState(m?.contents || ''),
    [limit, setLimit] = useState(String(m?.limit || 1))
  const tags = useInventoryList(m?.tags, 'Поисковые теги', 60, 2)
  const [numbered, setNumbered] = useState(m?.numbered ?? true),
    [published, setPublished] = useState(edit && !!m?.published)
  const [picture, setPicture] = useState(m?.photo || ''),
    [guide, setGuide] = useState(m?.guide || ''),
    [link, setLink] = useState(m?.guideUrl || '')
  const [mount, setMount] = useState(m?.mount || ''),
    [battery, setBattery] = useState(m?.battery || ''),
    [lens, setLens] = useState(m?.lensIncluded ?? false),
    [included, setIncluded] = useState(m?.batteryIncluded ?? false)
  const [specs, setSpecs] = useState(m?.specs || {}),
    [preview, setPreview] = useState(false)
  const { save, error } = useSave(close)
  const specifications = [...new Set([...cat.fields, ...Object.keys(specs)])]
  const photo = picture || art(cat.icon)
  return (
    <Modal title={edit ? 'Изменить модель' : copy ? 'Копия модели' : 'Новая модель'} close={close}>
      <form
        className="inv-stack"
        onSubmit={async (e) => {
          e.preventDefault()
          if (tags.error) return
          const data = {
            categoryId: category,
            name,
            full,
            brand,
            level,
            kind,
            numbered,
            description: desc,
            contents,
            photo,
            tags: tags.values,
            specs,
            mount: ['camera', 'lens'].includes(kind) ? mount : '',
            battery: ['camera', 'battery'].includes(kind) ? battery : '',
            lensIncluded: kind === 'camera' && lens,
            batteryIncluded: kind === 'camera' && included,
            guide,
            guideUrl: link,
            limit: Number(limit),
            published,
          }
          const r = await save(
            edit ? 'models/' + m.id : 'models',
            { version: edit ? m.version : undefined, data },
            published ? 'Модель сохранена' : 'Черновик сохранён',
            edit ? 'PUT' : 'POST',
          )
          if (r && !edit) go('inventory/' + r.number)
        }}
      >
        <TextField label="Короткое название" required value={name} onChange={setName} />
        <TextField label="Полное название" required value={full} limit={180} onChange={setFull} />
        <TextField label="Производитель" required value={brand} limit={80} onChange={setBrand} />
        <div className="inv-pair">
          <Pick
            label="Категория"
            options={Object.fromEntries(categories.map((g) => [g.id, g.name]))}
            value={category}
            onChange={(v) => setCategory(Number(v))}
          />
          <Pick
            label="Тип для подбора"
            value={kind}
            options={{ camera: 'Камера', lens: 'Объектив', battery: 'Аккумулятор', other: 'Другой' }}
            onChange={setKind}
          />
        </div>
        <Pick label="Доступ к модели" value={level} options={levels} onChange={setLevel} />
        {cat.level !== 'СО/ССФ' && <small>Ограничение категории · {levels[cat.level]}</small>}
        <Num label="Максимум одновременно в рентале" value={limit} onChange={setLimit} required />
        <Toggle label="Используются наклейки с номерами" checked={numbered} onChange={setNumbered} />
        <TextField
          label="Краткое описание"
          value={desc}
          limit={800}
          rows={3}
          onChange={setDesc}
          required={published}
        />
        <TextField
          label="Что входит в одну единицу"
          value={contents}
          limit={500}
          rows={3}
          onChange={setContents}
          required={published}
        />
        <Picture value={picture} label="Фото модели" onChange={setPicture} />
        {!picture && <small>До загрузки своего снимка используется иллюстрация категории.</small>}
        {tags.input}
        {['camera', 'lens'].includes(kind) && (
          <TextField label="Байонет" value={mount} onChange={setMount} limit={80} />
        )}
        {['camera', 'battery'].includes(kind) && (
          <TextField label="Тип аккумулятора" value={battery} onChange={setBattery} limit={80} />
        )}
        {kind === 'camera' && (
          <>
            <Toggle label="Объектив встроен или в комплекте" checked={lens} onChange={setLens} />
            <Toggle label="Аккумулятор в комплекте" checked={included} onChange={setIncluded} />
          </>
        )}
        {specifications.length > 0 && (
          <details className="inv-fold">
            <summary>Характеристики · {specifications.length}</summary>
            <div className="inv-stack">
              {specifications.map((k) => (
                <TextField
                  key={k}
                  label={k}
                  limit={180}
                  value={specs[k] || ''}
                  onChange={(v) => setSpecs({ ...specs, [k]: v })}
                />
              ))}
            </div>
          </details>
        )}
        <details className="inv-fold">
          <summary>Как пользоваться</summary>
          <div className="inv-stack">
            <TextField label="Короткая памятка" value={guide} limit={1000} rows={3} onChange={setGuide} />
            <TextField
              label="Ссылка на инструкцию или видео"
              value={link}
              limit={500}
              onChange={setLink}
              placeholder="https://"
            />
          </div>
        </details>
        <Toggle label="Опубликовать модель" checked={published} onChange={setPublished} />
        <Button kind="secondary" onClick={() => setPreview(!preview)} aria-expanded={preview}>
          <Eye />
          Как увидит участник
        </Button>
        {preview && (
          <article className="subcard inv-stack">
            <img className="inv-shot" alt={name} src={modelPhoto({ name, photo })} />
            <h3>{name || 'Без названия'}</h3>
            <p>{desc}</p>
            <small>{contents}</small>
            <div>
              <Tag>{levels[level]}</Tag>
            </div>
            <p>В рентале до {Math.min(edit ? m.ready : 0, Number(limit) || 0)} шт.</p>
            {(guide || link) && (
              <>
                <b>Как пользоваться</b>
                <p>{guide}</p>
                <small>{link}</small>
              </>
            )}
          </article>
        )}
        <Actions
          label={published ? 'Сохранить модель' : 'Сохранить черновик'}
          error={error}
          disabled={!!tags.error}
        />
      </form>
    </Modal>
  )
}

export function AddUnits({ record, close }: { record: ModelData } & Close) {
  const [data] = useState(record)
  const { model, units } = data
  const occupied = new Set(units.filter((u) => u.state !== 'retired').map((u) => u.number))
  const free: number[] = []
  for (let i = 1; i <= 999999 && free.length < 8; i++) if (!occupied.has(i)) free.push(i)
  const [numbers, setNumbers] = useState(''),
    [place, setPlace] = useState('Рубка'),
    [contents, setContents] = useState('')
  const { save, error, setError } = useSave(close)
  return (
    <Modal title="Добавить экземпляры" close={close}>
      <form
        className="inv-stack"
        onSubmit={(e) => {
          e.preventDefault()
          const values = numbers.trim().split(/[\s,]+/)
          if (values.some((v) => !/^\d{1,6}$/.test(v) || !Number(v))) {
            setError('Проверь номера. В каждом от одной до шести цифр.')
            return
          }
          void save(
            'models/' + model.id + '/units',
            { version: model.version, numbers: values.map(Number), place, contents },
            'Паспорта добавлены',
          )
        }}
      >
        <p>{model.name}</p>
        <TextField
          label={model.numbered ? 'Номера наклеек через запятую' : 'Внутренние номера через запятую'}
          limit={1000}
          rows={2}
          value={numbers}
          onChange={setNumbers}
          required
        />
        <small>Свободные номера</small>
        <div className="chips">
          {free.map((n) => {
            const selected = list(numbers).includes(String(n))
            return (
              <button
                type="button"
                key={n}
                aria-pressed={selected}
                onClick={() =>
                  setNumbers(
                    (selected
                      ? list(numbers).filter((v) => v !== String(n))
                      : [...list(numbers), String(n)]
                    ).join(', '),
                  )
                }
              >
                {n}
              </button>
            )
          })}
        </div>
        <TextField label="Место хранения" value={place} required limit={120} onChange={setPlace} />
        <TextField
          label="Отличия комплекта от стандартного"
          limit={500}
          rows={2}
          value={contents}
          onChange={setContents}
        />
        <small>Лимит модели останется прежним · {model.limit} шт.</small>
        <Actions label="Создать паспорта" error={error} />
      </form>
    </Modal>
  )
}

export function Archive({
  record,
  action,
  close,
}: { record: ModelData; action: 'remove' | 'restore' | 'archive' } & Close) {
  const { go } = useApp()
  const [data] = useState(record)
  const [reason, setReason] = useState('')
  const { save, error } = useSave(close)
  const label = { archive: 'В архив', restore: 'Восстановить', remove: 'Удалить ошибочную запись' }[action]
  return (
    <Modal title={label} close={close}>
      <form
        className="inv-stack"
        onSubmit={async (e) => {
          e.preventDefault()
          const result = await save(
            'models/' + data.model.id,
            { action, version: data.model.version, confirmed: true, reason },
            'Реестр обновлён',
          )
          if (result && action === 'remove') go('inventory', true)
        }}
      >
        <b>{data.model.name}</b>
        <Notice>
          {action === 'archive'
            ? 'Паспорта и история сохранятся. Разбери открытые выдачи до архивирования.'
            : action === 'restore'
              ? 'Сохранится прежняя видимость. Ремонт, списание и закрытия останутся в силе.'
              : 'Удалить можно только ошибочную модель без паспортов, наборов и истории.'}
        </Notice>
        {action !== 'restore' && <Impact rows={data.bookings} />}
        <TextField label="Причина" limit={500} rows={2} required value={reason} onChange={setReason} />
        <Actions label={label} error={error} disabled={action !== 'restore' && !!data.bookings.length} />
      </form>
    </Modal>
  )
}
