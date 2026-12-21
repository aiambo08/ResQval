import { useMemo, useState } from 'react'
import type { Live } from '../api/types'
import { compareIncidents, formatAgo, formatElapsed, incidentPhase, PHASE_LABEL, PHASE_STYLE } from '../lib/derive'
import { CATEGORY_LABEL, SEVERITY_LABEL, SEVERITY_STYLE } from '../lib/labels'
import { formatEta } from '../lib/plan'
import { useSala } from './context'
import { Badge, Button, Empty, Panel } from './ui'

/** Llegada estimada de la primera persona que va hacia el aviso. */
function soonest(live: Live | null, incidentId: number): string | null {
  const times = (live?.staff ?? [])
    .filter((s) => s.incident_id === incidentId && s.eta_seconds != null)
    .map((s) => s.eta_seconds as number)
  return times.length ? formatEta(Math.min(...times)) : null
}

export function IncidentQueue({
  selected,
  onNew,
}: {
  selected: number | null
  onNew: () => void
}) {
  const { state, live, now, zoneName, select } = useSala()
  const [showClosed, setShowClosed] = useState(false)

  const list = useMemo(
    () =>
      state.incidents
        .filter((i) => (showClosed ? i.status === 'closed' : i.status === 'open'))
        .sort(compareIncidents),
    [state.incidents, showClosed],
  )

  return (
    <Panel
      title={showClosed ? 'Avisos cerrados (12 h)' : `Cola de avisos (${list.length})`}
      actions={
        <div className="flex gap-1">
          <Button size="sm" variant="ghost" onClick={() => setShowClosed((v) => !v)}>
            {showClosed ? 'Ver abiertos' : 'Ver cerrados'}
          </Button>
          <Button size="sm" variant="primary" onClick={onNew} title="Nuevo aviso (tecla N)">
            + Aviso
          </Button>
        </div>
      }
    >
      {list.length === 0 ? (
        <Empty>{showClosed ? 'No hay avisos cerrados recientes.' : 'Sin avisos abiertos.'}</Empty>
      ) : (
        <ul className="divide-y divide-slate-800">
          {list.map((incident) => {
            const phase = incidentPhase(incident, state.assignments)
            const active = incident.id === selected
            const eta = soonest(live, incident.id)
            return (
              <li key={incident.id}>
                <button
                  type="button"
                  onClick={() => select(incident.id)}
                  aria-current={active}
                  className={`w-full px-3 py-2.5 text-left transition-colors hover:bg-slate-800/60 ${
                    active ? 'bg-slate-800' : ''
                  } ${incident.life_threat && incident.status === 'open' ? 'border-l-4 border-red-600' : 'border-l-4 border-transparent'}`}
                >
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-400">#{incident.id}</span>
                    <Badge className={SEVERITY_STYLE[incident.severity]}>
                      {SEVERITY_LABEL[incident.severity]}
                    </Badge>
                    {incident.life_threat ? (
                      <Badge className="bg-red-950 text-red-200 ring-1 ring-red-700">
                        Riesgo vital
                      </Badge>
                    ) : null}
                    {incident.source === 'telegram' ? (
                      <span className="text-xs text-sky-300" title="Recibido por Telegram">
                        Telegram
                      </span>
                    ) : null}
                    {phase === 'uncovered' || phase === 'pending' ? (
                      <span
                        className="ml-auto text-xs font-semibold text-red-300 tabular-nums"
                        title="Tiempo esperando"
                      >
                        ⏱ {formatElapsed(incident.created_at, now)}
                      </span>
                    ) : (
                      <span className="ml-auto text-xs text-slate-500">
                        {formatAgo(incident.created_at, now)}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm text-slate-100">{incident.text}</p>
                  <div className="mt-1 flex items-center gap-2 text-xs">
                    <span className="text-slate-400">{CATEGORY_LABEL[incident.category]}</span>
                    <span className="text-slate-600">·</span>
                    <span className={incident.zone_id ? 'text-slate-300' : 'text-amber-300'}>
                      {incident.zone_id ? zoneName(incident.zone_id) : 'Zona sin confirmar'}
                    </span>
                    <span className={`ml-auto font-medium ${PHASE_STYLE[phase]}`}>
                      {PHASE_LABEL[phase]}
                      {phase === 'uncovered' ? ` (${incident.uncovered})` : ''}
                      {eta && phase !== 'on_scene' ? ` · ${eta}` : ''}
                    </span>
                  </div>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Panel>
  )
}
