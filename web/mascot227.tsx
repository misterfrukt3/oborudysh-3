import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { appVisible, watchActivity } from './api'
import './mascot227.css'

declare const __LOCAL_ART__: boolean

const reduced = matchMedia('(prefers-reduced-motion: reduce)')
const subscribe = (notify: () => void) => {
  reduced.addEventListener('change', notify)
  return () => reduced.removeEventListener('change', notify)
}
const useReduced = () => useSyncExternalStore(subscribe, () => reduced.matches)

const clips = {
  hand: { last: 54, still: 6, duration: 1800 },
  focus: { last: 18, still: 0, duration: 1480 },
  check: { last: 18, still: 18, duration: 920 },
  down: { last: 16, still: 16, duration: 1180 },
  rest: { last: 15, still: 5, duration: 3550 },
}
type Clip = keyof typeof clips
type Pose = Clip | 'still'
const loaded = new Map<Clip, string[]>()

async function frames(clip: Clip, signal: AbortSignal) {
  const known = loaded.get(clip)
  if (known) return known
  const response = await fetch('/art/' + clip + '-frames.json', {
    signal,
    priority: 'low',
    credentials: 'omit',
  })
  if (!response.ok) throw new Error('Не удалось получить анимацию')
  const data: unknown = await response.json()
  if (!Array.isArray(data) || data.length !== clips[clip].last || data.some((s) => typeof s !== 'string'))
    throw new Error('Неполная анимация')
  loaded.set(clip, data)
  return data as string[]
}

function ease(t: number) {
  const x = Math.max(0, Math.min(1, t))
  return x * x * (3 - 2 * x)
}

function position(clip: Clip, t: number) {
  switch (clip) {
    case 'focus':
      return ease((t - 0.05) / 0.38) - ease((t - 0.65) / 0.35)
    case 'down':
      return ease((t - 0.09) / 0.91)
    case 'check':
      return ease((t - 0.15) / 0.8)
    case 'rest':
      return 0.5 - 0.5 * Math.cos(2 * Math.PI * t)
    case 'hand':
      return t === 1 ? 0 : t
  }
}

// Draw from the decoded images. Reassigning an <img> URL on every tick can trigger
// more requests in a WebView with caching disabled, even during the same wave.
function Sequence({ pose }: { pose: Pose }) {
  const screen = useRef<HTMLCanvasElement>(null)
  const [unavailable, fallback] = useState(false)
  const still = useReduced() || pose === 'still'
  useEffect(() => {
    const canvas = screen.current
    if (!canvas) return
    const context = canvas.getContext('2d')
    if (!context) return fallback(true)
    const clip = pose === 'still' ? 'hand' : pose
    const { last, duration, still: poster } = clips[clip]
    const images: HTMLImageElement[] = []
    const request = new AbortController()
    let cancelled = false
    let frame = 0
    let pause = 0
    let drawn = -1
    const load = async (n: number, sources?: string[]) => {
      const image = new Image()
      image.fetchPriority = 'low'
      image.decoding = 'async'
      image.src =
        sources && n > 0
          ? 'data:image/webp;base64,' + sources[n - 1]
          : '/art/' + clip + '-' + String(n).padStart(2, '0') + '.webp'
      await image.decode()
      images[n] = image
    }
    const draw = (n: number) => {
      if (drawn === n) return
      const image = images[n]
      if (drawn < 0) {
        canvas.width = image.naturalWidth
        canvas.height = image.naturalHeight
      }
      context.clearRect(0, 0, canvas.width, canvas.height)
      context.drawImage(image, 0, 0)
      drawn = n
      canvas.dataset.frame = String(n)
    }
    let resume: (() => void) | undefined
    const unsubscribe = watchActivity(() => resume?.())
    const begin = () => {
      let start = performance.now()
      let stopped: number | undefined
      // When Telegram changes visibility after a frame was requested, replace
      // the pending callback too. A minimized Mini App does no drawing.
      const step = () => {
        if (!appVisible()) {
          stopped ??= performance.now()
          return
        }
        if (stopped !== undefined) {
          start += performance.now() - stopped
          stopped = undefined
        }
        if (document.hidden) pause = window.setTimeout(() => tick(performance.now()), 33)
        else frame = requestAnimationFrame(tick)
      }
      resume = () => {
        cancelAnimationFrame(frame)
        clearTimeout(pause)
        step()
      }
      const tick = (now: number) => {
        const t = Math.max(0, (now - start) / duration)
        draw(Math.round(position(clip, Math.min(1, t)) * last))
        if (t < 1) return step()
        resume = undefined
        if (clip === 'hand') pause = window.setTimeout(begin, 1000)
        else if (clip === 'rest') begin()
        else images.length = 0
      }
      step()
    }
    const prepare = async () => {
      const initial = still ? poster : 0
      await load(initial, loaded.get(clip))
      if (cancelled) return
      draw(initial)
      if (still) return
      // Decode a few frames at once, starting with the fallback pose.
      const sources = await frames(clip, request.signal)
      const queue = Array.from({ length: last }, (_, n) => n + 1).filter((n) => n !== poster)
      if (poster) queue.unshift(poster)
      let next = 0
      const fill = async () => {
        while (!cancelled && next < queue.length) await load(queue[next++], sources)
      }
      await Promise.all([fill(), fill(), fill(), fill()])
      if (cancelled) return
      canvas.dataset.playing = ''
      begin()
    }
    const start = () => {
      observer.disconnect()
      void prepare().catch(() => {
        if (cancelled) return
        cancelled = true
        if (!images[poster] && !images[0]) return fallback(true)
        draw(images[poster] ? poster : 0)
        canvas.dataset.playing = ''
      })
    }
    // A hidden desktop illustration must not download its strip on a phone.
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) start()
    })
    if (canvas.getClientRects().length) start()
    else observer.observe(canvas)
    return () => {
      cancelled = true
      request.abort()
      unsubscribe()
      observer.disconnect()
      cancelAnimationFrame(frame)
      clearTimeout(pause)
      delete canvas.dataset.playing
    }
  }, [pose, still])
  if (unavailable) return <Camera />
  return <canvas className="m227-image" ref={screen} />
}

