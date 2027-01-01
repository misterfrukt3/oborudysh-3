import { useMemo, useRef, useState } from 'react'
import { ChevronDown, CirclePlay, ImagePlus, Link, Plus, RotateCcw, Trash2 } from 'lucide-react'
import type { Config, Help, HelpMaterial, HintTemplate } from './types'
import { Button, HelpPicture, Notice } from './ui'
import { helpUrl } from './helpUrl'
import { prepare } from './talk-photos'

const maxPhotos = 32
const maxMaterials = 6
const maxBytes = 4 * 1024 * 1024

export function publishedHelp(help: Help[], ids: number[]) {
  // The receipt contains only the new IDs in request order. Never resend the local files.
  let index = 0
  return help.map((item) =>
    !item.materials
      ? item
      : {
          ...item,
          materials: item.materials.map((m): HelpMaterial =>
            m.kind === 'photo' && m.image ? { kind: 'photo', title: m.title, photo: ids[index++] } : m,
          ),
        },
  )
}

function hintProblem(template: HintTemplate, text: string) {
  if (!text.trim()) return 'Введи текст подсказки.'
  const tag = template.text.match(/{[^}]+}/)?.[0]
  if (tag && text.split(tag).length !== 2) return 'Оставь в тексте одну метку ' + tag + '.'
  if (/[{}]/.test(tag ? text.replace(tag, '') : text)) return 'Убери неизвестную метку или фигурные скобки.'
  return ''
}

export function helpProblem(cfg: Config, templates: HintTemplate[], version: number) {
  // Base64 is plain ASCII without JSON escapes. Count it once without copying all images on each keystroke.
  let imageBytes = 0
  const rest = JSON.stringify({ version, data: cfg }, (k, v) => {
    if (k !== 'image' || typeof v !== 'string') return v
    imageBytes += v.length
    return ''
  })
  const total = imageBytes + new TextEncoder().encode(rest).length
  if (total >= maxBytes)
    return 'Больше 4 МиБ за одно сохранение. Убери часть новых фото и добавь их после сохранения.'
  for (const [index, item] of cfg.help.entries()) {
    const prefix = 'Вопрос ' + (index + 1) + '. '
    if (!item.category.trim() || !item.question.trim() || !item.answer.trim())
      return prefix + 'Заполни категорию, вопрос и ответ.'
    for (const [i, material] of (item.materials || []).entries()) {
      if (!material.title.trim()) return prefix + 'Добавь подпись к материалу ' + (i + 1) + '.'
      if (material.kind !== 'photo' && !helpUrl(material.url))
        return prefix + 'Укажи HTTPS-ссылку на внешний сайт для материала ' + (i + 1) + '.'
    }
  }
  for (const template of templates) {
    const text = cfg.bookingHints?.[template.key] ?? template.text
    const issue = hintProblem(template, text)
    if (issue) return '«' + template.title + '». ' + issue
  }
  return ''
}

function HintEditor({
  templates,
  values,
  update,
}: {
  templates: HintTemplate[]
  values: Record<string, string>
  update: (v: Record<string, string>) => void
}) {
  const [selected, select] = useState(templates[0].key)
  const template = templates.find((t) => t.key === selected)!
  const text = values[selected] ?? template.text
  const example = text
    .replace('{срок}', '05.03.2027 в 16:00 мск')
    .replace('{время}', '06.03.2027 в 14:00 мск')
    .replace('{кто}', 'старшего администратора')
  const tag = template.text.match(/{[^}]+}/)?.[0]
  const change = (v: string) => {
    const next = { ...values }
    if (v === template.text) delete next[selected]
    else next[selected] = v
    update(next)
  }
  return (
    <div className="stack">
      <small>
        Текст появится в списках и карточках брони. Доступные действия, статус и сроки определяет
        приложение.
      </small>
      <label className="field help-stage">
        <span>
          Этап брони
          {values[selected] !== undefined && (
            <span className="help-stage-edited" aria-hidden="true">
              изменено
            </span>
          )}
        </span>
        <span className="help-stage-choice">
          <select value={selected} onChange={(e) => select(e.target.value)}>
            {templates.map((t) => (
              <option key={t.key} value={t.key}>
                {t.title}
                {values[t.key] !== undefined ? ' · изменено' : ''}
              </option>
            ))}
          </select>
          <span className="help-stage-current" aria-hidden="true">
            {template.title}
            <ChevronDown size={18} />
          </span>
        </span>
      </label>
      <label className="field">
        Текст подсказки
        {tag && (
          <small>
            Оставь метку <b>{tag}</b>. В карточке на её месте появится{' '}
            {tag === '{кто}' ? 'роль сотрудника' : tag === '{срок}' ? 'срок исправления' : 'время начала'}.
          </small>
        )}
        <textarea
          aria-label="Текст подсказки"
          value={text}
          rows={4}
          maxLength={400}
          onChange={(e) => change(e.target.value)}
        />
        <small>{text.length} из 400</small>
      </label>
      {!hintProblem(template, text) && (
        <div className="subcard help-example">
          <small>Пример в карточке</small>
          <p>{example}</p>
        </div>
      )}
      <Button kind="secondary" disabled={text === template.text} onClick={() => change(template.text)}>
        <RotateCcw />
        Вернуть стандартный текст
      </Button>
    </div>
  )
}

