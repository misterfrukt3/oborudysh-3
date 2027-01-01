import { useEffect, useRef, useState } from 'react'
import { Camera, Images, Trash2 } from 'lucide-react'
import { command } from './api'
import { currentTab } from './tabStorage'
import { Button, Notice, useApp, useLoad } from './ui'

export function OfflinePhotos() {
  return <small>Канал вложений отключён. Пока можно отправить только текст.</small>
}

export type DraftPhoto = number | { upload: number }
type Target = { booking?: number; thread?: number; private?: boolean; broadcast?: true }

const supported = ['jpeg', 'png', 'webp', 'heic', 'heif', 'avif'].map((type) => 'image/' + type)

// Load one local file at a time. Only the resized pixels are sent, never the filename or EXIF.
export async function prepare(file: File) {
  if (!file.size || file.size > 32 * 1024 * 1024) throw Error('Выбери непустой снимок до 32 МБ.')
  if (!supported.includes(file.type.toLowerCase())) throw Error('Выбери изображение JPEG, PNG или WebP.')
  const source = new Image()
  const canvas = document.createElement('canvas')
  try {
    try {
      source.src = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result))
        reader.onerror = reader.onabort = () => reject(Error())
        reader.readAsDataURL(file)
      })
      await source.decode()
    } catch {
      throw Error('Не удалось открыть фото. Попробуй JPEG или PNG.')
    }
    const w = source.naturalWidth,
      h = source.naturalHeight
    const ctx = canvas.getContext('2d', { alpha: false })
    if (!ctx || !w || !h) throw Error('Не удалось подготовить снимок.')
    for (const edge of [1600, 1280, 960, 720]) {
      const ratio = Math.min(1, edge / Math.max(w, h))
      canvas.width = Math.max(1, Math.round(w * ratio))
      canvas.height = Math.max(1, Math.round(h * ratio))
      ctx.fillStyle = '#fff'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.drawImage(source, 0, 0, canvas.width, canvas.height)
      const image = canvas.toDataURL('image/jpeg', 0.9)
      if (image.startsWith('data:image/jpeg;base64,') && image.length <= 1_900_000) return image
    }
    throw Error('Не удалось уменьшить фото. Выбери другой файл.')
  } finally {
    source.removeAttribute('src')
    canvas.width = canvas.height = 0
  }
}

export function PhotoPreview({
  item,
  n,
  readOnly = false,
  ready,
}: {
  item: DraftPhoto
  n: number
  readOnly?: boolean
  ready?: () => void
}) {
  const path = typeof item === 'number' ? null : '/talk/photos/' + item.upload
  const shot = useLoad<{ image: string }>(path, 0)
  if (!path) return <small>Учебный снимок {n}</small>
  if (shot.error)
    return readOnly ? (
      <button type="button" className="textlink" onClick={shot.retry}>
        Загрузить фото {n} заново
      </button>
    ) : (
      <small>Фото {n} недоступно. Убери его и выбери заново.</small>
    )
  if (!shot.data) return <span className="spin" />
  return (
    <img
      className="tk-thumbnail"
      style={{ objectFit: 'contain' }}
      alt={(readOnly ? 'Фото рассылки ' : 'Выбрано фото ') + n}
      src={shot.data.image}
      onLoad={ready}
    />
  )
}

async function discard(items: DraftPhoto[]) {
  const remove = items.flatMap((v) => (typeof v === 'number' ? [] : [v.upload]))
  if (remove.length) await command('/talk/photos', { remove })
}

