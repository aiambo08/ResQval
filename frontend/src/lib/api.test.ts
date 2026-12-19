import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getJson } from './api'

function mockFetch(status: number, body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('getJson', () => {
  it('devuelve el cuerpo en respuestas correctas', async () => {
    mockFetch(200, { ok: true })
    await expect(getJson('/healthz')).resolves.toEqual({ ok: true })
  })

  it('convierte los errores de la API en ApiError con su código', async () => {
    mockFetch(409, { error: 'version_conflict', message: 'Recarga y revisa' })
    const error = await getJson('/api/x').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 409, code: 'version_conflict', message: 'Recarga y revisa' })
  })

  it('usa un código genérico si el error no trae cuerpo JSON', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 503 })))
    await expect(getJson('/healthz')).rejects.toMatchObject({ code: 'http_503' })
  })
})
