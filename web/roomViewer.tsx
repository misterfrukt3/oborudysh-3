import { useEffect, useRef, useState } from 'react'
import { Minus, Plus } from 'lucide-react'
import type { Room } from './bookingTypes'

// The two project exports are flat, indexed triangle meshes in world coordinates.
// Read only that subset of GLB. No external resources, scene scripts or textures.
type Layout = {
  nodes: {
    mesh: number
    matrix?: number[]
    rotation?: number[]
    translation?: number[]
    scale?: number[]
  }[]
  meshes: {
    primitives: { mode?: number; attributes: { POSITION: number }; indices: number; material: number }[]
  }[]
  accessors: {
    bufferView: number
    byteOffset?: number
    componentType: number
    type: string
    count: number
  }[]
  bufferViews: { buffer: number; byteOffset?: number; byteLength: number; byteStride?: number }[]
  materials: { pbrMetallicRoughness: { baseColorFactor: number[] } }[]
}

function unpack(buffer: ArrayBuffer) {
  const header = new DataView(buffer)
  const word = (offset: number) => header.getUint32(offset, true)
  const byteStart = 28 + word(12)
  if (
    word(0) !== 0x46546c67 ||
    word(4) !== 2 ||
    word(8) !== buffer.byteLength ||
    word(16) !== 0x4e4f534a ||
    word(byteStart - 4) !== 0x004e4942 ||
    byteStart + word(byteStart - 8) !== buffer.byteLength
  )
    throw Error('Unsupported GLB')
  const doc: Layout = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, word(12))))
  const range = (id: number, positions: boolean) => {
    const a = doc.accessors[id],
      v = doc.bufferViews[a.bufferView]
    const count = a.count * (positions ? 3 : 1)
    if (
      v.buffer !== 0 ||
      v.byteStride ||
      a.componentType !== (positions ? 5126 : 5125) ||
      a.type !== (positions ? 'VEC3' : 'SCALAR') ||
      count * 4 + (a.byteOffset ?? 0) > v.byteLength
    )
      throw Error('Unsupported accessor')
    return { start: byteStart + (v.byteOffset ?? 0) + (a.byteOffset ?? 0), count }
  }
  const parts = doc.nodes.flatMap((node) => {
    if (node.matrix || node.rotation || node.translation || node.scale) throw Error('Unsupported transform')
    return doc.meshes[node.mesh].primitives.map((p) => {
      if ((p.mode ?? 4) !== 4) throw Error('Unsupported primitive')
      const xyz = range(p.attributes.POSITION, true)
      const idx = range(p.indices, false)
      return {
        positions: new Float32Array(buffer, xyz.start, xyz.count),
        indices: new Uint32Array(buffer, idx.start, idx.count),
        paint: doc.materials[p.material].pbrMetallicRoughness.baseColorFactor,
      }
    })
  })
  // Pack XYZ and RGBA8 together for one draw call, without indexed mesh duplication.
  const length = parts.reduce((n, p) => n + p.positions.length / 3, 0)
  const data = new ArrayBuffer(length * 16)
  const vertices = new Float32Array(data),
    colors = new Uint8Array(data)
  const indices = new Uint32Array(parts.reduce((n, p) => n + p.indices.length, 0))
  const low = [Infinity, Infinity, Infinity],
    high = [-Infinity, -Infinity, -Infinity]
  let base = 0,
    offset = 0
  for (const part of parts) {
    const rgba = part.paint.map((v) => Math.round(v * 255))
    for (let i = 0; i < part.positions.length; i += 3) {
      const index = base + i / 3
      for (let k = 0; k < 3; k++) {
        const point = part.positions[i + k]
        vertices[index * 4 + k] = point
        low[k] = Math.min(low[k], point)
        high[k] = Math.max(high[k], point)
      }
      colors.set(rgba, index * 16 + 12)
    }
    for (const n of part.indices) {
      if (n >= part.positions.length / 3) throw Error('Invalid index')
      indices[offset++] = base + n
    }
    base += part.positions.length / 3
  }
  const center = low.map((v, i) => (v + high[i]) / 2)
  const size = high.map((v, i) => v - low[i])
  if (!indices.length || size.some((v) => !Number.isFinite(v) || v <= 0)) throw Error('Empty model')
  return { data, indices, center, size }
}

