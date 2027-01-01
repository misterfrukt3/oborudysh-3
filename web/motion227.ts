import { appVisible, watchActivity } from './api'

// Motion for the shared controls. A running animation never owns the selected value,
// routes, network requests or focus. The DOM is already in its final state.
const reduced = matchMedia('(prefers-reduced-motion: reduce)')
const ease = 'cubic-bezier(.2,.76,.24,1)'
const slide = 'cubic-bezier(.36,.09,.32,1)'
const running = new Set<Animation>()

export function motionAllowed() {
  return !reduced.matches && appVisible() && typeof Element.prototype.animate === 'function'
}

export function playMotion(
  el: Element | null | undefined,
  name: string,
  frames: Keyframe[],
  duration: number,
  options: { easing?: string; delay?: number; done?: () => void } = {},
) {
  if (!el?.isConnected || !motionAllowed()) {
    options.done?.()
    return
  }
  const id = 'ob-' + name
  for (const effect of el.getAnimations?.() || []) if (effect.id === id) effect.cancel()
  const effect = el.animate(frames, {
    id,
    duration,
    delay: options.delay || 0,
    easing: options.easing || ease,
    fill: 'backwards',
  })
  running.add(effect)
  const clean = () => {
    if (!running.delete(effect)) return
    clearTimeout(watch)
    options.done?.()
  }
  // Some Telegram WebViews pause the animation clock while dispatching clicks.
  // Never leave an old selection painted in a foreground window.
  const watch = window.setTimeout(
    () => {
      effect.cancel()
      clean()
    },
    duration + (options.delay || 0) + 100,
  )
  effect.finished.then(clean, clean)
  return effect
}

function settle() {
  for (const effect of running) effect.cancel()
}

export function endColorTransition() {
  for (const effect of running) if (['ob-glide', 'ob-ink', 'ob-choice'].includes(effect.id)) effect.cancel()
}

export function markSelection(el: Element | null) {
  playMotion(
    el,
    'mark',
    [{ transform: 'scale(.84)' }, { transform: 'scale(1.05)', offset: 0.6 }, { transform: 'none' }],
    188,
  )
}

const tracks = [
  '.footnav nav',
  '.apphead nav',
  '.themes',
  '.tab-strip',
  '.tabs',
  '.section-options',
  '.tp-tabs',
  '.tp-quick',
  '.tp-strip',
  '.task-type',
  '.tk-sections',
  '.category-rail',
  '.tk-tabs',
  '[role=tablist]',
  '[data-motion-track]',
]
const selector = tracks.join(',')
const chosen = '[aria-pressed="true"],[aria-current="page"],[aria-selected="true"]'
const states = ['aria-pressed', 'aria-current', 'aria-selected']
const moving = new WeakMap<Element, { layer: HTMLElement; stop: () => void }>()

// A saturated moving background must carry its own contrasting ink. Mask
// stationary labels to the moving shape, so the letters never move or stretch.
function inkOverFill(
  group: HTMLElement,
  from: HTMLElement,
  to: HTMLElement,
  start: DOMRect,
  target: DOMRect,
  duration: number,
) {
  const labels = Array.from(group.children)
  if (
    !group.matches('.tp-tabs,.tab-strip:not(.bk-mine .tab-strip)') ||
    !labels.every((item) => item instanceof HTMLButtonElement && !item.childElementCount)
  )
    return
  const fill = getComputedStyle(to)
  const activeColor = fill.color,
    activeBackground = fill.backgroundColor
  const baseColor = getComputedStyle(from).color
  const radius = fill.borderRadius
  const rects = labels.map((button) => button.getBoundingClientRect())
  const pieces = labels.map((button, index) => {
    const rect = rects[index]
    const ink = document.createElement('span')
    ink.className = 'ob-ink'
    ink.dataset.caption = button.textContent || ''
    ink.setAttribute('aria-hidden', 'true')
    Object.assign(ink.style, {
      left: rect.left - target.left + 'px',
      width: rect.width + 'px',
      backgroundColor: activeBackground,
      color: activeColor,
    })
    const clip = (r: DOMRect) =>
      'inset(0px ' + (rect.right - r.right) + 'px 0px ' + (r.left - rect.left) + 'px round ' + radius + ')'
    to.append(ink)
    ink.style.clipPath = clip(target)
    const effect = playMotion(
      ink,
      'ink',
      [{ clipPath: clip(start) }, { clipPath: clip(target) }],
      duration,
      { easing: slide },
    )
    return () => {
      effect?.cancel()
      ink.remove()
    }
  })
  to.classList.add('ob-masked')
  to.style.setProperty('--ob-ink', baseColor)
  return () => {
    pieces.forEach((clear) => clear())
    to.classList.remove('ob-masked')
    to.style.removeProperty('--ob-ink')
  }
}