function Camera() {
  const [unavailable, fallback] = useState(!navigator.onLine)
  // When the whole connection drops even the public illustration can be unreachable.
  if (unavailable)
    return (
      <svg className="m227-image m227-camera m227-inline" viewBox="0 0 180 140">
        <path d="M37 40h21l8-13h46l8 13h23q12 0 12 12v54q0 12-12 12H37q-12 0-12-12V52q0-12 12-12Z" />
        <circle cx="92" cy="78" r="30" />
        <circle cx="92" cy="78" r="18" />
        <path d="M84 74q2-5 8-5M43 55h6" />
      </svg>
    )
  return (
    <img
      className="m227-image m227-camera"
      src="/art/equipment-camera.svg"
      alt=""
      onError={() => fallback(true)}
    />
  )
}

export function Mascot({ pose = 'hand' }: { pose?: Pose }) {
  return (
    <span className={'mascot m227 m227-' + pose} aria-hidden="true">
      {pose === 'focus' && (
        <svg viewBox="0 0 300 270">
          <path d="M12 52V27q0-15 15-15h25m196 0h25q15 0 15 15v25m0 166v25q0 15-15 15h-25m-196 0H27q-15 0-15-15v-25" />
        </svg>
      )}
      {__LOCAL_ART__ ? <Sequence key={pose} pose={pose} /> : <Camera />}
      {pose === 'rest' && (
        <svg viewBox="0 0 180 140">
          <path d="M86 34h8l-8 9h8" />
          <path d="M99 18h13L99 32h13" />
        </svg>
      )}
      {pose === 'check' && (
        <svg viewBox="0 0 200 180">
          <path d="M145 39l6-14m2 19 14-10m-9 19 15-2" />
          {!__LOCAL_ART__ && <path pathLength="1" className="m227-tick" d="m88 99 10 9 21-25" />}
        </svg>
      )}
    </span>
  )
}

