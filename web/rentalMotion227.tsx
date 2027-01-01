import { Component, createRef, type ReactNode, useLayoutEffect, useRef } from 'react'
import type { Items } from './bookingTypes'
import { motionAllowed, playMotion } from './motion227'
import './rentalMotion227.css'

const studioEase = 'cubic-bezier(.34,0,.2,1)'
const choiceEase = 'cubic-bezier(.36,.09,.32,1)'
export function rentalEffect(
  node: Element | null,
  name: string,
  frames: Keyframe[],
  duration: number,
  easing?: string,
  done?: () => void,
) {
  return playMotion(node, 'rent-' + name, frames, duration, { easing, done })
}

const translate = (x: number) => ({ transform: 'translateX(' + x + 'px)' })
const appear = (y: number) => [
  { opacity: 0.42, transform: 'translateY(' + y + 'px)' },
  { opacity: 1, transform: 'none' },
]

export function useBasketMotion(page: string, items: Items) {
  const box = useRef<HTMLDivElement>(null)
  const prior = useRef({ page, items })
  useLayoutEffect(() => {
    const before = prior.current
    prior.current = { page, items }
    if (!box.current || before.page !== page || before.items === items || !motionAllowed()) return
    const keys = new Set([...Object.keys(before.items), ...Object.keys(items)])
    let delta = 0
    for (const key of keys) {
      const was = before.items[key] || 0
      const now = items[key] || 0
      if (now === was) continue
      delta += now - was
      if (was && now) continue
      for (const el of box.current.querySelectorAll('[data-quantity]')) {
        if (el.getAttribute('data-quantity') !== key) continue
        if (!now) {
          rentalEffect(el, 'restore', appear(-3), 185)
          continue
        }
        rentalEffect(el, 'step', [{ opacity: 0.6 }, { opacity: 1 }], 175)
        el.querySelectorAll('button > svg').forEach((sign, i) => {
          rentalEffect(sign, 'sign', [translate(i ? -7 : 7), translate(0)], 220)
        })
        rentalEffect(el.querySelector('input'), 'number', appear(6), 185)
      }
    }
    if (!delta) return
    const direction = Math.sign(delta)
    const group = box.current
    if (!Object.keys(before.items).length)
      rentalEffect(
        group.querySelector('.mobile-cart, .gear-product-main .gear-cart-link'),
        'dock',
        appear(7),
        185,
      )
    for (const icon of group.querySelectorAll('.gear-cart-link > svg:first-child'))
      rentalEffect(
        icon,
        'bag',
        [{ transform: 'rotate(' + direction * -12 + 'deg) scale(.9)' }, { transform: 'none' }],
        235,
      )
    for (const total of group.querySelectorAll('.rent-total'))
      rentalEffect(
        total,
        'total',
        [
          { opacity: 0.55, transform: 'translateY(' + direction * 5 + 'px) scale(.9)' },
          { opacity: 1, transform: 'scale(1.14)', offset: 0.52 },
          { transform: 'none' },
        ],
        230,
      )
  }, [page, items])
  return box
}

// An editable quantity must keep its DOM node, focus and selection through every change.
export function useQuantityMotion(amount: number) {
  const input = useRef<HTMLInputElement>(null)
  const previous = useRef(amount)
  useLayoutEffect(() => {
    const old = previous.current
    previous.current = amount
    if (old && old !== amount && input.current && document.activeElement !== input.current)
      rentalEffect(input.current, 'number', appear(6 * Math.sign(amount - old)), 185)
  }, [amount])
  return input
}

type CalendarProps = {
  first: string
  selected: string
  mode: 'studio' | 'week' | 'month'
  children: ReactNode
}
type Row = { start: string; x: number; copy: HTMLElement }

// Read positions before React changes the dates. A second click can reverse two moving
// rows from their current positions without losing the live buttons or keyboard focus.
export class CalendarViewport extends Component<CalendarProps> {
  private host = createRef<HTMLDivElement>()