type Pose = { yaw: number; pitch: number; scale: number; left: number; top: number }
const initial = (room: Room): Pose => ({
  yaw: room === '626' ? 0.77 : -0.61,
  pitch: room === '626' ? 0.68 : 0.55,
  scale: 1,
  left: 0,
  top: 0,
})
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

function createScene(gl: WebGL2RenderingContext, buffer: ArrayBuffer) {
  const model = unpack(buffer)
  const program = gl.createProgram()
  if (!program) throw Error('WebGL program')
  function attach(type: number, source: string) {
    const shader = gl.createShader(type)
    if (!shader) throw Error('WebGL shader')
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    const valid = gl.getShaderParameter(shader, gl.COMPILE_STATUS)
    if (valid) gl.attachShader(program!, shader)
    gl.deleteShader(shader)
    if (!valid) throw Error('WebGL shader compilation')
  }
  attach(
    gl.VERTEX_SHADER,
    `#version 300 es
    layout(location=0) in vec3 position;
    layout(location=1) in vec4 color;
    uniform mat3 view;
    uniform vec3 target;
    uniform vec2 shift;
    out vec3 local;
    flat out vec3 albedo;
    void main() {
      local = position - target;
      albedo = pow(color.rgb,vec3(1.0/2.2));
      gl_Position = vec4(view * local + vec3(shift, 0.), 1.);
    }`,
  )
  attach(
    gl.FRAGMENT_SHADER,
    `#version 300 es
    precision highp float;
    in vec3 local;
    flat in vec3 albedo;
    out vec4 pixel;
    void main() {
      vec3 normal = normalize(cross(dFdx(local),dFdy(local)));
      float sunlight = max(0.,dot(normal,normalize(vec3(-0.65,1.0,0.52))));
      float bounce = 0.06 * normal.y;
      pixel = vec4(albedo * (0.75 + 0.29 * sunlight + bounce), 1.);
    }`,
  )
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error('WebGL link')
  gl.useProgram(program)
  const positions = gl.createBuffer(),
    triangles = gl.createBuffer()
  if (!positions || !triangles) throw Error('WebGL buffer')
  gl.bindBuffer(gl.ARRAY_BUFFER, positions)
  gl.bufferData(gl.ARRAY_BUFFER, model.data, gl.STATIC_DRAW)
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, triangles)
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, model.indices, gl.STATIC_DRAW)
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 16, 0)
  gl.vertexAttribPointer(1, 4, gl.UNSIGNED_BYTE, true, 16, 12)
  gl.enableVertexAttribArray(0)
  gl.enableVertexAttribArray(1)
  gl.enable(gl.DEPTH_TEST)
  const matrix = gl.getUniformLocation(program, 'view'),
    shift = gl.getUniformLocation(program, 'shift')
  gl.uniform3fv(gl.getUniformLocation(program, 'target'), model.center)
  const [width, height, depth] = model.size
  const diameter = Math.hypot(width, depth)
  const near = 1 / Math.hypot(diameter, height)
  const view = new Float32Array(9)
  const count = model.indices.length
  if (gl.getError() !== gl.NO_ERROR) throw Error('WebGL upload')
  return {
    render(canvas: HTMLCanvasElement, pose: Pose) {
      const w = canvas.clientWidth,
        h = canvas.clientHeight
      if (!w || !h) return
      const dpi = Math.min(window.devicePixelRatio || 1, 2)
      if (canvas.width !== Math.round(w * dpi)) canvas.width = Math.round(w * dpi)
      if (canvas.height !== Math.round(h * dpi)) canvas.height = Math.round(h * dpi)
      const a = Math.sin(pose.yaw),
        b = Math.cos(pose.yaw),
        s = Math.sin(pose.pitch),
        c = Math.cos(pose.pitch)
      const fit = 1.88 * pose.scale * Math.min(w / diameter, h / (diameter * s + height * c))
      const x = fit / w,
        y = fit / h
      view.set([b * x, -a * s * y, -a * c * near, 0, c * y, -s * near, -a * x, -b * s * y, -b * c * near])
      gl.viewport(0, 0, canvas.width, canvas.height)
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
      gl.uniformMatrix3fv(matrix, false, view)
      gl.uniform2f(shift, (2 * pose.left) / w, (-2 * pose.top) / h)
      gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_INT, 0)
    },
    release() {
      gl.deleteBuffer(positions)
      gl.deleteBuffer(triangles)
      gl.deleteProgram(program)
    },
  }
}

