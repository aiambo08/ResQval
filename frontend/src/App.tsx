import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { Session } from './api/types'
import { ApprovalsPanel } from './components/ApprovalsPanel'
import { type Sala, SalaContext, useSala } from './components/context'
import { CrowdAlerts } from './components/CrowdAlerts'
import { CrowdPanel } from './components/CrowdPanel'
import { EventLog } from './components/EventLog'
import { Header } from './components/Header'
import { IncidentDetail } from './components/IncidentDetail'
import { IncidentQueue } from './components/IncidentQueue'
import { Login } from './components/Login'
import { NewIncidentDialog } from './components/NewIncidentDialog'
import type { PlanPoint } from './components/PlanCanvas'
import { StaffPanel } from './components/StaffPanel'
import { Button } from './components/ui'
import { VenueDialog } from './components/VenueDialog'
import { VenueMap } from './components/VenueMap'
import { useAlarm } from './hooks/alarm'
import { SESSION_KEY, useClock, useLiveMap, useLiveState, usePlan } from './hooks/live'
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

type Tab = 'staff' | 'crowd' | 'approvals' | 'log'

function Room({ session }: { session: Session }) {
  const live = useLiveState()
  const clock = useClock()
  const [selected, setSelected] = useState<number | null>(null)
  const [creating, setCreating] = useState<{ at: PlanPoint | null } | null>(null)
  const [placing, setPlacing] = useState<number | null>(null)
  const [venueOpen, setVenueOpen] = useState(false)
  const state = live.data
  const plan = usePlan(state?.venue_version)
  const map = useLiveMap(plan !== null)
  const [muted, toggleMute] = useAlarm(state?.incidents, map?.alerts)

  // Atajo: N abre un aviso nuevo (fuera de campos de texto).
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement
      if (target.closest('input, textarea, select, dialog')) return
      if (event.key.toLowerCase() === 'n' && !event.ctrlKey && !event.metaKey) {
        event.preventDefault()
        setCreating({ at: null })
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
      plan,
      live: map,
      placing,
      setPlacing,
    }
  }, [state, session, clock, plan, map, placing])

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
        <Header connection={live.connection} muted={muted} onMute={toggleMute} />
        <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(280px,21rem)_minmax(0,1fr)_minmax(280px,22rem)] lg:grid-rows-[minmax(0,1fr)] lg:overflow-hidden">
          <IncidentQueue selected={selected} onNew={() => setCreating({ at: null })} />
          <div className="flex min-h-0 flex-col gap-3">
            <CrowdAlerts />
            {plan ? (
              <div className="grid h-[60vh] min-h-0 lg:h-auto lg:flex-[3]">
                <VenueMap
                  key={sala.state.venue_version}
                  plan={plan}
                  selected={incident}
                  onManual={(at) => setCreating({ at })}
                  onVenue={() => setVenueOpen(true)}
                />
              </div>
            ) : null}
            {incident || !plan ? (
              <div className="grid min-h-0 lg:flex-[2]">
                <IncidentDetail incident={incident} />
              </div>
            ) : null}
          </div>
          <SidePanel />
        </main>
      </div>
      <NewIncidentDialog open={creating !== null} at={creating?.at ?? null} onClose={() => setCreating(null)} />
      <VenueDialog open={venueOpen} onClose={() => setVenueOpen(false)} />
    </SalaContext.Provider>
  )
}

function SidePanel() {
  const { state } = useSala()
  const [tab, setTab] = useState<Tab>('staff')
  const pending = state.approvals.filter((a) => a.status === 'pending').length
  const tabs: [Tab, string][] = [
    ['staff', `Personal (${state.actors.length})`],
    ['crowd', 'Aforo'],
    ['approvals', pending ? `Decisiones (${pending})` : 'Decisiones'],
    ['log', 'Registro'],
  ]
  return (
    <div className="flex min-h-0 flex-col gap-3">
      {/* Una decisión grave pendiente se ve siempre, esté abierta la pestaña que esté. */}
      {pending > 0 && tab !== 'approvals' ? (
        <section
          aria-label="Decisiones pendientes"
          className="max-h-[40%] shrink-0 overflow-y-auto rounded-lg border border-amber-700 bg-slate-900"
        >
          <ApprovalsPanel pendingOnly />
        </section>
      ) : null}
      <section className="flex min-h-0 flex-1 flex-col rounded-lg border border-slate-800 bg-slate-900/60">
        <div role="tablist" className="flex border-b border-slate-800">
          {tabs.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              id={`tab-${key}`}
              aria-selected={tab === key}
              aria-controls="tab-panel"
              onClick={() => setTab(key)}
              className={`flex-1 border-b-2 px-1 py-2 text-xs font-semibold whitespace-nowrap ${
                tab === key
                  ? 'border-sky-500 text-slate-100'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <div
          role="tabpanel"
          id="tab-panel"
          aria-labelledby={`tab-${tab}`}
          className="min-h-0 flex-1 overflow-y-auto"
        >
          {tab === 'staff' ? <StaffPanel /> : null}
          {tab === 'crowd' ? <CrowdPanel /> : null}
          {tab === 'approvals' ? <ApprovalsPanel /> : null}
          {tab === 'log' ? <EventLog /> : null}
        </div>
      </section>
    </div>
  )
}
