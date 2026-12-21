import { describe, expect, it } from 'vitest'
import type { Actor, Assignment, Incident } from '../api/types'
import {
  actorState,
  compareIncidents,
  formatAgo,
  formatCountdown,
  formatElapsed,
  incidentPhase,
  inviteLink,
  mapLink,
  medianArrival,
  needsCall,
} from './derive'

function incident(over: Partial<Incident> = {}): Incident {
  return {
    id: 1,
    text: 'aviso',
    zone_id: null,
    x: null,
    y: null,
    level: null,
    location_detail: '',
    category: 'sanitaria',
    severity: 2,
    life_threat: false,
    needs: { sanitario: 1 },
    coverage: {},
    uncovered: 0,
    triage: null,
    status: 'open',
    close_reason: null,
    duplicate_of: null,
    reporter: '',
    source: 'sala',
    reporter_on_telegram: false,
    latitude: null,
    longitude: null,
    version: 1,
    created_at: 1000,
    updated_at: 1000,
    closed_at: null,
    ...over,
  }
}

function assignment(over: Partial<Assignment> = {}): Assignment {
  return {
    id: 1,
    incident_id: 1,
    actor_id: 1,
    actor_name: 'Marta',
    role: 'sanitario',
    status: 'offered',
    eta_minutes: null,
    offered_at: 1000,
    expires_at: 1180,
    accepted_at: null,
    en_route_at: null,
    on_scene_at: null,
    ended_at: null,
    end_reason: '',
    channel: null,
    auto: false,
    reminded_at: null,
    delivery: null,
    version: 1,
    ...over,
  }
}

describe('compareIncidents', () => {
  it('ordena riesgo vital, gravedad, sin cubrir y antigüedad; cerrados al final', () => {
    const list = [
      incident({ id: 1, severity: 2, created_at: 1 }),
      incident({ id: 2, status: 'closed', severity: 4, closed_at: 50 }),
      incident({ id: 3, severity: 3 }),
      incident({ id: 4, severity: 3, life_threat: true }),
      incident({ id: 5, severity: 2, uncovered: 1, created_at: 5 }),
    ]
    expect(list.sort(compareIncidents).map((i) => i.id)).toEqual([4, 3, 5, 1, 2])
  })
})

describe('incidentPhase', () => {
  it('distingue sin cubrir, pendiente, en camino y en el lugar', () => {
    expect(incidentPhase(incident({ uncovered: 1 }), [])).toBe('uncovered')
    expect(incidentPhase(incident(), [assignment()])).toBe('pending')
    expect(incidentPhase(incident(), [assignment({ status: 'en_route' })])).toBe('en_route')
    expect(incidentPhase(incident(), [assignment({ status: 'on_scene' })])).toBe('on_scene')
    expect(incidentPhase(incident({ status: 'closed' }), [])).toBe('closed')
    expect(incidentPhase(incident(), [assignment({ status: 'completed' })])).toBe('done')
  })
})

describe('actorState', () => {
  const actor: Actor = {
    id: 1,
    name: 'Marta',
    roles: ['sanitario'],
    zone_id: null,
    phone: null,
    available: true,
    active_assignment_id: null,
    telegram_linked: false,
    invite_code: null,
    device_id: null,
      invite_expires_at: null,
    version: 1,
  }
  it('libre, con oferta, ocupada o no disponible', () => {
    expect(actorState(actor, [])).toBe('free')
    expect(actorState({ ...actor, available: false }, [])).toBe('unavailable')
    expect(actorState({ ...actor, active_assignment_id: 1 }, [assignment()])).toBe('offered')
    expect(
      actorState({ ...actor, active_assignment_id: 1 }, [assignment({ status: 'accepted' })]),
    ).toBe('busy')
  })
})

describe('formatos de tiempo', () => {
  it('formatAgo', () => {
    expect(formatAgo(1000, 1030)).toBe('ahora')
    expect(formatAgo(1000, 1000 + 5 * 60)).toBe('hace 5 min')
    expect(formatAgo(1000, 1000 + 65 * 60)).toBe('hace 1 h 5 min')
  })
  it('formatCountdown', () => {
    expect(formatCountdown(1065, 1000)).toBe('1:05')
    expect(formatCountdown(900, 1000)).toBe('0:00')
  })
})

describe('Telegram', () => {
  it('pide llamar si no respondió por Telegram o no se pudo entregar', () => {
    expect(needsCall(assignment({ channel: 'telegram', status: 'expired' }))).toBe(true)
    expect(needsCall(assignment({ channel: 'telegram', delivery: 'failed' }))).toBe(true)
    expect(needsCall(assignment({ channel: 'telegram', delivery: 'sent' }))).toBe(false)
    expect(needsCall(assignment({ channel: null, status: 'expired' }))).toBe(false)
    expect(
      needsCall(assignment({ channel: 'telegram', delivery: 'failed', status: 'completed' })),
    ).toBe(false)
  })

  it('construye el enlace de invitación y el del mapa', () => {
    expect(inviteLink('resqval_bot', 'abc-123')).toBe('https://t.me/resqval_bot?start=abc-123')
    expect(inviteLink(null, 'abc')).toBeNull()
    expect(mapLink(40.4168, -3.7038)).toContain('mlat=40.416800&mlon=-3.703800')
  })
})

describe('tiempos de respuesta', () => {
  it('muestra el tiempo de espera', () => {
    expect(formatElapsed(100, 145)).toBe('0:45')
    expect(formatElapsed(0, 723)).toBe('12:03')
    expect(formatElapsed(0, 3900)).toBe('1 h 05')
    expect(formatElapsed(10, 5)).toBe('0:00')
  })

  it('la mediana cuenta solo a la primera persona que llega a cada aviso', () => {
    const arrival = (incident_id: number, on_scene_at: number | null) =>
      ({ incident_id, on_scene_at }) as Assignment
    const incidents = [1, 2, 3].map((id) => incident({ id, created_at: 1000 }))
    expect(medianArrival(incidents, [arrival(1, null)])).toBeNull()
    expect(
      medianArrival(incidents, [arrival(1, 1100), arrival(1, 1900), arrival(2, 1300), arrival(3, null)]),
    ).toBe(200)
  })
})