type ViewControls = { reset: () => void; zoom: (factor: number) => void }
type Point = { clientX: number; clientY: number }

function controls(canvas: HTMLCanvasElement, room: Room, scene: ReturnType<typeof createScene>) {
  let pose = initial(room),
    frame = 0
  const fingers = new Map<number, Point>()
  const redraw = () => {
    if (frame) return
    frame = requestAnimationFrame(() => {
      frame = 0
      pose.pitch = clamp(pose.pitch, 0.08, Math.PI / 2)
      const reach = Math.max(0, pose.scale - 1) / 2
      const x = reach * canvas.clientWidth,
        y = reach * canvas.clientHeight
      pose.left = clamp(pose.left, -x, x)
      pose.top = clamp(pose.top, -y, y)
      scene.render(canvas, pose)
    })
  }
  const zoom = (factor: number, point?: Point) => {
    const rect = canvas.getBoundingClientRect()
    const previous = pose.scale
    pose.scale = clamp(previous * factor, 0.7, 5)
    const ratio = pose.scale / previous
    const x = point ? point.clientX - rect.left - rect.width / 2 : 0
    const y = point ? point.clientY - rect.top - rect.height / 2 : 0
    pose.left = pose.left * ratio + x * (1 - ratio)
    pose.top = pose.top * ratio + y * (1 - ratio)
    redraw()
  }
  const reset = () => {
    pose = initial(room)
    redraw()
  }
  const wheel = (e: WheelEvent) => {
    e.preventDefault()
    zoom(Math.exp(-e.deltaY * (e.deltaMode === 0 ? 0.002 : 0.04)), e)
  }
  const key = (e: KeyboardEvent) => {
    switch (e.key) {
      case 'ArrowLeft':
        pose.yaw += 0.14
        break
      case 'ArrowRight':
        pose.yaw -= 0.14
        break
      case 'ArrowUp':
        pose.pitch += 0.1
        break
      case 'ArrowDown':
        pose.pitch -= 0.1
        break
      case '-':
        zoom(0.8)
        break
      case '=':
      case '+':
        zoom(1.25)
        break
      case 'Home':
        reset()
        break
      default:
        return
    }
    e.preventDefault()
    e.stopPropagation()
    redraw()
  }
  const down = (e: PointerEvent) => {
    if (e.button !== 0 || fingers.size === 2) return
    canvas.setPointerCapture(e.pointerId)
    fingers.set(e.pointerId, e)
  }
  const move = (e: PointerEvent) => {
    const last = fingers.get(e.pointerId)
    if (!last) return
    const dx = e.clientX - last.clientX,
      dy = e.clientY - last.clientY
    const other = [...fingers.values()].find((p) => p !== last)
    fingers.set(e.pointerId, e)
    if (other) {
      const distance = (p: Point) =>
        Math.max(1, Math.hypot(p.clientX - other.clientX, p.clientY - other.clientY))
      pose.left += dx / 2
      pose.top += dy / 2
      zoom(distance(e) / distance(last), {
        clientX: (e.clientX + other.clientX) / 2,
        clientY: (e.clientY + other.clientY) / 2,
      })
    } else if (e.shiftKey) {
      pose.left += dx
      pose.top += dy
    } else {
      pose.yaw -= dx * 0.012
      pose.pitch += dy * 0.009
    }
    redraw()
  }
  const lift = (e: PointerEvent) => fingers.delete(e.pointerId)
  const size = new ResizeObserver(redraw)
  size.observe(canvas)
  canvas.addEventListener('keydown', key)
  canvas.addEventListener('wheel', wheel, { passive: false })
  canvas.addEventListener('pointerdown', down)
  canvas.addEventListener('pointermove', move)
  canvas.addEventListener('pointerup', lift)
  canvas.addEventListener('pointercancel', lift)
  canvas.addEventListener('lostpointercapture', lift)
  scene.render(canvas, pose)
  return {
    zoom,
    reset,
    release() {
      size.disconnect()
      cancelAnimationFrame(frame)
      fingers.clear()
      canvas.removeEventListener('keydown', key)
      canvas.removeEventListener('wheel', wheel)
      canvas.removeEventListener('pointerdown', down)
      canvas.removeEventListener('pointermove', move)
      canvas.removeEventListener('pointerup', lift)
      canvas.removeEventListener('pointercancel', lift)
      canvas.removeEventListener('lostpointercapture', lift)
    },
  }
}