const wipes = new WeakMap<HTMLElement, { from: HTMLElement; coverage: () => number; stop: () => void }>()

// For a category rail (including its vertical desktop layout), mask the old
// and new fills in place. No intermediate category should flash as selected.
function wipeChoice(
  group: HTMLElement,
  from: HTMLElement,
  to: HTMLElement,
  origin: DOMRect,
  target: DOMRect,
) {
  const prior = wipes.get(group)
  const amount = prior?.from === to ? prior.coverage() : 1
  prior?.stop()
  if ([from, to].some((el) => el.matches(':disabled') || el.querySelector('svg')))
    return markSelection(to.querySelector('svg'))
  const vertical = Math.abs(origin.top - target.top) > 4
  const dir = Math.sign(vertical ? target.top - origin.top : target.left - origin.left)
  const active = getComputedStyle(to),
    inactive = getComputedStyle(from)
  const colour = active.color,
    background = active.backgroundColor
  const radius = active.borderRadius
  const day = group.matches('.tp-strip')
  const duration = day ? 235 : Math.max(140, Math.round(420 * Math.sqrt(amount)))
  const fills: { button: HTMLElement; ink: HTMLElement; effect?: Animation }[] = []
  const stop = () => {
    if (wipes.get(group)?.stop !== stop) return
    wipes.delete(group)
    for (const { button, ink, effect } of fills) {
      effect?.cancel()
      ink.remove()
      button.classList.remove('ob-clipped')
    }
    group.style.removeProperty('--ob-base')
    group.style.removeProperty('--ob-caption')
  }
  group.style.setProperty('--ob-base', inactive.backgroundColor)
  group.style.setProperty('--ob-caption', inactive.color)
  for (const button of [from, to]) {
    const ink = document.createElement('span')
    ink.className = 'ob-fill'
    ink.setAttribute('aria-hidden', 'true')
    ink.dataset.caption = day ? button.firstElementChild?.textContent || '' : button.textContent || ''
    if (day) ink.dataset.day = button.querySelector('b')?.textContent || ''
    ink.style.backgroundColor = background
    ink.style.color = colour
    button.classList.add('ob-clipped')
    button.append(ink)
    const clip = (v: number) =>
      'inset(' +
      (vertical ? [v, 0, -v, 0] : [0, -v, 0, v]).map((f) => f * 100 + '%').join(' ') +
      ' round ' +
      radius +
      ')'
    const end = button === from ? dir : 0
    ink.style.clipPath = clip(end)
    const effect = playMotion(
      ink,
      'choice',
      [{ clipPath: clip(end - dir * amount) }, { clipPath: clip(end) }],
      duration,
      { easing: day ? ease : slide, done: stop },
    )
    fills.push({ button, ink, effect })
  }
  const coverage = () => 1 - amount * (1 - (fills[1].effect?.effect?.getComputedTiming().progress ?? 1))
  wipes.set(group, { from, stop, coverage })
}