export function usePhotos(value: DraftPhoto[], set: (next: DraftPhoto[]) => void, target: Target) {
  const { busy } = useApp()
  const [progress, update] = useState('')
  const [error, fail] = useState('')
  const files = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
  const active = useRef(true)
  const guard = useRef(false)
  const blocked = !!progress || busy
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  useEffect(() => fail(''), [target.private, target.booking, target.thread])

  const run = async (input: File[] | number) => {
    if (busy || guard.current) return
    const tab = currentTab()
    const live = () => active.current && tab()
    guard.current = true
    fail('')
    try {
      if (typeof input === 'number') {
        update('Убираем фото…')
        await discard([value[input]])
        if (live()) set(value.filter((_, i) => i !== input))
        return
      }
      if (!input.length) return
      if (value.length + input.length > 5)
        throw Error('К сообщению можно добавить до пяти фото. Отправь остальные следующим сообщением.')
      const picked = [...value]
      const failed: string[] = []
      for (const [i, file] of input.entries()) {
        if (!live()) return
        const n = value.length + i + 1
        update('Готовим фото ' + n + '…')
        try {
          const image = await prepare(file)
          if (!live()) return
          update('Загружаем фото ' + n + '…')
          const receipt = await command('/talk/photos', { ...target, image })
          if (!live()) return
          if (!receipt.number) throw Error('Выбери файл ещё раз.')
          if (!picked.some((v) => typeof v !== 'number' && v.upload === receipt.number))
            picked.push({ upload: receipt.number })
          set([...picked])
        } catch (e) {
          failed.push('Фото ' + n + '. ' + (e instanceof Error ? e.message : 'Выбери снимок заново.'))
        }
      }
      if (live()) fail(failed.join(' '))
    } catch (e) {
      if (live()) fail(e instanceof Error ? e.message : 'Проверь соединение и повтори попытку.')
    } finally {
      guard.current = false
      if (live()) update('')
    }
  }
  const picked = (input: HTMLInputElement) => {
    const list = Array.from(input.files || [])
    input.value = ''
    void run(list)
  }
  const full = value.length >= 5
  const panel = (
    <details className="tk-picker tk-upload" key={String(target.private)}>
      <summary>
        <Images size={18} />
        {target.broadcast
          ? 'Фото к рассылке'
          : target.private
            ? 'Фото к заметке'
            : 'Фото к сообщению'} · {value.length} из 5
      </summary>
      <div className="stack tight">
        <small>
          {target.booking ? 'Для сдачи нужен отдельный снимок. ' : ''}
          До отправки фото видишь только ты. Черновики фото хранятся сутки.
        </small>
        {!!value.length && (
          <div className="tk-pics">
            {value.map((item, i) => (
              <div className="tk-pending" key={typeof item === 'number' ? 'sample-' + i : item.upload}>
                <PhotoPreview item={item} n={i + 1} />
                <button
                  type="button"
                  className="simple"
                  disabled={blocked}
                  aria-label={'Убрать фото ' + (i + 1)}
                  onClick={() => void run(i)}
                >
                  <Trash2 size={16} /> Убрать
                </button>
              </div>
            ))}
          </div>
        )}
        <input
          ref={files}
          hidden
          type="file"
          multiple
          accept={supported.join(',')}
          aria-label="Фото с устройства"
          disabled={blocked || full}
          onChange={(e) => picked(e.currentTarget)}
        />
        <input
          ref={camera}
          hidden
          type="file"
          accept="image/*"
          capture="environment"
          aria-label="Фото с камеры"
          disabled={blocked || full}
          onChange={(e) => picked(e.currentTarget)}
        />
        {!full ? (
          <div className="toolbar">
            <Button kind="secondary" disabled={blocked} onClick={() => files.current?.click()}>
              <Images size={18} /> Выбрать фото
            </Button>
            <Button
              kind="secondary"
              className="tk-camera"
              disabled={blocked}
              onClick={() => camera.current?.click()}
            >
              <Camera size={18} /> Камера
            </Button>
          </div>
        ) : (
          <small>Остальные фото можно отправить следующим сообщением.</small>
        )}
        {progress && <small role="status">{progress}</small>}
        {error && <Notice tone="error">{error}</Notice>}
      </div>
    </details>
  )
  return {
    panel,
    blocked,
    forget: () => {
      fail('')
      void discard(value).catch(() => {
        // Even when offline, caller immediately strips IDs. The server expires abandoned drafts.
      })
    },
  }
}
