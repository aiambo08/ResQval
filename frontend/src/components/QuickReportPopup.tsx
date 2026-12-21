import { useEffect, useRef } from 'react'
import { useCommand } from '../hooks/live'
import { useDispatchPreference } from '../lib/dispatch'
import { useSala } from './context'
import type { PlanPoint } from './PlanCanvas'
import { Button } from './ui'

/** Aviso en dos clics: punto del plano y tipo. Opcionalmente avisa ya a quien antes llega. */
export function QuickReportPopup({
  point,
  onClose,
  onManual,
}: {
  point: PlanPoint
  onClose: () => void
  onManual: () => void
}) {
  const { state, select } = useSala()
  const { send, pending } = useCommand()
  const [dispatch, setDispatch] = useDispatchPreference()
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    box.current?.querySelector('button')?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  async function report(text: string) {
    const result = await send({
      type: 'create_incident',
      text,
      zone_id: point.zone.id,
      x: point.x,
      y: point.y,
      level: point.level,
      dispatch,
    })
    if (result) {
      onClose()
      select(result.incident_id ?? null)
    }
  }

  return (
    <div
      ref={box}
      role="dialog"
      aria-label={`Nuevo aviso en ${point.zone.name}`}
      className="absolute z-20 w-72 rounded-lg border border-slate-600 bg-slate-900 p-3 shadow-2xl"
      style={{
        left: `clamp(8px, ${point.left + 12}px, calc(100% - 296px))`,
        top: `clamp(8px, ${point.top - 40}px, max(8px, calc(100% - 270px)))`,
      }}
    >
      <div className="mb-2 flex items-center justify-between">
        <p className="text-sm font-semibold">¿Qué pasa en {point.zone.name}?</p>
        <Button size="sm" variant="ghost" onClick={onClose} aria-label="Cerrar" className="order-last">
          ✕
        </Button>
      </div>
      <div className="grid grid-cols-2 gap-1.5">
        {state.quick_reports.map((q) => (
          <Button key={q.key} size="sm" disabled={pending} onClick={() => void report(q.text)} className="justify-start text-left">
            {q.label}
          </Button>
        ))}
        <Button size="sm" variant="ghost" disabled={pending} onClick={onManual} className="justify-start">
          ✏️ Describirlo…
        </Button>
      </div>
      <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
        <input type="checkbox" checked={dispatch} onChange={(e) => setDispatch(e.target.checked)} />
        Avisar ya a quien antes puede llegar
      </label>
    </div>
  )
}