  getSnapshotBeforeUpdate(previous: CalendarProps): Row[] | null {
    const host = this.host.current
    if (
      !host ||
      !motionAllowed() ||
      previous.mode !== this.props.mode ||
      previous.first === this.props.first ||
      !host.offsetWidth
    )
      return null
    const origin = host.getBoundingClientRect().left
    return Array.from(host.children, (node) => ({
      start: node.getAttribute('data-outgoing') || previous.first,
      x: node.getBoundingClientRect().left - origin,
      copy: node.cloneNode(true) as HTMLElement,
    }))
  }

  componentDidUpdate(previous: CalendarProps, _state: unknown, frames: Row[] | null) {
    const { first, mode, selected } = this.props
    const host = this.host.current
    const row = host?.firstElementChild as HTMLElement | null
    if (!row || !host) return
    if (previous.mode !== mode || first !== previous.first) {
      for (const prior of host.querySelectorAll('[data-outgoing]')) prior.remove()
      for (const effect of row.getAnimations?.() || []) if (effect.id === 'ob-rent-week-in') effect.cancel()
      row.querySelector('.rent-day-marker')?.remove()
    }
    if (!motionAllowed()) return
    if (frames?.length) {
      const studio = mode === 'studio'
      const width = row.offsetWidth
      const span = studio ? width * 1.05 : width + 7
      const direction = first > previous.first ? 1 : -1
      const start = frames.find((entry) => entry.start === first)?.x ?? frames[0].x + direction * span
      const duration = studio
        ? 520
        : Math.max(140, Math.round(480 * Math.sqrt(Math.min(1, Math.abs(start / span)))))
      const easing = studio ? studioEase : choiceEase
      for (const { copy, start: date, x } of frames) {
        if (date === first) continue
        const end = date > first ? span : -span
        if (Math.abs(x) >= width && end * x > 0) continue
        copy.inert = true
        copy.setAttribute('aria-hidden', 'true')
        copy.dataset.outgoing = date
        copy.querySelector('.rent-day-marker')?.remove()
        // The leaving strip is decoration, never a second selectable date or test target.
        for (const button of copy.querySelectorAll('button')) {
          button.removeAttribute('data-day')
          button.removeAttribute('data-studio-day')
          button.removeAttribute('aria-label')
          button.tabIndex = -1
        }
        host.append(copy)
        rentalEffect(copy, 'week-out', [translate(x), translate(end)], duration, easing, () =>
          copy.remove(),
        )
      }
      rentalEffect(row, 'week-in', [translate(start), translate(0)], duration, easing)
    } else if (previous.selected !== selected && previous.first === first) {
      const day = row.querySelector<HTMLElement>(
        '[data-studio-day="' + selected + '"], [data-day="' + selected + '"]',
      )
      if (!day) return
      if (mode === 'studio') {
        const old = row.querySelector<HTMLElement>('[data-studio-day="' + previous.selected + '"]')
        if (!old) return
        const marker = row.querySelector<HTMLElement>('.rent-day-marker') || document.createElement('span')
        const start =
          (marker.parentElement ? marker : old).getBoundingClientRect().left -
          day.getBoundingClientRect().left
        marker.className = 'rent-day-marker'
        marker.setAttribute('aria-hidden', 'true')
        marker.style.left = day.offsetLeft + 'px'
        marker.style.width = day.offsetWidth + 'px'
        row.append(marker)
        rentalEffect(
          marker,
          'day-marker',
          [translate(start), { ...translate(0), opacity: 0 }],
          420,
          studioEase,
          () => {
            if (!marker.getAnimations?.().length) marker.remove()
          },
        )
      } else {
        rentalEffect(
          day,
          'day',
          [
            { transform: 'scale(.94)', opacity: 0.68 },
            { transform: 'none', opacity: 1 },
          ],
          160,
        )
      }
    }
  }

  render() {
    return (
      <div ref={this.host} className="rent-calendar-frame">
        {this.props.children}
      </div>
    )
  }
}
