import { useId, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { packageText } from './bookingTypes'
import { TextField } from './fields'
import { type Model, Toggle } from './inventoryCommon'
import { Button } from './ui'

const empty = (key: number) => ({ key, name: '', quantity: '1' })
const normalize = (s: string) => s.normalize('NFC').trim().replace(/\s+/gu, ' ')

export function useModelContents(model: Model | undefined, published: boolean) {
  const id = useId()
  const [text, setText] = useState(model?.contents || '')
  const [enabled, enable] = useState(!!model?.packageParts?.length)
  const [rows, setRows] = useState(() =>
    model?.packageParts?.length
      ? model.packageParts.map(({ name, quantity }, key) => ({ key, name, quantity: String(quantity) }))
      : [empty(0)],
  )
  const parts = rows.map((r) => ({ name: normalize(r.name), quantity: Number(r.quantity) }))
  const normalized = parts.map((p) => p.name.toLowerCase())
  const errors = rows.map((r, i) => ({
    name:
      r.name && !/[\p{L}\p{N}]/u.test(parts[i].name)
        ? 'В названии нужны буквы или цифры.'
        : normalized[i] && normalized.indexOf(normalized[i]) !== i
          ? 'Такая позиция уже есть. Укажи общее количество в одной строке.'
          : '',
    quantity:
      r.quantity && (!/^\d{1,6}$/.test(r.quantity) || !parts[i].quantity)
        ? 'Количество от 1 до 999999.'
        : '',
  }))
  const valid = rows.every((r, i) => r.name && r.quantity && !errors[i].name && !errors[i].quantity)
  const summary = packageText(parts)
  const long = valid && summary.length > 500
  const change = (key: number, patch: { name?: string; quantity?: string }) =>
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  const focus = (key: number) =>
    requestAnimationFrame(() => document.getElementById(id + '-' + key)?.focus())
  const input = (
    <>
      <Toggle label="Неделимый комплект" checked={enabled} onChange={enable} />
      {enabled ? (
        <div className="inv-stack inv-parts" role="group" aria-label="Состав одного комплекта">
          <small>Укажи состав одного комплекта. Все позиции бронируют, выдают и возвращают вместе.</small>
          {!model?.packageParts?.length && text && (
            <small>При сохранении список заменит описание «{text}».</small>
          )}
          {rows.map(({ key, name, quantity }, i) => {
            const error = errors[i]
            const message = id + '-error-' + key
            return (
              <div className="inv-part" key={key}>
                <label className="field">
                  Позиция {i + 1}
                  <input
                    id={id + '-' + key}
                    type="text"
                    placeholder="Название"
                    required
                    maxLength={120}
                    value={name}
                    aria-invalid={!!error.name}
                    aria-describedby={error.name ? message : undefined}
                    onChange={(e) => change(key, { name: e.target.value })}
                  />
                </label>
                <label className="field">
                  Шт.
                  <input
                    type="text"
                    inputMode="numeric"
                    aria-label={'Количество в комплекте · ' + (i + 1)}
                    required
                    maxLength={6}
                    value={quantity}
                    aria-invalid={!!error.quantity}
                    aria-describedby={error.quantity ? message : undefined}
                    onChange={(e) => change(key, { quantity: e.target.value })}
                  />
                </label>
                <button
                  type="button"
                  className="round"
                  disabled={rows.length === 1}
                  aria-label={'Удалить позицию ' + (i + 1)}
                  onClick={() => {
                    setRows(rows.filter((r) => r.key !== key))
                    focus((rows[i + 1] || rows[i - 1]).key)
                  }}
                >
                  <Trash2 />
                </button>
                {(error.name || error.quantity) && (
                  <small id={message} className="error" role="alert">
                    {[error.name, error.quantity].filter(Boolean).join(' ')}
                  </small>
                )}
              </div>
            )
          })}
          {rows.length < 20 && (
            <Button
              kind="secondary"
              onClick={() => {
                const next = empty(rows[rows.length - 1].key + 1)
                setRows([...rows, next])
                focus(next.key)
              }}
            >
              <Plus size={18} />
              Добавить позицию
            </Button>
          )}
          {long ? (
            <small className="error" role="alert">
              Сократи названия. Комплектация занимает {summary.length} из 500 символов.
            </small>
          ) : valid ? (
            <small>В двух комплектах · {packageText(parts, 2)}</small>
          ) : null}
        </div>
      ) : (
        <TextField
          label="Что входит в одну единицу"
          value={text}
          limit={500}
          rows={3}
          onChange={setText}
          required={published}
        />
      )}
    </>
  )
  return {
    input,
    data: enabled ? { packageParts: parts } : { contents: text, packageParts: [] },
    preview: enabled ? (valid ? 'В комплекте · ' + summary : 'Заполни состав комплекта') : text,
    error: enabled && (long || errors.some((e) => !!e.name || !!e.quantity)),
  }
}
