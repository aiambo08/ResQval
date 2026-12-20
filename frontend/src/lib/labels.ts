import type {
  ApprovalKind,
  AssignmentStatus,
  Category,
  CloseReason,
  Role,
} from '../api/types'

export const ROLES: Role[] = ['sanitario', 'seguridad', 'bomberos', 'tecnico', 'staff']

export const ROLE_LABEL: Record<Role, string> = {
  sanitario: 'Sanitario',
  seguridad: 'Seguridad',
  bomberos: 'Bomberos',
  tecnico: 'Técnico',
  staff: 'Staff',
}

export const CATEGORIES: Category[] = [
  'sanitaria',
  'seguridad',
  'incendio',
  'aglomeracion',
  'persona_perdida',
  'tecnica',
  'otra',
]

export const CATEGORY_LABEL: Record<Category, string> = {
  sanitaria: 'Sanitaria',
  seguridad: 'Seguridad',
  incendio: 'Incendio',
  aglomeracion: 'Aglomeración',
  persona_perdida: 'Persona perdida',
  tecnica: 'Técnica',
  otra: 'Otra',
}

export const SEVERITY_LABEL: Record<number, string> = {
  1: 'Baja',
  2: 'Media',
  3: 'Alta',
  4: 'Crítica',
}

export const SEVERITY_STYLE: Record<number, string> = {
  1: 'bg-slate-700 text-slate-200',
  2: 'bg-sky-900 text-sky-200',
  3: 'bg-amber-700 text-amber-50',
  4: 'bg-red-700 text-white',
}

export const ASSIGNMENT_LABEL: Record<AssignmentStatus, string> = {
  offered: 'Pendiente de respuesta',
  accepted: 'Aceptada',
  en_route: 'En camino',
  on_scene: 'En el lugar',
  completed: 'Completada',
  declined: 'Rechazada',
  expired: 'Sin respuesta',
  cancelled: 'Cancelada',
}

export const ASSIGNMENT_STYLE: Record<AssignmentStatus, string> = {
  offered: 'bg-amber-900/60 text-amber-200',
  accepted: 'bg-sky-900/60 text-sky-200',
  en_route: 'bg-indigo-900/60 text-indigo-200',
  on_scene: 'bg-emerald-900/60 text-emerald-200',
  completed: 'bg-slate-800 text-slate-300',
  declined: 'bg-slate-800 text-slate-400',
  expired: 'bg-slate-800 text-slate-400',
  cancelled: 'bg-slate-800 text-slate-400',
}

export const APPROVAL_LABEL: Record<ApprovalKind, string> = {
  evacuate: 'Evacuar zona',
  stop_show: 'Parar el espectáculo',
  request_external: 'Pedir ayuda externa (112)',
  close_zone: 'Cerrar zona',
}

export const CLOSE_LABEL: Record<CloseReason, string> = {
  resolved: 'Resuelto',
  false_alarm: 'Falsa alarma',
  duplicate: 'Duplicado',
}

export const ERROR_HINT: Record<string, string> = {
  version_conflict: 'Otro operador lo ha cambiado. Se han recargado los datos: revísalos.',
  actor_busy: 'Esa persona ya tiene una tarea activa.',
  forbidden: 'No tienes permiso para esa acción.',
  network: 'Sin conexión con el servidor.',
}
