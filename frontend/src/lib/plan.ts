/** Geometría de presentación del plano: proyección 2D/3D, trazados y escala de color. */
import type { Venue } from '../api/types'

export type XY = readonly [number, number]
export type ViewMode = '2d' | '3d'

export interface PlanZone {
  id: string
  name: string
  kind: string
  level: number
  polygon: XY[]
  anchor: XY
  capacity: number | null
}

export interface Plan {
  name: string
  zones: PlanZone[]
  byId: Map<string, PlanZone>
  levels: { id: number; name: string }[]
  decor: { kind: string; level: number; polygon: XY[] }[]
  bounds: [number, number, number, number]
  densityLimits: [number, number, number]
  approximate: boolean
  attribution: string
  georeferenced: boolean
  connected: boolean
}

/** Convierte el recinto de la API en un plano, o null si no tiene ninguna zona dibujada. */
export function toPlan(venue: Venue): Plan | null {
  const zones: PlanZone[] = []
  for (const z of venue.zones) {
    if (!z.polygon) continue
    zones.push({
      id: z.id,
      name: z.name,
      kind: z.kind ?? 'general',
      level: z.level ?? 0,
      polygon: z.polygon as XY[],
      anchor: (venue.anchors?.[z.id] ?? z.polygon[0]) as XY,
      capacity: z.capacity ?? null,
    })
  }
  if (zones.length === 0) return null
  const decor = (venue.decor ?? []).map((d) => ({
    kind: d.kind ?? 'edificio',
    level: d.level ?? 0,
    polygon: d.polygon as XY[],
  }))
  const points = [...zones, ...decor].flatMap((s) => s.polygon)
  const used = new Set(zones.map((z) => z.level))
  const levels = (venue.levels ?? []).filter((l) => used.has(l.id))
  return {
    name: venue.name,
    zones,
    byId: new Map(zones.map((z) => [z.id, z])),
    levels,
    decor,
    bounds: [
      Math.min(...points.map((p) => p[0])),
      Math.min(...points.map((p) => p[1])),
      Math.max(...points.map((p) => p[0])),
      Math.max(...points.map((p) => p[1])),
    ],
    densityLimits: (venue.density_limits ?? [2, 4, 5]) as [number, number, number],
    approximate: venue.approximate ?? false,
    attribution: venue.attribution ?? '',
    georeferenced: venue.georef != null,
    connected: levels.length < 2 || (venue.links ?? []).length > 0,
  }
}

export interface Projection {
  mode: ViewMode
  /** Metros del recinto → unidades del dibujo (y hacia abajo). */
  point: (x: number, y: number, level: number) => XY
  /** Inversa, conocida la planta. */
  invert: (sx: number, sy: number, level: number) => XY
  /** Caja del dibujo completo: x, y, ancho, alto. */
  box: [number, number, number, number]
}

const TILT = 0.5

/**
 * 2D: vista cenital de una planta. 3D: axonometría «despiezada», con las plantas separadas en
 * vertical. Es una transformación lineal: no necesita WebGL ni cuesta más que el 2D.
 */
export function projection(plan: Plan, mode: ViewMode, yaw = 0): Projection {
  const [x0, y0, x1, y1] = plan.bounds
  const cx = (x0 + x1) / 2
  const cy = (y0 + y1) / 2
  const flat = mode === '2d'
  const cos = flat ? 1 : Math.cos(yaw)
  const sin = flat ? 0 : Math.sin(yaw)
  const tilt = flat ? 1 : TILT
  const size = Math.hypot(x1 - x0, y1 - y0)
  const gap = flat ? 0 : size * 0.38
  const order = new Map(plan.levels.map((l, i) => [l.id, i]))
  const lift = (level: number) => (order.get(level) ?? 0) * gap

  const point = (x: number, y: number, level: number): XY => {
    const dx = x - cx
    const dy = y - cy
    return [dx * cos - dy * sin, -(dx * sin + dy * cos) * tilt - lift(level)]
  }
  const invert = (sx: number, sy: number, level: number): XY => {
    const ry = -(sy + lift(level)) / tilt
    return [cx + sx * cos + ry * sin, cy - sx * sin + ry * cos]
  }

  let box: Projection['box']
  if (flat) {
    box = [x0 - cx, y0 - cy, x1 - x0, y1 - y0]
  } else {
    // Caja independiente del giro: el dibujo no salta de tamaño al rotar.
    const height = size * TILT + (plan.levels.length - 1) * gap
    box = [-size / 2, -size * (TILT / 2) - (plan.levels.length - 1) * gap, size, height]
  }
  const margin = Math.max(box[2], box[3]) * 0.04
  return {
    mode,
    point,
    invert,
    box: [box[0] - margin, box[1] - margin, box[2] + 2 * margin, box[3] + 2 * margin],
  }
}