const hints = {
  loading: 'Загружаем модель студии…',
  ready: 'Вращай модель пальцем или мышью. Меняй масштаб двумя пальцами или колёсиком мыши.',
  unavailable: 'Показано изображение студии. Для вращения нужен WebGL 2.',
  error: 'Не удалось загрузить 3D-модель. Можно посмотреть изображение студии.',
}
export default function RoomViewer({ room, poster }: { room: Room; poster: string }) {
  const element = useRef<HTMLCanvasElement>(null)
  const actions = useRef<ViewControls | null>(null)
  const [status, setStatus] = useState<keyof typeof hints>('loading')
  useEffect(() => {
    const canvas = element.current
    if (!canvas) return
    const controller = new AbortController()
    const { signal } = controller
    let gl: WebGL2RenderingContext | null = null
    let scene: ReturnType<typeof createScene> | undefined
    let input: ReturnType<typeof controls> | undefined
    function release() {
      actions.current = null
      input?.release()
      scene?.release()
      input = undefined
      scene = undefined
      if (gl && !gl.isContextLost()) gl.getExtension('WEBGL_lose_context')?.loseContext()
      gl = null
    }
    function lost() {
      if (signal.aborted) return
      controller.abort()
      release()
      setStatus('unavailable')
    }
    async function open(canvas: HTMLCanvasElement) {
      setStatus('loading')
      try {
        gl = canvas.getContext('webgl2', { alpha: true, antialias: true, powerPreference: 'low-power' })
        if (!gl) {
          setStatus('unavailable')
          return
        }
        canvas.addEventListener('webglcontextlost', lost)
        const response = await fetch('/art/studio-' + room + '.glb', { signal, mode: 'same-origin' })
        if (!response.ok) throw Error('Missing model')
        const bytes = await response.arrayBuffer()
        if (signal.aborted) return
        scene = createScene(gl, bytes)
        input = controls(canvas, room, scene)
        actions.current = input
        setStatus('ready')
      } catch {
        if (signal.aborted) return
        canvas.removeEventListener('webglcontextlost', lost)
        release()
        setStatus('error')
      }
    }
    void open(canvas)
    return () => {
      controller.abort()
      canvas.removeEventListener('webglcontextlost', lost)
      release()
    }
  }, [room])
  const ready = status === 'ready'
  return (
    <div className="studio-viewer" data-view={status}>
      <div className="studio-stage">
        {!ready && <img src={poster} alt={'Планировка студии ' + room} />}
        <canvas
          ref={element}
          tabIndex={ready ? 0 : -1}
          aria-hidden={!ready}
          aria-label={
            'Студия ' + room + '. Поворот стрелками, масштаб клавишами плюс и минус, сброс клавишей Home.'
          }
        />
      </div>
      {ready && (
        <div className="studio-tools">
          <button type="button" aria-label="Отдалить" onClick={() => actions.current?.zoom(0.8)}>
            <Minus />
          </button>
          <button type="button" onClick={() => actions.current?.reset()}>
            Сбросить
          </button>
          <button type="button" aria-label="Приблизить" onClick={() => actions.current?.zoom(1.25)}>
            <Plus />
          </button>
        </div>
      )}
      <small role="status">{hints[status]}</small>
    </div>
  )
}
