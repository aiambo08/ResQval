import { describe, expect, it } from 'vitest'
import type { Venue } from '../api/types'
import {
  fillRatio,
  formatEta,
  heatBucket,
  heatEdges,
  heatPaths,
  HEAT_RAMP,
  projection,
  shortName,
  toPlan,
} from './plan'

const venue: Venue = {
  name: 'Prueba',
  zones: [
    { id: 'a', name: 'A', level: 0, polygon: [[0, 0], [100, 0], [100, 50], [0, 50]] },
    { id: 'b', name: 'B', level: 1, polygon: [[0, 0], [100, 0], [100, 50], [0, 50]] },
    { id: 'sin', name: 'Sin plano' },
  ],
  levels: [{ id: 0, name: 'Baja' }, { id: 1, name: 'Primera' }, { id: 2, name: 'Vacía' }],
  anchors: { a: [50, 25], b: [50, 25] },
}

describe('plano', () => {
  const plan = toPlan(venue)!

  it('solo incluye zonas dibujadas y plantas con zonas', () => {
    expect(plan.zones.map((z) => z.id)).toEqual(['a', 'b'])
    expect(plan.levels.map((l) => l.id)).toEqual([0, 1])
    expect(plan.connected).toBe(false)
    expect(toPlan({ ...venue, zones: [{ id: 'x', name: 'X' }] })).toBeNull()
  })

  it('un clic vuelve al mismo punto del recinto en 2D y en 3D', () => {
    for (const p of [projection(plan, '2d'), projection(plan, '3d', 0.7)]) {
      const [sx, sy] = p.point(30, 12, 1)
      const [x, y] = p.invert(sx, sy, 1)
      expect(x).toBeCloseTo(30)
      expect(y).toBeCloseTo(12)
    }
  })

  it('el norte queda arriba y en 3D las plantas altas se dibujan más arriba', () => {
    const flat = projection(plan, '2d')
    expect(flat.point(0, 50, 0)[1]).toBeLessThan(flat.point(0, 0, 0)[1])
    const iso = projection(plan, '3d', 0.7)
    expect(iso.point(50, 25, 1)[1]).toBeLessThan(iso.point(50, 25, 0)[1])
  })

  it('todo el dibujo cabe en la caja con cualquier giro', () => {
    for (let yaw = 0; yaw < 6.3; yaw += 0.4) {
      const p = projection(plan, '3d', yaw)
      const [x, y, w, h] = p.box
      for (const z of plan.zones) {
        for (const [px, py] of z.polygon) {
          const [sx, sy] = p.point(px, py, z.level)
          expect(sx >= x && sx <= x + w && sy >= y && sy <= y + h).toBe(true)
        }
      }
    }
  })

  it('la escala de color respeta los límites del recinto', () => {
    const edges = heatEdges([2, 4, 5])
    expect(edges).toEqual([0.1, 0.25, 0.5, 1, 2, 4])
    expect(heatBucket(0.04, edges)).toBe(0)
    expect(heatBucket(4, edges)).toBe(HEAT_RAMP.length - 1)
    // Con límites más bajos hay menos tramos, pero el más alto sigue siendo el más claro.
    expect(heatBucket(9, heatEdges([0.5, 1, 2]))).toBe(HEAT_RAMP.length - 1)
  })

  it('agrupa las casillas en pocos trazados', () => {
    const cells = [
      [0, 0, 0, 0.04],
      [0, 1, 0, 0.04],
      [1, 0, 0, 5],
    ] as const
    expect(heatPaths(projection(plan, '2d'), cells, 5, heatEdges([2, 4, 5]))).toHaveLength(2)
  })

  it('distingue una zona compacta de un anillo', () => {
    expect(fillRatio(plan.zones[0].polygon)).toBe(1)
    const ring = [[0, 0], [10, 0], [10, 10], [9, 10], [9, 1], [0, 1]] as const
    expect(fillRatio(ring)).toBeLessThan(0.3)
  })

  it('formatos', () => {
    expect(shortName('Sector 112')).toBe('112')
    expect(shortName('Puerta norte')).toBe('Puerta norte')
    expect(formatEta(null)).toBeNull()
    expect(formatEta(20)).toBe('< 1 min')
    expect(formatEta(170)).toBe('≈ 3 min')
  })
})