function QuestionEditor({
  item,
  change,
  count,
  pending,
  remove,
}: {
  item: Help
  change: (item: Help) => void
  count: number
  pending: (v: boolean) => void
  remove: () => void
}) {
  const [error, fail] = useState('')
  const [confirm, ask] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  const replacement = useRef<number | undefined>(undefined)
  const materials = item.materials || []
  const edit = (index: number, value: HelpMaterial) => {
    const next = [...materials]
    next[index] = value
    change({ ...item, materials: next })
  }
  const browse = (index?: number) => {
    replacement.current = index
    picker.current?.click()
  }
  const pick = async (input: HTMLInputElement) => {
    const file = input.files?.[0]
    input.value = ''
    if (!file) return
    const index = replacement.current ?? materials.length
    pending(true)
    fail('')
    try {
      const image = await prepare(file)
      edit(index, { kind: 'photo', title: materials[index]?.title || '', image })
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Не удалось прочитать фото.')
    } finally {
      pending(false)
    }
  }
  return (
    <div className="stack help-edit-answer">
      <label className="field">
        Категория
        <input
          value={item.category}
          autoFocus={!item.category && !item.question}
          maxLength={1500}
          onChange={(e) => change({ ...item, category: e.target.value })}
        />
      </label>
      <label className="field">
        Вопрос
        <input
          value={item.question}
          maxLength={1500}
          onChange={(e) => change({ ...item, question: e.target.value })}
        />
      </label>
      <label className="field">
        Ответ
        <textarea
          value={item.answer}
          rows={4}
          maxLength={1500}
          onChange={(e) => change({ ...item, answer: e.target.value })}
        />
      </label>
      <div>
        <h3>
          Материалы · {materials.length} из {maxMaterials}
        </h3>
        <small>
          Фото загружаются с устройства. Для видео и страниц нужна HTTPS-ссылка. Сайт откроется по нажатию.
        </small>
      </div>
      <input
        ref={picker}
        type="file"
        hidden
        aria-label="Файл фотографии"
        accept="image/jpeg,image/png,image/webp,image/avif,image/heic,image/heif"
        onChange={(e) => void pick(e.currentTarget)}
      />
      {materials.map((m, i) => (
        <div className="subcard stack tight help-edit-item" key={i}>
          <div className="row">
            <b>
              {i + 1}. {m.kind === 'photo' ? 'Фото' : m.kind === 'video' ? 'Видео' : 'Ссылка'}
            </b>
            <button
              type="button"
              className="round"
              aria-label={'Убрать материал ' + (i + 1)}
              onClick={() => change({ ...item, materials: materials.filter((_, n) => i !== n) })}
            >
              <Trash2 />
            </button>
          </div>
          {m.kind === 'photo' ? (
            <>
              <HelpPicture item={m} />
              <Button kind="secondary" onClick={() => browse(i)}>
                Заменить фото
              </Button>
            </>
          ) : (
            <label className="field">
              {m.kind === 'video' ? 'Ссылка на видео' : 'Адрес страницы'}
              <input
                value={m.url}
                type="url"
                inputMode="url"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                placeholder="https://"
                maxLength={2048}
                onChange={(e) => edit(i, { ...m, url: e.target.value })}
              />
              {helpUrl(m.url) && <small className="help-host">Откроется {helpUrl(m.url)?.hostname}</small>}
            </label>
          )}
          <label className="field">
            {m.kind === 'photo' ? 'Подпись к фото' : m.kind === 'video' ? 'Название видео' : 'Текст ссылки'}
            <input
              maxLength={120}
              value={m.title}
              onChange={(e) => edit(i, { ...m, title: e.target.value })}
            />
          </label>
        </div>
      ))}
      {error && <Notice tone="error">{error}</Notice>}
      {materials.length < maxMaterials && (
        <div className="chips help-add-material">
          <button type="button" disabled={count >= maxPhotos} onClick={() => browse()}>
            <ImagePlus size={17} />
            Добавить фото
          </button>
          <button
            type="button"
            onClick={() => edit(materials.length, { kind: 'video', title: '', url: '' })}
          >
            <CirclePlay size={17} />
            Добавить видео
          </button>
          <button
            type="button"
            onClick={() => edit(materials.length, { kind: 'link', title: '', url: '' })}
          >
            <Link size={17} />
            Добавить ссылку
          </button>
        </div>
      )}
      <small>
        Во всей помощи {count} из {maxPhotos} фото. За раз можно сохранить до 4 МиБ с учётом текста и
        подготовки фотографий.
      </small>
      {confirm ? (
        <div className="stack tight">
          <b>Убрать вопрос вместе с материалами?</b>
          <Button kind="secondary" onClick={remove}>
            Да, убрать вопрос
          </Button>
          <Button kind="plain" onClick={() => ask(false)}>
            Оставить вопрос
          </Button>
        </div>
      ) : (
        <Button kind="plain" onClick={() => ask(true)}>
          <Trash2 />
          Убрать вопрос
        </Button>
      )}
    </div>
  )
}

