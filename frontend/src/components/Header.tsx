import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { TelegramStatus } from '../api/types'
import type { Connection } from '../hooks/live'
import { SESSION_KEY } from '../hooks/live'
import { api } from '../lib/api'
import { actorState, medianArrival } from '../lib/derive'
import { BackupsDialog } from './BackupsDialog'
import { useSala } from './context'
import { Button } from './ui'

const CONNECTION: Record<Connection, [string, string]> = {
  live: ['bg-emerald-500', 'En directo'],
  connecting: ['bg-amber-400', 'Conectando…'],
  reconnecting: ['bg-red-500 animate-pulse', 'Sin conexión · reintentando'],
}

function Stat({ value, label, alert = false }: { value: number | string; label: string; alert?: boolean }) {
  return (
    <div className="text-center">
      <div className={`text-lg leading-none font-semibold ${alert ? 'text-red-400' : ''}`}>
        {value}
      </div>
      <div className="mt-0.5 text-[11px] tracking-wide text-slate-400 uppercase">{label}</div>
    </div>
  )
}

function TelegramBadge({ telegram }: { telegram: TelegramStatus }) {
  if (!telegram.enabled) {
    return (
      <span className="text-xs text-slate-500" title="Sin RESQVAL_TELEGRAM_BOT_TOKEN: avisos a mano">
        Telegram desactivado
      </span>
    )
  }
  const ok = telegram.ok ?? false
  const name = telegram.bot_username ? `@${telegram.bot_username}` : 'Telegram'
  const mode = telegram.mode === 'webhook' ? 'webhook' : 'polling'
  return (
    <span
      className={`flex items-center gap-1.5 text-xs ${ok ? 'text-slate-300' : 'text-red-300'}`}
      title={ok ? `Bot conectado (${mode})` : telegram.error || 'Conectando con Telegram…'}
    >
      <span
        className={`inline-block size-2 rounded-full ${ok ? 'bg-sky-400' : 'bg-red-500 animate-pulse'}`}
        aria-hidden
      />
      {ok ? name : `${name}: sin conexión`}
    </span>
  )
}

export function Header({
  connection,
  muted,
  onMute,
}: {
  connection: Connection
  muted: boolean
  onMute: () => void
}) {
  const { state, session, live } = useSala()
  const arrival = medianArrival(state.incidents, state.assignments)
  const queryClient = useQueryClient()
  const open = state.incidents.filter((i) => i.status === 'open')
  const critical = open.filter((i) => i.severity === 4).length
  const uncovered = open.filter((i) => i.uncovered > 0).length
  const free = state.actors.filter((a) => actorState(a, state.assignments) === 'free').length
  const pending = state.approvals.filter((a) => a.status === 'pending').length
  const [dot, label] = CONNECTION[connection]
  const [backups, setBackups] = useState(false)
  const director = session.role === 'director'

  async function logout() {
    await api.logout().catch(() => undefined)
    queryClient.setQueryData(SESSION_KEY, null)
    queryClient.removeQueries({ queryKey: ['state'] })
  }

  return (
    <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 bg-slate-950 px-4 py-2">
      <div className="flex items-center gap-3">
        <img src="/favicon.svg" alt="" className="size-7" />
        <div>
          <h1 className="text-base leading-tight font-semibold">ResQval</h1>
          <p className="text-xs text-slate-400">{state.festival}</p>
        </div>
      </div>
      <div className="flex items-center gap-6">
        <Stat value={open.length} label="Abiertos" />
        <Stat value={critical} label="Críticos" alert={critical > 0} />
        <Stat value={uncovered} label="Sin cubrir" alert={uncovered > 0} />
        <Stat value={free} label="Personal libre" />
        <Stat value={pending} label="Por decidir" alert={pending > 0} />
        {arrival !== null ? (
          <div title="Mediana entre recibir el aviso y llegar la primera persona">
            <Stat value={`${(arrival / 60).toLocaleString('es-ES', { maximumFractionDigits: 1 })} min`} label="Llegada" />
          </div>
        ) : null}
        {live && live.people > 0 ? (
          <Stat value={live.people.toLocaleString('es-ES')} label={live.simulated ? 'Público (sim.)' : 'Público'} />
        ) : null}
      </div>
      <div className="flex items-center gap-4 text-sm">
        <TelegramBadge telegram={state.telegram} />
        <span className="flex items-center gap-2 text-slate-300" role="status">
          <span className={`inline-block size-2.5 rounded-full ${dot}`} aria-hidden />
          {label}
        </span>
        <span className="text-slate-300">
          {session.name}
          <span className="ml-1 text-xs text-slate-500">
            ({session.role === 'director' ? 'dirección' : 'operador'})
          </span>
        </span>
        <Button
          variant="ghost"
          size="sm"
          onClick={onMute}
          aria-pressed={muted}
          title={muted ? 'Activar el sonido de avisos nuevos' : 'Silenciar los avisos nuevos'}
        >
          {muted ? '🔇 Silenciado' : '🔔 Sonido'}
        </Button>
        {director ? (
          <Button variant="ghost" size="sm" onClick={() => setBackups(true)}>
            Copias
          </Button>
        ) : null}
        <Button variant="ghost" size="sm" onClick={logout}>
          Salir
        </Button>
      </div>
      {director ? <BackupsDialog open={backups} onClose={() => setBackups(false)} /> : null}
    </header>
  )
}
