import type { CrowdAlert } from '../api/types'
import { useCommand } from '../hooks/live'
import { useDispatchPreference } from '../lib/dispatch'
import { formatDensity } from '../lib/plan'
import { useSala } from './context'
import { Button } from './ui'

const TONE: Record<CrowdAlert['status'], string> = {
  critical: 'border-red-500 bg-red-950/70',
  high: 'border-orange-400 bg-orange-950/50',
  dense: 'border-amber-400 bg-amber-950/40',
}

function describe(a: CrowdAlert): string {
  if (a.kind === 'forecast') {
    const minutes = a.minutes_to_limit
    return minutes == null
      ? `densidad en el límite (${formatDensity(a.peak)}/m²), confirmando`
      : `llegará al límite en unos ${Math.max(1, Math.round(minutes))} min si sigue así`
  }
  if (a.kind === 'capacity') return `aforo completo: ${a.count.toLocaleString('es-ES')} personas`
  return `${formatDensity(a.peak)} personas/m² en el punto más lleno`
}

/** Franja de alertas de aforo: qué zona, por qué y un botón para actuar. */
export function CrowdAlerts() {
  const { live, state, zoneName, select } = useSala()
  const { send, pending } = useCommand()
  const [dispatch] = useDispatchPreference()
  const alerts = live?.alerts ?? []
  if (alerts.length === 0) return null

  async function report(a: CrowdAlert) {
    const result = await send({
      type: 'create_incident',
      text: `Aglomeración en ${zoneName(a.zone_id)}: ${describe(a)}`,
      zone_id: a.zone_id,
      category: 'aglomeracion',
      dispatch,
    })
    if (result) select(result.incident_id ?? null)
  }

  return (
    <ul className="shrink-0 space-y-1.5" aria-label="Alertas de aforo" aria-live="polite">
      {alerts.map((a) => {
        const known = state.incidents.find(
          (i) => i.status === 'open' && i.category === 'aglomeracion' && i.zone_id === a.zone_id,
        )
        return (
          <li
            key={a.zone_id}
            className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border-l-4 px-3 py-1.5 text-sm ${TONE[a.status]}`}
          >
            <span aria-hidden>{a.kind === 'forecast' ? '▲' : '⚠'}</span>
            <strong>{zoneName(a.zone_id)}</strong>
            <span className="text-slate-200">{describe(a)}</span>
            {a.implausible ? (
              <span className="text-amber-200">· dato poco creíble: comprobar en persona</span>
            ) : null}
            <span className="ml-auto">
              {known ? (
                <Button size="sm" onClick={() => select(known.id)}>
                  Ver aviso #{known.id}
                </Button>
              ) : (
                <Button size="sm" variant="primary" disabled={pending} onClick={() => void report(a)}>
                  {dispatch ? 'Crear aviso y enviar' : 'Crear aviso'}
                </Button>
              )}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
