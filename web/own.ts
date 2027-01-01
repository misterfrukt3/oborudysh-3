import type { Items } from './bookingTypes'

// Old drafts stored only the accessory type. Resolve that choice before an
// edit replaces the camera or adds another one, never against the next basket.
export function cameraMarks(own: string[] | undefined, cameras: { id: number }[]) {
  const marks = new Set<string>()
  for (const mark of own || []) {
    if (mark === 'lens' || mark === 'battery') {
      if (cameras.length === 1) marks.add(mark + ':' + cameras[0].id)
    } else marks.add(mark)
  }
  return marks
}

export function retainedMarks(
  own: string[] | undefined,
  previous: Items,
  items: Items,
  models: { id: number; kind: string }[],
) {
  const cameras = models.filter((m) => m.kind === 'camera' && previous[m.id])
  return [...cameraMarks(own, cameras)].filter((mark) => {
    const id = mark.split(':')[1]
    return previous[id] && items[id]
  })
}

export function accessoryLabel(mark: string, models: Record<string, string>) {
  const [type, id] = mark.split(':')
  const name = type === 'lens' ? 'Свой объектив' : 'Свой аккумулятор'
  return id ? name + ' для ' + (models[id] || 'камеры №' + id) : name
}
