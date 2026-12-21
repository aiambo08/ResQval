import { useState } from 'react'
import type { ZoneLive } from '../api/types'
import { api } from '../lib/api'
import { formatClock } from '../lib/derive'
import { formatDensity } from '../lib/plan'
import { useSala } from './context'
import { useToast } from './toast'
import { Button, Empty } from './ui'

const STATUS: Record<ZoneLive['status'], [string, string, string]> = {
  critical: ['⚠', 'Crítica', 'text-red-300'],
  high: ['⚠', 'Alta', 'text-orange-300'],
  dense: ['●', 'Densa', 'text-amber-300'],
  ok: ['', 'Normal', 'text-slate-400'],
}
const RANK = { critical: 0, high: 1, dense: 2, ok: 3 } as const

const QUALITY: [string, string][] = [
  ['duplicate', 'Repetidas (reenvíos)'],
  ['late', 'Llegadas fuera de orden'],
  ['jump', 'Saltos imposibles, en espera'],
  ['inaccurate', 'Demasiado imprecisas'],
  ['stale', 'Caducadas'],
  ['future', 'Con la hora adelantada'],
  ['invalid', 'Ilegibles o sin señal'],
]

/** Aforo: total, evolución, tabla por zona y calidad de los datos que entran. */
export function CrowdPanel() {
  const { live, state, session, zoneName, plan } = useSala()
  const [all, setAll] = useState(false)
  const demo = session.role === 'director' && state.demo_allowed
  if (!plan) return <Empty>El recinto no tiene plano: no se puede medir el aforo por zonas.</Empty>
  if (!live) return <Empty>Sin datos en vivo.</Empty>
  const received = live.quality.received ?? 0
  if (received === 0 && live.people === 0) {
    return (
      <div>
        <Empty>
          Todavía no llega ninguna posición del público. Se reciben por la API de ingesta (lectores de
          pases, balizas o una app).
        </Empty>
        {demo ? <DemoButton running={live.simulated} /> : null}
      </div>
    )
  }

  const zones = live.zones
    .filter((z) => z.count > 0)
    .sort((a, b) => RANK[a.status] - RANK[b.status] || b.peak - a.peak)
  const shown = all ? zones : zones.slice(0, 12)
  const rejected = received - (live.quality.accepted ?? 0)

  return (
    <div className="space-y-4 p-3">
      <div>
        <p className="text-3xl leading-none font-semibold">{live.people.toLocaleString('es-ES')}</p>
        <p className="mt-1 text-xs text-slate-400">
          personas dentro
          {live.outside ? ` · ${live.outside.toLocaleString('es-ES')} fuera del recinto` : ''}
          {live.silent ? ` · ${live.silent.toLocaleString('es-ES')} pases sin señal` : ''}
        </p>
        <Sparkline points={live.history} />
      </div>

      <table className="w-full text-xs">
        <thead className="text-left text-slate-400">
          <tr className="border-b border-slate-800">
            <th className="py-1 font-medium">Zona</th>
            <th className="py-1 text-right font-medium">Personas</th>
            <th className="py-1 text-right font-medium">Aforo</th>
            <th className="py-1 text-right font-medium" title="Personas/m² en el punto más lleno">
              Pico/m²
            </th>
            <th className="py-1 text-right font-medium">Por min</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {shown.map((z) => {
            const [icon, label, tone] = STATUS[z.status]
            return (
              <tr key={z.id} className="border-b border-slate-800/60">
                <td className="max-w-36 truncate py-1">
                  {zoneName(z.id)}
                  {z.status !== 'ok' ? (
                    <span className={`ml-1 font-medium ${tone}`}>
                      {icon} {label}
                    </span>
                  ) : null}
                </td>
                <td className="py-1 text-right">{z.count.toLocaleString('es-ES')}</td>
                <td className="py-1 text-right text-slate-400">
                  {z.capacity_ratio != null ? `${Math.round(z.capacity_ratio * 100)} %` : '—'}
                </td>
                <td className="py-1 text-right">{formatDensity(z.peak)}</td>
                <td className="py-1 text-right text-slate-400">
                  {Math.abs(z.rate) >= 1 ? `${z.rate > 0 ? '+' : '−'}${Math.abs(Math.round(z.rate))}` : '='}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {zones.length > 12 ? (
        <Button size="sm" variant="ghost" onClick={() => setAll((v) => !v)}>
          {all ? 'Ver menos' : `Ver las ${zones.length} zonas`}
        </Button>
      ) : null}

      <details className="rounded-md border border-slate-800 px-3 py-2 text-xs">
        <summary className="cursor-pointer text-slate-300">
          Calidad de los datos:{' '}
          {received ? ((100 * rejected) / received).toLocaleString('es-ES', { maximumFractionDigits: 1 }) : 0}{' '}
          % descartado
        </summary>
        <dl className="mt-2 grid grid-cols-[1fr_auto] gap-y-0.5 tabular-nums">
          <dt>Lecturas recibidas</dt>
          <dd className="text-right">{received.toLocaleString('es-ES')}</dd>
          <dt>Aceptadas</dt>
          <dd className="text-right">{(live.quality.accepted ?? 0).toLocaleString('es-ES')}</dd>
          {QUALITY.filter(([key]) => live.quality[key]).map(([key, label]) => (
            <div key={key} className="contents text-slate-400">
              <dt>{label}</dt>
              <dd className="text-right">{live.quality[key].toLocaleString('es-ES')}</dd>
            </div>
          ))}
        </dl>
      </details>

      <div className="flex flex-wrap items-center gap-2">
        <a href="/api/occupancy.csv" className="text-xs text-sky-300 hover:underline" download>
          Descargar aforo por minuto (CSV)
        </a>
      </div>
      {demo ? <DemoButton running={live.simulated} /> : null}
    </div>
  )
}

function DemoButton({ running }: { running: boolean }) {
  const toast = useToast()
  const [pending, setPending] = useState(false)
  async function toggle() {
    setPending(true)
    try {
      await api.demo(!running)
    } catch (error) {
      toast(error instanceof Error ? error.message : 'No se pudo cambiar la demostración', 'error')
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="px-3 pb-3 text-center">
      <Button size="sm" disabled={pending} onClick={() => void toggle()}>
        {running ? 'Parar la demostración' : 'Ver una demostración con público simulado'}
      </Button>
    </div>
  )
}

const W = 300
const H = 56

/** Evolución del total. Una sola serie: el título ya dice qué es, sin leyenda. */
function Sparkline({ points }: { points: [number, number][] }) {
  const [at, setAt] = useState<number | null>(null)
  if (points.length < 2) return null
  const t0 = points[0][0]
  const span = points[points.length - 1][0] - t0 || 1
  const top = Math.max(...points.map((p) => p[1])) * 1.1 || 1
  const x = (t: number) => ((t - t0) / span) * W
  const y = (n: number) => H - 2 - (n / top) * (H - 6)
  const line = points.map(([t, n]) => `${x(t).toFixed(1)} ${y(n).toFixed(1)}`).join('L')
  const current = at === null ? null : points[at]
  return (
    <div className="relative mt-2">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className="h-14 w-full"
        role="img"
        aria-label={`Evolución: de ${points[0][1]} a ${points[points.length - 1][1]} personas`}
        onPointerMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect()
          const t = t0 + ((e.clientX - rect.left) / rect.width) * span
          let best = 0
          points.forEach((p, i) => {
            if (Math.abs(p[0] - t) < Math.abs(points[best][0] - t)) best = i
          })
          setAt(best)
        }}
        onPointerLeave={() => setAt(null)}
      >
        <path d={`M0 ${H}L${line}L${W} ${H}Z`} fill="#338ced" fillOpacity={0.15} />
        <path d={`M${line}`} fill="none" stroke="#338ced" strokeWidth={2} vectorEffect="non-scaling-stroke" />
        {current ? (
          <line
            x1={x(current[0])}
            x2={x(current[0])}
            y1={0}
            y2={H}
            stroke="#94a3b8"
            vectorEffect="non-scaling-stroke"
          />
        ) : null}
      </svg>
      <p className="flex justify-between text-[10px] text-slate-500">
        <span>{formatClock(t0)}</span>
        {current ? (
          <span className="text-slate-200">
            {formatClock(current[0])} · {current[1].toLocaleString('es-ES')} personas
          </span>
        ) : null}
        <span>ahora</span>
      </p>
    </div>
  )
}
