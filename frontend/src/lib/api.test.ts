import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, request } from './api'

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn(async () => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', fn)
  return fn
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('request', () => {
  it('devuelve el cuerpo en respuestas correctas', async () => {
    mockFetch(200, { ok: true })
    await expect(request('/healthz')).resolves.toEqual({ ok: true })
  })

  it('convierte los errores de la API en ApiError con su código', async () => {
    mockFetch(409, { error: 'version_conflict', message: 'Recarga y revisa' })
    const error = await request('/api/x').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 409, code: 'version_conflict', message: 'Recarga y revisa' })
  })

  it('usa un código genérico si el error no trae cuerpo JSON', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 503 })))
    await expect(request('/healthz')).rejects.toMatchObject({ code: 'http_503' })
  })
})

describe('api.command', () => {
  it('añade un command_id único y envía JSON', async () => {
    const fn = mockFetch(200, { ok: true, revision: 1 })
    await api.command({ type: 'add_note', incident_id: 3, text: 'hola' })
    const [path, init] = fn.mock.calls[0] as unknown as [string, RequestInit]
    expect(path).toBe('/api/commands')
    const body = JSON.parse(String(init.body))
    expect(body).toMatchObject({ type: 'add_note', incident_id: 3, text: 'hola' })
    expect(body.command_id).toMatch(/^web-/)
  })
})
