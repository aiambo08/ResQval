/** Estado en vivo: snapshot de /api/state + SSE de revisiones + reloj del servidor. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import type { CommandInput, CommandResult, State } from '../api/types'
import { useToast } from '../components/toast'
import { api, ApiError } from '../lib/api'
import { ERROR_HINT } from '../lib/labels'

export const STATE_KEY = ['state'] as const
export const SESSION_KEY = ['session'] as const

export type Connection = 'connecting' | 'live' | 'reconnecting'

/** Estado del servidor + desfase entre su reloj y el del navegador (segundos). */
export type LiveState = State & { clock_offset: number }

async function fetchLiveState(): Promise<LiveState> {
  const state = await api.state()
  return { ...state, clock_offset: state.server_time - Date.now() / 1000 }
}

export function useLiveState() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: STATE_KEY, queryFn: fetchLiveState, staleTime: 30_000 })
  const [connection, setConnection] = useState<Connection>('connecting')

  useEffect(() => {
    let source: EventSource | null = null
    let retry: number | undefined
    let stopped = false

    const connect = () => {
      source = new EventSource('/api/stream')
      source.onopen = () => setConnection('live')
      source.onerror = () => {
        setConnection('reconnecting')
        // Si el servidor rechazó o cortó la conexión, EventSource no reintenta solo.
        // Al reconectar se recarga el estado; si la sesión caducó, esa recarga da 401 → acceso.
        if (source?.readyState === EventSource.CLOSED && !stopped) {
          retry = window.setTimeout(() => {
            void queryClient.invalidateQueries({ queryKey: STATE_KEY })
            connect()
          }, 3000)
        }
      }
      source.addEventListener('revision', (event) => {
        const revision = Number((event as MessageEvent<string>).data)
        const current = queryClient.getQueryData<State>(STATE_KEY)?.revision
        if (current !== revision) void queryClient.invalidateQueries({ queryKey: STATE_KEY })
      })
      source.addEventListener('logout', () => {
        source?.close()
        void queryClient.invalidateQueries({ queryKey: SESSION_KEY })
      })
    }
    connect()
    return () => {
      stopped = true
      window.clearTimeout(retry)
      source?.close()
    }
  }, [queryClient])

  return { ...query, connection }
}

/** Reloj local en segundos, actualizado cada segundo. */
export function useClock(): number {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return now
}

/** Envía comandos y traduce los errores a avisos legibles. Devuelve el resultado o null. */
export function useCommand() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const { mutateAsync, isPending } = useMutation({
    mutationFn: (command: CommandInput) => api.command(command),
  })

  const send = useCallback(
    async (
      command: CommandInput,
      success?: string,
      options: { onConflict?: () => void } = {},
    ): Promise<CommandResult | null> => {
      try {
        const result = await mutateAsync(command)
        await queryClient.invalidateQueries({ queryKey: STATE_KEY })
        if (success) toast(success, 'success')
        return result
      } catch (error) {
        if (error instanceof ApiError) {
          if (error.status === 409) {
            await queryClient.invalidateQueries({ queryKey: STATE_KEY })
            if (error.code === 'version_conflict') options.onConflict?.()
          }
          toast(ERROR_HINT[error.code] ?? error.message, 'error')
        } else {
          toast(ERROR_HINT.network, 'error')
        }
        return null
      }
    },
    [mutateAsync, queryClient, toast],
  )

  return { send, pending: isPending }
}