function glide(group: HTMLElement, from: HTMLElement, to: HTMLElement, pending?: DOMRect) {
  if (!motionAllowed() || !group.isConnected || group.closest('[data-motion-local]')) return
  const origin = from.getBoundingClientRect()
  const target = to.getBoundingClientRect()
  if (!target.width || !origin.width || !origin.height || !target.height) return
  if (group.matches('.category-rail,.tp-strip,.tk-tabs,.section-options'))
    return wipeChoice(group, from, to, origin, target)
  const prior = moving.get(group)
  const start = prior?.layer.getBoundingClientRect() || pending || origin
  prior?.stop()
  const dx = start.left - target.left,
    dy = start.top - target.top
  const distance = (r: DOMRect) =>
    Math.hypot(
      r.left - target.left + (r.width - target.width) / 2,
      r.top - target.top + (r.height - target.height) / 2,
    )
  const full = distance(origin)
  if (full < 1 || !start.width || !start.height) return
  const duration = Math.max(140, Math.round(420 * Math.sqrt(Math.min(1, distance(start) / full))))
  const style = getComputedStyle(to)
  // Separated or wrapping chips must not sweep across unrelated controls.
  // Keep the text, fill and contrast together on high-contrast choices.
  if (Math.abs(origin.top - target.top) > 4 || style.backgroundColor === 'rgba(0, 0, 0, 0)') {
    return highlight(to, dx, dy, duration)
  }
  const layer = document.createElement('span')
  layer.setAttribute('aria-hidden', 'true')
  layer.className = 'ob-glider'
  layer.style.backgroundColor = style.backgroundColor
  layer.style.boxShadow = style.boxShadow
  const removeInk = inkOverFill(group, from, to, start, target, duration)
  const clean = () => {
    layer.remove()
    if (moving.get(group)?.layer !== layer) return
    moving.delete(group)
    removeInk?.()
    to.classList.remove('ob-pivot')
    group.classList.remove('ob-track')
  }
  to.classList.add('ob-pivot')
  group.classList.add('ob-track')
  to.append(layer)
  const animation = playMotion(
    layer,
    'glide',
    [
      {
        transform:
          'translate(' +
          dx +
          'px,' +
          dy +
          'px) scale(' +
          start.width / target.width +
          ',' +
          start.height / target.height +
          ')',
      },
      { transform: 'none' },
    ],
    duration,
    { easing: slide, done: clean },
  )
  if (animation)
    moving.set(group, {
      layer,
      stop: () => {
        animation.cancel()
        clean()
      },
    })
}

function highlight(to: HTMLElement, dx: number, dy: number, duration: number) {
  const horizontal = Math.abs(dx) >= Math.abs(dy)
  const x = horizontal ? Math.sign(dx) * 4 : 0
  const y = horizontal ? 0 : Math.sign(dy) * 3
  const label = to.querySelector('svg,b') || to
  playMotion(
    label,
    'choice',
    [{ transform: 'translate(' + x + 'px,' + y + 'px) scale(.96)' }, { transform: 'none' }],
    Math.min(235, duration),
  )
  playMotion(
    to,
    'tint',
    [{ boxShadow: '0 0 0 0 currentColor' }, { boxShadow: '0 0 0 4px transparent' }],
    210,
  )
}

function reactToSelection(changes: MutationRecord[]) {
  if (!motionAllowed()) return
  const groups = new Map<HTMLElement, { before?: HTMLElement; after?: HTMLElement }>()
  for (const record of changes) {
    const item = record.target
    if (
      !(item instanceof HTMLButtonElement) ||
      !item.isConnected ||
      item.closest('[data-motion-local]') ||
      item.getAttribute(record.attributeName!) === record.oldValue
    )
      continue
    const group = item.parentElement
    if (!group) continue
    if (group.matches(selector)) {
      const pair = groups.get(group) || {}
      if (item.matches(chosen)) pair.after = item
      else if (record.oldValue === 'true' || record.oldValue === 'page') pair.before = item
      groups.set(group, pair)
    } else if (
      group.matches('.chips,.role-list,.role-options') &&
      !group.closest('.rent-page,.work-checks')
    ) {
      const checked = item.matches(chosen)
      const icon = item.querySelector('svg')
      if (icon) markSelection(icon)
      else playMotion(item, 'pick', [{ transform: 'scale(.95)' }, { transform: 'none' }], 170)
      if (checked)
        playMotion(
          item,
          'tint',
          [{ boxShadow: '0 0 0 0 currentColor' }, { boxShadow: '0 0 0 4px transparent' }],
          210,
        )
    }
  }
  for (const [group, { before, after }] of groups) {
    if (before && after && before !== after) glide(group, before, after)
    else if (after) markSelection(after.querySelector('svg'))
  }
}

