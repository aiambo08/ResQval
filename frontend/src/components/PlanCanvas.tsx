import {
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import {
  fillRatio,
  type Plan,
  type PlanZone,
  polygonPath,
  type Projection,
  projection,
  shortName,
  type ViewMode,
  type XY,
} from '../lib/plan'

const KIND_FILL: Record<string, string> = {
  pista: '#18303a',
  escenario: '#18303a',
  publico: '#1b2a3d',
  grada: '#1e293b',
  paso: '#141d2e',
  acceso: '#26364d',
}
const DEFAULT_FILL = '#1b2638'

export interface PlanPoint {
  x: number
  y: number
  level: number
  zone: PlanZone
  /** Posición del puntero dentro del lienzo, en píxeles. */
  left: number
  top: number
}

export interface Overlay {
  p: Projection
  /** Unidades del dibujo por píxel: `scale(u)` mantiene el tamaño de los iconos al ampliar. */
  u: number
}

/** Lienzo del plano: dibuja zonas, permite ampliar, mover (2D) o girar (3D) y elegir un punto. */
export function PlanCanvas({
  plan,
  mode,
  level,
  under,
  over,
  zoneStroke,
  onPick,
  onHover,
  picking = false,
}: {
  plan: Plan
  mode: ViewMode
  level: number
  /** Capa entre el relleno y el contorno de las zonas (mapa de calor). */
  under?: (o: Overlay, level: number) => ReactNode
  /** Capa superior (marcadores). */
  over?: (o: Overlay) => ReactNode
  zoneStroke?: (zone: PlanZone) => { color: string; dash?: string } | null
  onPick?: (point: PlanPoint) => void
  onHover?: (point: PlanPoint | null) => void
  picking?: boolean
}) {
  const host = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: 800, height: 500 })
  const [yaw, setYaw] = useState(0.5)
  const [camera, setCamera] = useState({ zoom: 1, dx: 0, dy: 0 })
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null)

  useEffect(() => {
    const element = host.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect
      if (width > 0 && height > 0) setSize({ width, height })
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const p = useMemo(() => projection(plan, mode, yaw), [plan, mode, yaw])
  const [bx, by, bw, bh] = p.box
  const u = Math.max(bw / size.width, bh / size.height) / camera.zoom
  const width = size.width * u
  const height = size.height * u
  const left = bx + bw / 2 - width / 2 + camera.dx
  const top = by + bh / 2 - height / 2 + camera.dy

  const zoomBy = useCallback((factor: number) => {
    setCamera((c) => ({ ...c, zoom: Math.min(12, Math.max(0.8, c.zoom * factor)) }))
  }, [])

  useEffect(() => {
    const element = host.current
    if (!element) return
    // React registra `wheel` como pasivo; aquí hay que evitar el desplazamiento de la página.
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      zoomBy(Math.exp(-event.deltaY * 0.0015))
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [zoomBy])

  function locate(event: ReactPointerEvent, zone: PlanZone): PlanPoint {
    const rect = host.current!.getBoundingClientRect()
    const px = event.clientX - rect.left
    const py = event.clientY - rect.top
    const [x, y] = p.invert(left + px * u, top + py * u, zone.level)
    return { x, y, level: zone.level, zone, left: px, top: py }
  }

  function onPointerDown(event: ReactPointerEvent) {
    drag.current = { x: event.clientX, y: event.clientY, moved: false }
  }

  function onPointerMove(event: ReactPointerEvent) {
    const start = drag.current
    if (!start || event.buttons === 0) return
    const mx = event.clientX - start.x
    const my = event.clientY - start.y
    if (!start.moved && Math.hypot(mx, my) < 5) return
    if (!start.moved) host.current?.setPointerCapture(event.pointerId)
    drag.current = { x: event.clientX, y: event.clientY, moved: true }
    onHover?.(null)
    if (mode === '3d' && !event.shiftKey) setYaw((a) => a + mx * 0.008)
    else setCamera((c) => ({ ...c, dx: c.dx - mx * u, dy: c.dy - my * u }))
  }

  function onZoneUp(event: ReactPointerEvent, zone: PlanZone) {
    if (drag.current && !drag.current.moved) onPick?.(locate(event, zone))
  }

  const levels = mode === '2d' ? [level] : plan.levels.map((l) => l.id)
  const shapes = useMemo(() => {
    const byLevel = new Map<number, { zones: [PlanZone, string][]; decor: [string, string][] }>()
    for (const l of plan.levels) {
      byLevel.set(l.id, {
        // Las zonas pequeñas van encima: están dentro de otras (un puesto médico en un pasillo).
        zones: plan.zones
          .filter((z) => z.level === l.id)
          .sort((a, b) => extent(b.polygon) - extent(a.polygon))
          .map((z) => [z, polygonPath(p, z.polygon, z.level)]),
        decor: plan.decor
          .filter((d) => d.level === l.id)
          .map((d) => [d.kind, polygonPath(p, d.polygon, d.level)]),
      })
    }
    return byLevel
  }, [plan, p])

  return (
    <div
      ref={host}
      className={`relative h-full min-h-64 w-full touch-none overflow-hidden select-none ${picking ? 'cursor-crosshair' : mode === '3d' ? 'cursor-grab' : ''}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerLeave={() => onHover?.(null)}
    >
      <svg
        viewBox={`${left} ${top} ${width} ${height}`}
        className="absolute inset-0 size-full"
        role="group"
        aria-label={`Plano de ${plan.name}`}
      >
        {levels.map((l) => {
          const shape = shapes.get(l)
          if (!shape) return null
          return (
            <g key={l} opacity={mode === '3d' && l !== level ? 0.8 : 1}>
              {shape.decor.map(([kind, d], i) => (
                <path
                  key={i}
                  d={d}
                  fill={kind === 'escenario' ? '#475569' : '#0b1220'}
                  stroke="#475569"
                  strokeWidth={1.5 * u}
                />
              ))}
              {shape.zones.map(([zone, d]) => (
                <path
                  key={zone.id}
                  d={d}
                  fill={KIND_FILL[zone.kind] ?? DEFAULT_FILL}
                  onPointerUp={(e) => onZoneUp(e, zone)}
                  onPointerMove={(e) => {
                    if (e.buttons === 0) onHover?.(locate(e, zone))
                  }}
                />
              ))}
              <g pointerEvents="none">
                {under?.({ p, u }, l)}
                {shape.zones.map(([zone, d]) => (
                  <path key={zone.id} d={d} fill="none" stroke="#3b4a61" strokeWidth={0.8 * u} />
                ))}
                {shape.zones.map(([zone, d]) => {
                  const stroke = zoneStroke?.(zone)
                  return stroke ? (
                    <path
                      key={zone.id}
                      d={d}
                      fill="none"
                      stroke={stroke.color}
                      strokeWidth={2.5 * u}
                      strokeDasharray={stroke.dash
                        ?.split(' ')
                        .map((n) => Number(n) * u)
                        .join(' ')}
                    />
                  ) : null
                })}
                {shape.zones.map(([zone]) => (
                  <ZoneLabel key={zone.id} zone={zone} p={p} u={u} />
                ))}
                {mode === '3d' ? (
                  <LevelLabel plan={plan} level={l} x={left} p={p} u={u} />
                ) : null}
              </g>
            </g>
          )
        })}
        {over?.({ p, u })}
      </svg>
      <div className="absolute right-2 bottom-2 flex flex-col gap-1">
        {(
          [
            ['+', 'Ampliar', () => zoomBy(1.4)],
            ['−', 'Reducir', () => zoomBy(1 / 1.4)],
            [
              '⤢',
              'Ver todo',
              () => {
                setCamera({ zoom: 1, dx: 0, dy: 0 })
                setYaw(0.5)
              },
            ],
          ] as const
        ).map(([text, label, action]) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            title={label}
            onPointerDown={(e) => e.stopPropagation()}
            onClick={action}
            className="grid size-7 place-items-center rounded bg-slate-800/90 text-sm text-slate-200 ring-1 ring-slate-700 hover:bg-slate-700"
          >
            {text}
          </button>
        ))}
      </div>
    </div>
  )
}

function extent(polygon: XY[]): number {
  const xs = polygon.map((q) => q[0])
  const ys = polygon.map((q) => q[1])
  return (Math.max(...xs) - Math.min(...xs)) * (Math.max(...ys) - Math.min(...ys))
}

/** Nombre de la zona, solo si cabe a la escala actual. */
function ZoneLabel({ zone, p, u }: { zone: PlanZone; p: Projection; u: number }) {
  const text = shortName(zone.name)
  const box = zone.polygon.map(([x, y]) => p.point(x, y, zone.level))
  const w = (Math.max(...box.map((q) => q[0])) - Math.min(...box.map((q) => q[0]))) / u
  const h = (Math.max(...box.map((q) => q[1])) - Math.min(...box.map((q) => q[1]))) / u
  // En una zona curva (un pasillo en anillo) la caja engaña: cabe menos de lo que parece.
  const fill = fillRatio(box)
  if (w * (fill < 0.45 ? fill : 1) < text.length * 6 + 4 || h < 13) return null
  const [x, y] = p.point(zone.anchor[0], zone.anchor[1], zone.level)
  return (
    <text
      transform={`translate(${x} ${y}) scale(${u})`}
      textAnchor="middle"
      dominantBaseline="central"
      fontSize={11}
      fill="#cbd5e1"
      stroke="#0b1220"
      strokeWidth={3}
      paintOrder="stroke"
    >
      {text}
    </text>
  )
}

function LevelLabel({
  plan,
  level,
  x,
  p,
  u,
}: {
  plan: Plan
  level: number
  x: number
  p: Projection
  u: number
}) {
  const [x0, y0, x1, y1] = plan.bounds
  const [, y] = p.point((x0 + x1) / 2, (y0 + y1) / 2, level)
  return (
    <text
      transform={`translate(${x + 10 * u} ${y}) scale(${u})`}
      fontSize={12}
      fontWeight={600}
      fill="#e2e8f0"
      stroke="#0b1220"
      strokeWidth={3}
      paintOrder="stroke"
    >
      {plan.levels.find((l) => l.id === level)?.name}
    </text>
  )
}
