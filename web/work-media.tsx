import { tabStorage } from './tabStorage'
import { useEffect, useRef, useState } from 'react'
import { Camera, FlaskConical, Images, RefreshCw, Trash2 } from 'lucide-react'
import { command, asError } from './api'
import { Button, Notice, useApp, useLoad } from './ui'
import { Surface, type Card } from './work-common'

export function Photo({ booking, id }: { booking: number; id: number }) {
  const { data, error, retry } = useLoad<{ image: string }>('/work/' + booking + '/photos/' + id, 0)
  if (error)
    return (
      <Button kind="secondary" onClick={retry}>
        Повторить загрузку
      </Button>
    )
  return data ? <Surface src={data.image} /> : <span className="spin" />
}
export function Photos({ booking, ids }: { booking: number; ids?: number[] }) {
  return ids?.length ? (
    <div className="wk-strip">
      {ids.map((id) => (
        <Photo key={id} id={id} booking={booking} />
      ))}
    </div>
  ) : null
}

// Полноразмерный оригинал не отправляем. Canvas удаляет исходные метаданные.
async function shrink(file: File) {
  if (!/^image\/(png|jpeg|webp|heic|heif|avif)$/i.test(file.type) || file.size > 32 * 1024 * 1024)
    throw Error('Выбери фото до 32 МБ.')
  const url = await new Promise<string>((ok, fail) => {
    const reader = new FileReader()
    reader.onload = () => ok(String(reader.result))
    reader.onerror = () => fail(Error('Не удалось прочитать файл.'))
    reader.readAsDataURL(file)
  })
  const img = new Image()
  try {
    img.src = url
    try {
      await img.decode()
    } catch {
      throw Error('Не получилось открыть фото. Выбери другой снимок.')
    }
    const canvas = document.createElement('canvas'),
      ctx = canvas.getContext('2d', { alpha: false })
    if (!ctx || !img.naturalWidth || !img.naturalHeight) throw Error('Не удалось подготовить снимок.')
    for (let size = 1280; size >= 240; size = Math.floor(size * 0.8)) {
      const factor = Math.min(1, size / Math.max(img.naturalWidth, img.naturalHeight))
      canvas.width = Math.max(1, Math.round(img.naturalWidth * factor))
      canvas.height = Math.max(1, Math.round(img.naturalHeight * factor))
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
      const result = canvas.toDataURL('image/png')
      if (result.length < 1900000 && result.startsWith('data:image/png;base64,')) return result
    }
    throw Error('Снимок слишком большой. Попробуй другой.')
  } finally {
    img.removeAttribute('src')
  }
}

// Цветовая шкала для учебной сдачи без доступа к камере или галерее.
function samplePhoto(number: number, frame: number) {
  const canvas = document.createElement('canvas')
  canvas.width = 560
  canvas.height = 320
  const ctx = canvas.getContext('2d', { alpha: false })
  if (!ctx) throw Error('Не удалось подготовить учебный снимок.')
  ctx.fillStyle = '#211e35'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  const colors = ['#edeafa', '#ffd467', '#73e6f9', '#77dc96', '#c19aff', '#ff737b', '#6767ec']
  colors.forEach((color, i) => {
    ctx.fillStyle = color
    ctx.fillRect(i * 80, 0, 80, 190)
  })
  ctx.fillStyle = '#ffffff'
  ctx.font = 'bold 34px sans-serif'
  ctx.fillText('Учебный снимок', 24, 246)
  ctx.font = '24px sans-serif'
  ctx.fillText('Бронь №' + number + '   ·   Кадр ' + frame, 24, 289)
  return canvas.toDataURL('image/png')
}

// Храним только не подтверждённые сервером кадры этой вкладки, если браузер позволяет.
function cache(key: string, images?: string[]) {
  try {
    if (images !== undefined) {
      if (images.length) tabStorage.setItem(key, JSON.stringify(images))
      else tabStorage.removeItem(key)
    }
    return JSON.parse(tabStorage.getItem(key) || '[]') as string[]
  } catch {
    return []
  }
}

