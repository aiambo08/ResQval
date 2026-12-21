/** Cliente de la API. Mismo origen: la sesión del operador viaja en una cookie HttpOnly. */
import type {
  Backup,
  Candidate,
  CommandInput,
  CommandResult,
  Live,
  OsmPlace,
  RestoreResult,
  Session,
  State,
  TriagePreview,
  Venue,
  VenueInput,
  VenueSource,
} from '../api/types'

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message?: string) {
    super(message ?? code)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: 'same-origin',
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  })
  if (response.status === 204) return undefined as T
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const record = (body ?? {}) as Record<string, unknown>
    const code = typeof record.error === 'string' ? record.error : `http_${response.status}`
    const message = typeof record.message === 'string' ? record.message : undefined
    throw new ApiError(response.status, code, message)
  }
  return body as T
}

/** Compatibilidad con la fase 0. */
export const getJson = request

const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) })

export function newCommandId(): string {
  return `web-${crypto.randomUUID()}`
}

export const api = {
  session: () => request<Session>('/api/session'),
  login: (token: string) => post<Session>('/api/session', { token }),
  logout: () => request<void>('/api/session', { method: 'DELETE' }),
  state: () => request<State>('/api/state'),
  candidates: (incidentId: number) =>
    request<Candidate[]>(`/api/incidents/${incidentId}/candidates`),
  triage: (text: string) => post<TriagePreview>('/api/triage', { text }),
  command: (command: CommandInput, commandId = newCommandId()) =>
    post<CommandResult>('/api/commands', { ...command, command_id: commandId }),
  live: () => request<Live>('/api/live'),
  venue: () => request<Venue>('/api/venue'),
  previewVenue: (source: VenueSource) => post<Venue>('/api/venue/preview', source),
  setVenue: (venue: VenueInput) =>
    request<Venue>('/api/venue', { method: 'PUT', body: JSON.stringify(venue) }),
  searchVenue: (q: string) =>
    request<OsmPlace[]>(`/api/venue/search?q=${encodeURIComponent(q)}`),
  demo: (running: boolean, people = 3000) => post<void>('/api/demo', { running, people }),
  backups: () => request<Backup[]>('/api/backups'),
  createBackup: () => request<Backup>('/api/backups', { method: 'POST' }),
  uploadBackup: (file: Blob) =>
    request<Backup>('/api/backups/upload', {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': 'application/octet-stream' },
    }),
  restoreBackup: (name: string) =>
    request<RestoreResult>(`/api/backups/${encodeURIComponent(name)}/restore`, {
      method: 'POST',
    }),
}

export const backupUrl = (name: string) => `/api/backups/${encodeURIComponent(name)}`

export interface Health {
  ok: boolean
  database: 'ok' | 'unavailable'
  schema?: number
}

export const fetchHealth = () => request<Health>('/healthz')
