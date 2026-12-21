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

export type Phase =
  | 'uncovered'
  | 'pending'
  | 'en_route'
  | 'on_scene'
  | 'assigned'
  | 'done'
  | 'closed'

export const PHASE_LABEL: Record<Phase, string> = {
  uncovered: 'Sin cubrir',
  pending: 'Esperando respuesta',
  assigned: 'Asignado',
  done: 'Atendido · por cerrar',
  en_route: 'En camino',
  on_scene: 'En el lugar',
  closed: 'Cerrado',
}

export const PHASE_STYLE: Record<Phase, string> = {
  uncovered: 'text-red-300',
  pending: 'text-amber-300',
  assigned: 'text-sky-300',
  done: 'text-emerald-300',
  en_route: 'text-indigo-300',
  on_scene: 'text-emerald-300',
  closed: 'text-slate-400',
}

/** Fase operativa de un aviso: lo más urgente que queda por hacer. */
export function incidentPhase(incident: Incident, assignments: Assignment[]): Phase {
  if (incident.status === 'closed') return 'closed'
  if (incident.uncovered > 0) return 'uncovered'
  const mine = assignments.filter((a) => a.incident_id === incident.id && isActive(a))
  if (mine.length === 0) {
    const finished = assignments.some((a) => a.incident_id === incident.id && a.status === 'completed')
    return finished ? 'done' : 'assigned'
  }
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

/** «19:42» si es hoy; «lun 21, 19:42» si es otro día. */
export function formatDateTime(seconds: number, now: number): string {
  const date = new Date(seconds * 1000)
  if (date.toDateString() === new Date(now * 1000).toDateString()) return formatClock(seconds)
  const day = date.toLocaleDateString('es-ES', { weekday: 'short', day: 'numeric' })
  return `${day}, ${formatClock(seconds)}`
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

/** Tiempo transcurrido «0:45», «12:03», «1 h 05». */
export function formatElapsed(since: number, now: number): string {
  const s = Math.max(0, Math.floor(now - since))
  if (s >= 3600) return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}`
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** Mediana de segundos entre recibir un aviso y que llegue la primera persona. */
export function medianArrival(incidents: Incident[], assignments: Assignment[]): number | null {
  const times: number[] = []
  for (const incident of incidents) {
    const arrivals = assignments
      .filter((a) => a.incident_id === incident.id && a.on_scene_at != null)
      .map((a) => a.on_scene_at as number)
    if (arrivals.length) times.push(Math.min(...arrivals) - incident.created_at)
  }
  if (times.length === 0) return null
  times.sort((a, b) => a - b)
  const middle = Math.floor(times.length / 2)
  return times.length % 2 ? times[middle] : (times[middle - 1] + times[middle]) / 2
}

/** Cuenta atrás «1:05»; «0:00» si ya venció. */
export function formatCountdown(until: number, now: number): string {
  const left = Math.max(0, Math.ceil(until - now))
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`
}

/**
 * Tarea que conviene confirmar por teléfono: se avisó por Telegram y no hubo respuesta a
 * tiempo, o el mensaje no se pudo entregar.
 */
export function needsCall(a: Assignment): boolean {
  if (a.channel !== 'telegram') return false
  return a.status === 'expired' || (a.delivery === 'failed' && ACTIVE.has(a.status))
}

/** Enlace de invitación al bot: abre Telegram y envía `/start <código>` al pulsar «Iniciar». */
export function inviteLink(botUsername: string | null | undefined, code: string): string | null {
  return botUsername ? `https://t.me/${botUsername}?start=${encodeURIComponent(code)}` : null
}

export function mapLink(latitude: number, longitude: number): string {
  const lat = latitude.toFixed(6)
  const lon = longitude.toFixed(6)
  return `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=19/${lat}/${lon}`
}
