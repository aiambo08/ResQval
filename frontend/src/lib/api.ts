/** Cliente mínimo de la API. Mismo origen: la sesión del operador viaja en la cookie. */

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

export async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    ...init,
  })
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const record = (body ?? {}) as Record<string, unknown>
    const code = typeof record.error === 'string' ? record.error : `http_${response.status}`
    const message = typeof record.message === 'string' ? record.message : undefined
    throw new ApiError(response.status, code, message)
  }
  return body as T
}

export interface Health {
  ok: boolean
  database: 'ok' | 'unavailable'
  schema?: number
}

export interface Version {
  name: string
  version: string
  env: string
}

export const fetchHealth = () => getJson<Health>('/healthz')
export const fetchVersion = () => getJson<Version>('/api/version')
