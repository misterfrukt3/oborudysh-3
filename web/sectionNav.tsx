import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronDown, ChevronUp } from 'lucide-react'
import './sectionNav.css'

/** На телефоне помещаем разделы в одну строку с возможностью раскрыть весь список. */
export function SectionNav({
  label,
  active,
  onSelect,
  options,
  className,
  innerClass = '',
  toggleLabel = 'разделы',
}: {
  label: string
  active: string
  onSelect: (key: string) => void
  options: { key: string; title: ReactNode }[]
  className: string
  innerClass?: string
  toggleLabel?: string
}) {
  const [expanded, expand] = useState(false)
  const id = useId()
  const rail = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const row = rail.current
    if (!row || expanded) return
    const fade = 22
    // У выбранного пункта и кнопки в фокусе не затемняем видимые края.
    const edges = () => {
      const end = row.scrollWidth - row.clientWidth - row.scrollLeft
      let left = row.scrollLeft > 1 ? fade : 0
      let right = end > 1 ? fade : 0
      if (left || right) {
        const box = row.getBoundingClientRect()
        for (const button of row.querySelectorAll('button[aria-pressed="true"], button:focus')) {
          const item = button.getBoundingClientRect()
          if (item.left >= box.left - 1 && item.right <= box.right + 1) {
            left = Math.min(left, Math.max(0, item.left - box.left))
            right = Math.min(right, Math.max(0, box.right - item.right))
          }
        }
      }
      row.style.setProperty('--fade-left', left + 'px')
      row.style.setProperty('--fade-right', right + 'px')
    }
    // При входе по ссылке или сворачивании списка возвращаем выбранную кнопку в поле зрения.
    const align = () => {
      const current = row.querySelector<HTMLButtonElement>('[aria-pressed="true"]')
      if (current && row.scrollWidth > row.clientWidth) {
        const item = current.getBoundingClientRect()
        const box = row.getBoundingClientRect()
        if (item.left < box.left + fade || item.right > box.right - fade)
          row.scrollLeft += item.left - box.left + (item.width - box.width) / 2
      }
      edges()
    }
    align()
    const observer = new ResizeObserver(align)
    observer.observe(row)
    row.addEventListener('scroll', edges, { passive: true })
    row.addEventListener('focusin', edges)
    row.addEventListener('focusout', edges)
    return () => {
      observer.disconnect()
      row.removeEventListener('scroll', edges)
      row.removeEventListener('focusin', edges)
      row.removeEventListener('focusout', edges)
    }
  }, [active, expanded])
  return (
    <div className={'section-nav-227 ' + className} role="group" aria-label={label}>
      <div id={id} className={'section-options ' + innerClass} ref={rail} data-expanded={expanded}>
        {options.map(({ key, title }) => (
          <button
            type="button"
            key={key}
            aria-pressed={active === key}
            onClick={() => {
              expand(false)
              onSelect(key)
            }}
          >
            {title}
          </button>
        ))}
      </div>
      <button
        type="button"
        className="section-toggle"
        aria-label={expanded ? 'Свернуть ' + toggleLabel : 'Показать все ' + toggleLabel}
        aria-expanded={expanded}
        aria-controls={id}
        onClick={() => expand(!expanded)}
      >
        {expanded ? <ChevronUp size={19} /> : <ChevronDown size={19} />}
      </button>
    </div>
  )
}
