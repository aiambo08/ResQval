/** Cálculos de presentación sobre el estado del servidor (sin efectos). */
import type { Actor, Assignment, AssignmentStatus, Incident } from '../api/types'

export const ACTIVE: ReadonlySet<AssignmentStatus> = new Set([
  'offered',
  'accepted',
  'en_route',
  'on_scene',
])

export function isActive(a: Assignment): boolean {
  return ACTIVE.has(a.status)
}

/** Orden de la cola: abiertos primero; riesgo vital, gravedad, lo no cubierto y antigüedad. */
export function compareIncidents(a: Incident, b: Incident): number {
  if (a.status !== b.status) return a.status === 'open' ? -1 : 1
  if (a.status === 'closed') return (b.closed_at ?? 0) - (a.closed_at ?? 0)
  return (
    Number(b.life_threat) - Number(a.life_threat) ||
    b.severity - a.severity ||
    Number(b.uncovered > 0) - Number(a.uncovered > 0) ||
    a.created_at - b.created_at
  )
}

export type Phase = 'uncovered' | 'pending' | 'en_route' | 'on_scene' | 'assigned' | 'closed'

export const PHASE_LABEL: Record<Phase, string> = {
  uncovered: 'Sin cubrir',
  pending: 'Esperando respuesta',
  assigned: 'Asignado',
  en_route: 'En camino',
  on_scene: 'En el lugar',
  closed: 'Cerrado',
}

export const PHASE_STYLE: Record<Phase, string> = {
  uncovered: 'text-red-300',
  pending: 'text-amber-300',
  assigned: 'text-sky-300',
  en_route: 'text-indigo-300',
  on_scene: 'text-emerald-300',
  closed: 'text-slate-400',
}

/** Fase operativa de un aviso: lo más urgente que queda por hacer. */
export function incidentPhase(incident: Incident, assignments: Assignment[]): Phase {
  if (incident.status === 'closed') return 'closed'
  if (incident.uncovered > 0) return 'uncovered'
  const mine = assignments.filter((a) => a.incident_id === incident.id && isActive(a))
  if (mine.some((a) => a.status === 'offered')) return 'pending'
  if (mine.length > 0 && mine.every((a) => a.status === 'on_scene')) return 'on_scene'
  if (mine.some((a) => a.status === 'en_route' || a.status === 'on_scene')) return 'en_route'
  return 'assigned'
}

export type ActorState = 'free' | 'offered' | 'busy' | 'unavailable'

export const ACTOR_STATE_LABEL: Record<ActorState, string> = {
  free: 'Libre',
  offered: 'Oferta pendiente',
  busy: 'En una tarea',
  unavailable: 'No disponible',
}

export function actorState(actor: Actor, assignments: Assignment[]): ActorState {
  if (actor.active_assignment_id != null) {
    const active = assignments.find((a) => a.id === actor.active_assignment_id)
    return active?.status === 'offered' ? 'offered' : 'busy'
  }
  return actor.available ? 'free' : 'unavailable'
}

export function formatClock(seconds: number): string {
  return new Date(seconds * 1000).toLocaleTimeString('es-ES', {
    hour: '2-digit',
    minute: '2-digit',
  })
}

/** «hace 3 min», «hace 1 h 5 min». `now` en segundos (hora del servidor). */
export function formatAgo(seconds: number, now: number): string {
  const diff = Math.max(0, Math.floor(now - seconds))
  if (diff < 60) return 'ahora'
  const minutes = Math.floor(diff / 60)
  if (minutes < 60) return `hace ${minutes} min`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `hace ${hours} h ${rest} min` : `hace ${hours} h`
}

/** Cuenta atrás «1:05»; «0:00» si ya venció. */
export function formatCountdown(until: number, now: number): string {
  const left = Math.max(0, Math.ceil(until - now))
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`
}