const round = (n: number) => Math.round(n * 10) / 10

export function polygonPath(p: Projection, polygon: XY[], level: number): string {
  return `M${polygon.map(([x, y]) => p.point(x, y, level).map(round).join(' ')).join('L')}Z`
}

// Una sola tonalidad, de oscuro (poca gente) a claro (mucha): el peligro no lo dice el color sino
// el contorno y la etiqueta de la zona. Rampa azul validada para fondo oscuro.
export const HEAT_RAMP = [
  '#0e3d7e',
  '#1757ac',
  '#2370cd',
  '#338ced',
  '#6aabf1',
  '#9dc8f7',
  '#cce3fd',
] as const

/** Bordes de los tramos (personas/m²). Los dos últimos son los límites propios del recinto. */
export function heatEdges(limits: readonly [number, number, number]): number[] {
  const low = [0.1, 0.25, 0.5, 1].filter((n) => n < limits[0])
  return [...low, limits[0], limits[1]]
}

export function heatBucket(density: number, edges: number[]): number {
  let i = 0
  while (i < edges.length && density >= edges[i]) i++
  return i + (HEAT_RAMP.length - 1 - edges.length)
}

/** Un trazado por planta y tramo: miles de casillas en unos pocos elementos SVG. */
export function heatPaths(
  p: Projection,
  cells: readonly (readonly [number, number, number, number])[],
  size: number,
  edges: number[],
): { level: number; bucket: number; d: string }[] {
  const [ox, oy] = p.point(0, 0, 0)
  const [ax, ay] = p.point(size, 0, 0)
  const [bx, by] = p.point(0, size, 0)
  const side = `l${round(ax - ox)} ${round(ay - oy)}l${round(bx - ox)} ${round(by - oy)}l${round(ox - ax)} ${round(oy - ay)}Z`
  const groups = new Map<string, { level: number; bucket: number; d: string[] }>()
  for (const [level, ix, iy, density] of cells) {
    const bucket = heatBucket(density, edges)
    const key = `${level}:${bucket}`
    let group = groups.get(key)
    if (!group) groups.set(key, (group = { level, bucket, d: [] }))
    // La proyección es lineal: basta una esquina y los dos lados de la casilla.
    const [x, y] = p.point(ix * size, iy * size, level)
    group.d.push(`M${round(x)} ${round(y)}${side}`)
  }
  return [...groups.values()]
    .sort((a, b) => a.level - b.level || a.bucket - b.bucket)
    .map((g) => ({ ...g, d: g.d.join('') }))
}

/** Qué parte de su caja ocupa un polígono: cerca de 1 si es compacto, baja si es un anillo. */
export function fillRatio(points: readonly XY[]): number {
  const xs = points.map((q) => q[0])
  const ys = points.map((q) => q[1])
  const box = (Math.max(...xs) - Math.min(...xs)) * (Math.max(...ys) - Math.min(...ys))
  const twice = points.reduce((sum, [x, y], i) => {
    const [nx, ny] = points[(i + 1) % points.length]
    return sum + x * ny - nx * y
  }, 0)
  return box ? Math.abs(twice) / 2 / box : 0
}

/** «Sector 112» → «112»; los nombres que no acaban en número se dejan igual. */
export function shortName(name: string): string {
  return /^sector\s+(\S+)$/i.exec(name)?.[1] ?? name
}

/** Tiempo de llegada legible: «< 1 min», «≈ 3 min». */
export function formatEta(seconds: number | null | undefined): string | null {
  if (seconds == null) return null
  return seconds < 45 ? '< 1 min' : `≈ ${Math.round(seconds / 60) || 1} min`
}

export function formatDensity(n: number): string {
  return n.toLocaleString('es-ES', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
}