export default function HelpEditor({
  cfg,
  templates,
  update,
  pending,
}: {
  cfg: Config
  templates: HintTemplate[]
  update: (v: Partial<Config>) => void
  pending: (v: boolean) => void
}) {
  const [hints, showHints] = useState(false)
  const [expanded, expand] = useState(-1)
  const count = useMemo(
    () =>
      cfg.help.reduce((n, item) => n + (item.materials || []).filter((m) => m.kind === 'photo').length, 0),
    [cfg.help],
  )
  return (
    <>
      <div className="tab-strip" role="group" aria-label="Содержание помощи">
        <button type="button" aria-pressed={!hints} onClick={() => showHints(false)}>
          Вопросы и ответы
        </button>
        <button type="button" aria-pressed={hints} onClick={() => showHints(true)}>
          Подсказки к броням
        </button>
      </div>
      {hints ? (
        <HintEditor
          templates={templates}
          values={cfg.bookingHints || {}}
          update={(bookingHints) => update({ bookingHints })}
        />
      ) : (
        <>
          <small>
            Вопросы и материалы видны всем, даже до регистрации. Для студий 626 и 628 укажи разные условия.
          </small>
          <div className="help-edit-list">
            {cfg.help.map((item, i) => (
              <div key={i} className="help-edit-card">
                <button
                  className="help-edit-summary"
                  type="button"
                  aria-expanded={expanded === i}
                  onClick={() => expand(expanded === i ? -1 : i)}
                >
                  <span>
                    <small>
                      {i + 1}. {item.category || 'Без категории'}
                    </small>
                    <b>{item.question || 'Новый вопрос'}</b>
                  </span>
                  <ChevronDown size={18} />
                </button>
                {expanded === i && (
                  <QuestionEditor
                    item={item}
                    count={count}
                    pending={pending}
                    change={(v) => update({ help: cfg.help.map((h, n) => (n === i ? v : h)) })}
                    remove={() => {
                      expand(-1)
                      update({ help: cfg.help.filter((_, n) => n !== i) })
                    }}
                  />
                )}
              </div>
            ))}
          </div>
          <Button
            kind="secondary"
            disabled={cfg.help.length >= 80}
            onClick={() => {
              expand(cfg.help.length)
              update({ help: [...cfg.help, { category: '', question: '', answer: '' }] })
            }}
          >
            <Plus />
            Добавить вопрос
          </Button>
        </>
      )}
    </>
  )
}