export function LaunchScreen({ ready = false }: { ready?: boolean }) {
  const [shown, show] = useState(!ready)
  const reduce = useReduced()
  useEffect(() => {
    if (!ready || !shown) return
    if (reduce) return show(false)
    const timer = window.setTimeout(() => show(false), 180)
    return () => clearTimeout(timer)
  }, [ready, shown, reduce])
  if (!shown || (ready && reduce)) return null
  return (
    <div className="m227-launch" role="status" aria-hidden={ready} data-ready={ready}>
      <Mascot pose="focus" />
      <span className="m227-name">Оборудыш</span>
      <span>Загружаем…</span>
    </div>
  )
}

export function BookingSent({ user }: { user?: string }) {
  const [wake] = useState(() => user !== undefined && sessions.get(user) === 'rest' && !awakened.has(user))
  useEffect(() => {
    if (wake && user !== undefined) awakened.add(user)
  }, [wake, user])
  return (
    <span className="m227-sent">
      <span className={wake ? 'm227-wake' : ''} aria-hidden="true">
        {wake && __LOCAL_ART__ && (
          <img
            alt=""
            src="/art/rest-05.webp"
            onError={(e) => {
              e.currentTarget.hidden = true
            }}
          />
        )}
        <Mascot pose="check" />
      </span>
      <strong>Заявка отправлена</strong>
    </span>
  )
}

// 02.09: keep the pose picked at entry even if a booking is sent in this session.
// Only the rotation index survives a reload. Never persist a person's booking state.
const poses = [4, 5, 7] as const
type TilePose = (typeof poses)[number] | 'rest'
const sessions = new Map<string, TilePose>()
const awakened = new Set<string>()
function nextPose() {
  let index = 0
  try {
    index = Number(localStorage.getItem('ob3.pose')) || 0
    localStorage.setItem('ob3.pose', String((index + 1) % poses.length))
  } catch {
    // Embedded clients can disable persistent storage.
  }
  return poses[index] || poses[0]
}

function observeTheme(notify: () => void) {
  const observer = new MutationObserver(notify)
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  return () => observer.disconnect()
}

function LocalPose({ pose }: { pose: number }) {
  const theme = useSyncExternalStore(observeTheme, () => document.documentElement.dataset.theme || 'light')
  return (
    <img
      className="m227-buddy"
      src={'/art/mascot-' + pose + '-' + theme + '.png'}
      onLoad={(event) => {
        event.currentTarget.hidden = false
      }}
      onError={(event) => {
        const img = event.currentTarget
        if (!img.src.endsWith('/mascot-camera.webp')) img.src = '/art/mascot-camera.webp'
        else img.hidden = true
      }}
      alt=""
    />
  )
}

function TileArt({ pose }: { pose: TilePose }) {
  if (pose === 'rest') return <Mascot pose="rest" />
  if (__LOCAL_ART__) return <LocalPose pose={pose} />
  const asset = { 4: 'camera', 5: 'lens', 7: 'light' }[pose]
  return <img className="m227-buddy" src={'/art/equipment-' + asset + '.svg'} alt="" />
}

export function TileMascot({ user, empty }: { user: string; empty?: boolean }) {
  const [pose, select] = useState(() => sessions.get(user))
  const [entering, enter] = useState(false)
  const reduce = useReduced()
  useLayoutEffect(() => {
    if (empty === undefined || pose) return
    const picked = empty ? 'rest' : nextPose()
    sessions.set(user, picked)
    select(picked)
    enter(!reduce && picked !== 4)
  }, [user, empty, pose, reduce])
  useEffect(() => {
    if (!entering) return
    // WebKit can skip animationend when the window is obscured mid-fade.
    if (reduce) enter(false)
    else {
      const expiry = window.setTimeout(() => enter(false), 400)
      return () => clearTimeout(expiry)
    }
  }, [entering, reduce])
  return (
    <span className="m227-tile" data-pose={pose} aria-hidden="true">
      {(!pose || (entering && !reduce)) && (
        <span className={pose ? 'm227-out' : ''}>
          <TileArt pose={4} />
        </span>
      )}
      {pose && (
        <span
          className={entering && !reduce ? 'm227-in' : ''}
          onAnimationEnd={(event) => {
            if (event.currentTarget === event.target) enter(false)
          }}
        >
          <TileArt pose={pose} />
        </span>
      )}
    </span>
  )
}