// A Telegram WebView on Mac can suspend the document timeline but keep accepting
// input. In particular, a disclosure can stay at the first (42% opaque) CSS frame.
// Check only finite effects, and drive their time only if the native clock lags.
function bindWebViewClock(root: HTMLElement) {
  if (document.documentElement.dataset.mode !== 'telegram' || !document.getAnimations) return
  const active = new Map<Animation, { start: number; end: number }>()
  let timer = 0
  let dirty = false
  function tick() {
    timer = 0
    const now = performance.now()
    if (dirty) {
      dirty = false
      for (const effect of document.getAnimations()) {
        if (active.has(effect)) continue
        const end = Number(effect.effect?.getComputedTiming().endTime)
        if (end > 0 && Number.isFinite(end) && effect.playbackRate > 0) {
          active.set(effect, { start: now - Number(effect.currentTime), end })
        }
      }
    }
    for (const [effect, { start, end }] of active) {
      const age = now - start
      if (effect.playState === 'idle' || effect.playState === 'finished') {
        active.delete(effect)
      } else if (age >= end + 50 || reduced.matches || !appVisible()) {
        // Keep CSS fill modes (notably the outgoing mascot) and animationend.
        if (effect.playbackRate > 0) effect.finish()
        active.delete(effect)
      } else if (age - Number(effect.currentTime) > 28) {
        effect.currentTime = Math.min(end, age)
      }
    }
    if (active.size) timer = window.setTimeout(tick, 33)
  }
  function scan() {
    dirty = true
    if (!timer) timer = window.setTimeout(tick, 0)
  }
  // WebKit can also delay animationstart until the window returns to focus.
  const inserted = new MutationObserver(scan)
  inserted.observe(root, {
    subtree: true,
    childList: true,
    attributeFilter: ['open', 'class', 'data-time-first', 'aria-checked', ...states],
  })
  const signals = ['animationstart', 'transitionrun', 'change']
  for (const signal of signals) root.addEventListener(signal, scan, true)
  return () => {
    clearTimeout(timer)
    active.clear()
    inserted.disconnect()
    for (const signal of signals) root.removeEventListener(signal, scan, true)
  }
}

// Listen to committed state, including keyboard navigation. A rejected action
// that leaves aria-pressed unchanged must not make a tab look selected.
export function bindMotion(root: HTMLElement) {
  const unbindClock = bindWebViewClock(root)
  const watch = new MutationObserver(reactToSelection)
  let clearPending = () => {}
  // Switching between day and week replaces the whole plan. React mounts
  // both buttons already selected/unselected, so no aria mutation fires.
  function remember(e: Event) {
    clearPending()
    if (!motionAllowed() || !(e.target instanceof Element)) return
    const item = e.target.closest('button:enabled')
    const group = item?.parentElement
    if (!item || !group || item.matches(chosen) || item.closest('[data-motion-local]')) return
    const track = tracks.find((s) => group.matches(s))
    if (!track) return
    const options = Array.from(group.children)
    const from = options.findIndex((b) => b.matches(chosen))
    if (from < 0) return
    const to = options.indexOf(item)
    const label = group.getAttribute('aria-label')
    const title = (el: Element) => el.textContent?.trim().replace(/[\d–]+$/, '')
    const dest = title(item)
    const pending = moving.get(group)?.layer.getBoundingClientRect()
    const sameTrack = new MutationObserver(() => {
      if (group.isConnected) return
      for (const next of root.querySelectorAll<HTMLElement>(track)) {
        if (next.getAttribute('aria-label') !== label || next.children.length !== options.length) continue
        const a = next.children[from],
          b = next.children[to]
        if (
          a instanceof HTMLButtonElement &&
          b instanceof HTMLButtonElement &&
          title(b) === dest &&
          b.matches(chosen) &&
          !a.matches(chosen)
        ) {
          clearPending()
          glide(next, a, b, pending)
          break
        }
      }
    })
    sameTrack.observe(root, { childList: true, subtree: true })
    const timeout = window.setTimeout(() => clearPending(), 700)
    clearPending = () => {
      clearTimeout(timeout)
      sameTrack.disconnect()
      clearPending = () => {}
    }
  }
  const observe = () => {
    clearPending()
    watch.disconnect()
    if (motionAllowed()) {
      watch.observe(root, { subtree: true, attributeOldValue: true, attributeFilter: states })
    } else settle()
  }
  function changes(e: Event) {
    if (!motionAllowed() || !(e.target instanceof HTMLInputElement)) return
    if (e.target.matches('.tk-anon input')) {
      e.target.classList.add('ob-switched')
      return
    }
    if (
      e.target.matches(
        '.member-form input[type=radio], .radios input, .tk input[type=radio], .tk input[type=checkbox]:not(.tk-anon input), .check input[type=checkbox]:not(.tk-anon input)',
      ) &&
      !e.target.closest('[data-motion-local]')
    )
      markSelection(e.target)
  }
  observe()
  root.addEventListener('click', remember, true)
  root.addEventListener('change', changes)
  reduced.addEventListener('change', observe)
  const unsubscribe = watchActivity(observe)
  window.addEventListener('pagehide', settle)
  return () => {
    unbindClock?.()
    clearPending()
    watch.disconnect()
    root.removeEventListener('click', remember, true)
    root.removeEventListener('change', changes)
    reduced.removeEventListener('change', observe)
    unsubscribe()
    window.removeEventListener('pagehide', settle)
    settle()
  }
}
