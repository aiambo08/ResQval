import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { Session } from './api/types'
import { ApprovalsPanel } from './components/ApprovalsPanel'
import { type Sala, SalaContext } from './components/context'
import { EventLog } from './components/EventLog'
import { Header } from './components/Header'
import { IncidentDetail } from './components/IncidentDetail'
import { IncidentQueue } from './components/IncidentQueue'
import { Login } from './components/Login'
import { NewIncidentDialog } from './components/NewIncidentDialog'
import { StaffPanel } from './components/StaffPanel'
import { Button } from './components/ui'
import { SESSION_KEY, useClock, useLiveState } from './hooks/live'
import { api, ApiError } from './lib/api'

export default function App() {
  const session = useQuery({
    queryKey: SESSION_KEY,
    queryFn: async (): Promise<Session | null> => {
      try {
        return await api.session()
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null
        throw error
      }
    },
    retry: false,
  })

  if (session.isPending) return <Splash text="Cargando…" />
  if (session.isError && session.data === undefined) {
    return <Splash text="No se puede conectar con el servidor." retry={() => session.refetch()} />
  }
  if (!session.data) return <Login />
  return <Room session={session.data} />
}

function Splash({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <main className="flex min-h-full flex-col items-center justify-center gap-3 bg-slate-950 text-slate-300">
      <p>{text}</p>
      {retry ? <Button onClick={retry}>Reintentar</Button> : null}
    </main>
  )
}

function Room({ session }: { session: Session }) {
  const live = useLiveState()
  const clock = useClock()
  const [selected, setSelected] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const state = live.data

  // Atajo: N abre un aviso nuevo (fuera de campos de texto).
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement
      if (target.closest('input, textarea, select, dialog')) return
      if (event.key.toLowerCase() === 'n' && !event.ctrlKey && !event.metaKey) {
        event.preventDefault()
        setCreating(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const sala = useMemo<Sala | null>(() => {
    if (!state) return null
    const names = new Map(state.zones.map((z) => [z.id, z.name]))
    return {
      state,
      session,
      now: clock + state.clock_offset,
      zoneName: (id) => (id ? (names.get(id) ?? id) : '—'),
      select: setSelected,
    }
  }, [state, session, clock])

  if (!sala) {
    return live.isError ? (
      <Splash text="No se pudo cargar el estado." retry={() => live.refetch()} />
    ) : (
      <Splash text="Cargando la sala…" />
    )
  }

  const incident = sala.state.incidents.find((i) => i.id === selected) ?? null

  return (
    <SalaContext.Provider value={sala}>
      <div className="flex h-full flex-col bg-slate-950 text-slate-100">
        <Header connection={live.connection} />
        <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(320px,26rem)_1fr_minmax(300px,24rem)] lg:overflow-hidden">
          <IncidentQueue selected={selected} onNew={() => setCreating(true)} />
          <IncidentDetail incident={incident} />
          <div className="grid min-h-0 grid-rows-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)] gap-3">
            <StaffPanel />
            <ApprovalsPanel />
            <EventLog />
          </div>
        </main>
      </div>
      <NewIncidentDialog open={creating} onClose={() => setCreating(false)} />
    </SalaContext.Provider>
  )
}
