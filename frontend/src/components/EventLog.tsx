import { formatClock } from '../lib/derive'
import { useSala } from './context'
import { Empty, Panel } from './ui'

export function EventLog() {
  const { state, select } = useSala()
  return (
    <Panel title="Registro">
      {state.events.length === 0 ? (
        <Empty>Aún no hay actividad.</Empty>
      ) : (
        <ol className="space-y-1 px-3 py-2">
          {state.events.slice(0, 80).map((e) => (
            <li key={e.id} className="text-xs leading-relaxed">
              <span className="mr-1.5 font-mono text-slate-500">{formatClock(e.at)}</span>
              {e.incident_id ? (
                <button
                  type="button"
                  className="mr-1 font-semibold text-sky-300 hover:underline"
                  onClick={() => select(e.incident_id)}
                >
                  #{e.incident_id}
                </button>
              ) : null}
              <span className="text-slate-300">{e.summary}</span>
              <span className="text-slate-600"> · {e.operator}</span>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  )
}