export function usePictures(card: Card, purpose: string, old?: number) {
  const { b, busy } = useApp()
  const slot = purpose === 'exchange' ? 'exchange:' + old : purpose
  const key = ['work-pictures', b.me.id, card.number, card.version, slot].join('.')
  const [ids, setIds] = useState<number[]>(card.staged[slot] || [])
  const [waiting, setWaiting] = useState<string[]>(() => cache(key))
  const [error, setError] = useState('')
  const [progress, setProgress] = useState('')
  const gate = useRef(false),
    active = useRef(true)
  const path = '/work/' + card.number + '/photos'
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const remember = (next: string[]) => {
    setWaiting(next)
    cache(key, next)
  }
  const training = b.demo && b.training && b.phoneRole && b.phoneRole !== 'self'
  const process = async (files: (File | 'sample')[] = [], remove?: number | 'discard') => {
    if (gate.current || busy) return
    gate.current = true
    setError('')
    const target = { version: card.version, purpose, ...(purpose === 'exchange' ? { old } : {}) }
    try {
      let queue = [...waiting],
        ready = [...ids]
      if (remove) {
        for (const id of remove === 'discard' ? ids : [remove]) {
          setProgress('Убираем снимок…')
          await command(path, { ...target, remove: id })
          if (!active.current) return
          setIds((list) => list.filter((n) => n !== id))
        }
        if (remove === 'discard') remember([])
        return true
      }
      if (files.length + queue.length + ready.length > card.limit)
        throw Error('Доступно снимков — ' + card.limit + '. Убери лишние кадры.')
      for (const file of files) {
        setProgress('Готовим снимки…')
        if (file === 'sample' && !training) return
        const image =
          file === 'sample'
            ? samplePhoto(card.number, Math.max(0, ...ready) + queue.length + 1)
            : await shrink(file)
        queue = [...queue, image]
        if (!active.current) return
        remember(queue)
      }
      while (queue.length && active.current) {
        setProgress('Загружаем · ' + (ready.length + 1) + ' из ' + (ready.length + queue.length))
        const receipt = await command(path, { ...target, image: queue[0] })
        if (!active.current) return
        if (!receipt.number) throw Error('Снимок не подтверждён. Повтори отправку.')
        if (!ready.includes(receipt.number)) ready = [...ready, receipt.number]
        setIds(ready)
        queue = queue.slice(1)
        remember(queue)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : asError(e).message)
    } finally {
      setProgress('')
      gate.current = false
    }
  }
  const disabled = busy || !!progress
  const field = (
    <div className="wk-photos stack tight" data-pending={!!progress}>
      <div className="row wrap">
        <strong>Фотографии</strong>
        <small>
          Загружено {ids.length} из {card.limit}
        </small>
      </div>
      {ids.length > 0 && (
        <div className="wk-strip">
          {ids.map((id, i) => (
            <div className="wk-frame" key={id}>
              <Photo booking={card.number} id={id} />
              <button
                type="button"
                disabled={disabled}
                onClick={() => void process([], id)}
                aria-label={'Убрать снимок ' + (i + 1)}
              >
                <Trash2 size={16} /> {i + 1}
              </button>
            </div>
          ))}
        </div>
      )}
      {progress && <small role="status">{progress}</small>}
      {error && <Notice tone="error">{error}</Notice>}
      {waiting.length > 0 && !progress && (
        <>
          <div className="wk-strip">
            {waiting.map((src, i) => (
              <Surface key={i} src={src} />
            ))}
          </div>
          <p>Осталось загрузить {waiting.length}. Загрузка ещё не подтверждает сдачу.</p>
          <div className="toolbar">
            <Button kind="secondary" onClick={() => void process()} disabled={disabled}>
              <RefreshCw size={17} />
              Продолжить отправку
            </Button>
            <Button
              kind="plain"
              disabled={disabled}
              onClick={() => {
                remember([])
                setError('')
              }}
            >
              Сбросить незагруженные
            </Button>
          </div>
        </>
      )}
      {training && ids.length + waiting.length < card.limit && (
        <Button kind="secondary" disabled={disabled} onClick={() => void process(['sample'])}>
          <FlaskConical size={18} /> Добавить учебный снимок
        </Button>
      )}
      {ids.length + waiting.length < card.limit && (
        <div className="wk-choices">
          {[true, false].map((camera) => (
            <label className="wk-file button secondary" key={String(camera)} aria-disabled={disabled}>
              {camera ? (
                <>
                  <Camera size={19} />
                  Снять
                </>
              ) : (
                <>
                  <Images size={19} />
                  Галерея
                </>
              )}
              <input
                type="file"
                accept="image/*"
                disabled={disabled}
                capture={camera ? 'environment' : undefined}
                multiple={!camera}
                onChange={(e) => {
                  const files = Array.from(e.target.files || [])
                  e.target.value = ''
                  if (files.length) void process(files)
                }}
              />
            </label>
          ))}
        </div>
      )}
    </div>
  )
  return {
    field,
    ids,
    disabled,
    uploading: !!progress || !!waiting.length,
    discard: () => process([], 'discard'),
  }
}
