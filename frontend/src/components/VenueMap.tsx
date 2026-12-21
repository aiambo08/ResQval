import { useEffect, useMemo, useState } from 'react'
import type { Actor, CrowdAlert, Incident, StaffLive } from '../api/types'
import { useCommand } from '../hooks/live'
import { actorState, incidentPhase, PHASE_LABEL } from '../lib/derive'
import { CATEGORY_LABEL, ROLE_LABEL, SEVERITY_LABEL } from '../lib/labels'
import {
  formatDensity,
  formatEta,
  HEAT_RAMP,
  heatEdges,
  heatPaths,
  type Plan,
  type ViewMode,
  type XY,
} from '../lib/plan'
import { useSala } from './context'
import { type Overlay, PlanCanvas, type PlanPoint } from './PlanCanvas'
import { QuickReportPopup } from './QuickReportPopup'
import { Button } from './ui'

const SEVERITY_FILL: Record<number, string> = { 1: '#475569', 2: '#0369a1', 3: '#b45309', 4: '#dc2626' }
const STAFF_FILL = { free: '#0aac23', offered: '#fbb315', busy: '#efefef', unavailable: '#64748b' }
const STAFF_INK = { free: '#ffffff', offered: '#0b0b0b', busy: '#0b0b0b', unavailable: '#ffffff' }
const ROLE_LETTER = { sanitario: '✚', seguridad: 'S', bomberos: 'B', tecnico: 'T', staff: 'A' } as const
const ALERT_COLOR = { critical: '#ef4444', high: '#f18a59', dense: '#fbb315' } as const

/** Plano del recinto con el público, el personal y los avisos. Un clic registra un aviso ahí. */
export function VenueMap({
  plan,
  selected,
  onManual,
  onVenue,
}: {
  plan: Plan
  selected: Incident | null
  onManual: (point: PlanPoint) => void
  onVenue: () => void
}) {
  const { state, live, session, placing, setPlacing } = useSala()
  const { send } = useCommand()
  const [mode, setMode] = useState<ViewMode>('2d')
  const [level, setLevel] = useState(() => defaultLevel(plan))
  const [layers, setLayers] = useState({ heat: true, staff: true })
  const [hover, setHover] = useState<PlanPoint | null>(null)
  const [picked, setPicked] = useState<PlanPoint | null>(null)

  const open = state.incidents.filter((i) => i.status === 'open')
  const spots = incidentSpots(plan, open)
  const selectedSpot = selected ? spots.get(selected.id) : undefined
  const selectedLevel = selectedSpot?.level

  // Al elegir un aviso, el plano va a su planta.
  const [followed, setFollowed] = useState<number | null>(null)
  if (selected && selected.id !== followed && selectedLevel !== undefined) {
    setFollowed(selected.id)
    setLevel(selectedLevel)
  }

  useEffect(() => {
    if (placing === null) return
    const cancel = (e: KeyboardEvent) => e.key === 'Escape' && setPlacing(null)
    window.addEventListener('keydown', cancel)
    return () => window.removeEventListener('keydown', cancel)
  }, [placing, setPlacing])

  async function pick(point: PlanPoint) {
    setHover(null)
    if (placing === null) {
      setPicked(point)
      return
    }
    const incident = state.incidents.find((i) => i.id === placing)
    setPlacing(null)
    if (!incident) return
    await send(
      {
        type: 'update_incident',
        incident_id: incident.id,
        expected_version: incident.version,
        x: point.x,
        y: point.y,
        level: point.level,
        zone_id: point.zone.id,
      },
      `Aviso #${incident.id} situado en ${point.zone.name}`,
    )
  }

  const alerts = live?.alerts ?? []
  const alertOf = new Map(alerts.map((a) => [a.zone_id, a]))
  const edges = useMemo(() => heatEdges(plan.densityLimits), [plan])
  const cells = live?.cells
  const cellSize = live?.cell_size ?? 5
  const visible = (l: number) => mode === '3d' || l === level

  const heat = (o: Overlay, l: number) =>
    layers.heat && cells ? (
      <HeatLayer o={o} cells={cells} size={cellSize} edges={edges} level={l} />
    ) : null

  return (
    <section
      className="relative flex min-h-80 flex-col overflow-hidden rounded-lg border border-slate-800 bg-slate-950"
      aria-label="Plano del recinto"
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-800 bg-slate-900/60 px-3 py-1.5">
        <h2 className="mr-1 text-sm font-semibold">Plano</h2>
        <Segmented
          label="Vista"
          options={[
            ['2d', '2D'],
            ['3d', '3D'],
          ]}
          value={mode}
          onChange={(m) => {
            setMode(m)
            setPicked(null)
          }}
        />
        {plan.levels.length > 1 ? (
          <Segmented
            label="Planta"
            options={plan.levels.map((l) => {
              const n = [...spots.values()].filter((s) => s.level === l.id).length
              return [l.id, n ? `${l.name} (${n} ${n === 1 ? 'aviso' : 'avisos'})` : l.name] as const
            })}
            value={level}
            onChange={(l) => {
              setLevel(l)
              setPicked(null)
            }}
          />
        ) : null}
        <div className="ml-auto flex items-center gap-3 text-xs text-slate-300">
          {(
            [
              ['heat', 'Calor'],
              ['staff', 'Personal'],
            ] as const
          ).map(([key, label]) => (
            <label key={key} className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={layers[key]}
                onChange={(e) => setLayers((s) => ({ ...s, [key]: e.target.checked }))}
              />
              {label}
            </label>
          ))}
          {session.role === 'director' ? (
            <Button size="sm" variant="ghost" onClick={onVenue}>
              Recinto
            </Button>
          ) : null}
        </div>
      </header>

      <div className="relative min-h-0 flex-1">
        <PlanCanvas
          plan={plan}
          mode={mode}
          level={level}
          under={heat}
          picking={placing !== null}
          onPick={(point) => void pick(point)}
          onHover={setHover}
          zoneStroke={(zone) => {
            const alert = alertOf.get(zone.id)
            if (!alert) return null
            return { color: ALERT_COLOR[alert.status], dash: alert.kind === 'forecast' ? '6 4' : undefined }
          }}
          over={(o) => (
            <>
              {layers.staff && live ? (
                <StaffLayer o={o} plan={plan} spots={spots} visible={visible} />
              ) : null}
              {alerts.map((a) => {
                const zone = plan.byId.get(a.zone_id)
                return zone && visible(zone.level) ? (
                  <AlertBadge key={a.zone_id} o={o} alert={a} at={zone.anchor} level={zone.level} />
                ) : null
              })}
              <IncidentLayer o={o} incidents={open} spots={spots} visible={visible} selected={selected?.id} />
            </>
          )}
        />

        {live?.simulated ? (
          <p className="pointer-events-none absolute top-2 right-2 rounded bg-amber-400 px-2 py-0.5 text-xs font-bold text-slate-950">
            DATOS SIMULADOS
          </p>
        ) : null}
        {placing !== null ? (
          <p className="absolute top-2 left-2 rounded bg-sky-700 px-2 py-1 text-xs font-medium text-white">
            Pulsa en el plano dónde está el aviso #{placing} (Esc para cancelar)
          </p>
        ) : null}
        {hover && !picked ? <ZoneTooltip point={hover} /> : null}
        {picked ? (
          <QuickReportPopup
            point={picked}
            onClose={() => setPicked(null)}
            onManual={() => {
              setPicked(null)
              onManual(picked)
            }}
          />
        ) : null}
        <div className="pointer-events-none absolute bottom-2 left-2 space-y-1">
          {layers.heat ? <HeatLegend edges={edges} /> : null}
          {plan.approximate || plan.attribution ? (
            <p className="max-w-md rounded bg-slate-950/80 px-1.5 py-0.5 text-[10px] text-slate-400">
              {plan.approximate ? 'Sectores aproximados, no son el plano oficial. ' : ''}
              {plan.attribution}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  )
}

function defaultLevel(plan: Plan): number {
  return plan.levels.some((l) => l.id === 0) ? 0 : (plan.levels[0]?.id ?? 0)
}

function Segmented<T extends string | number>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: readonly (readonly [T, string])[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="flex rounded-md ring-1 ring-slate-700">
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          aria-pressed={key === value}
          onClick={() => onChange(key)}
          className={`px-2 py-0.5 text-xs first:rounded-l-md last:rounded-r-md ${
            key === value ? 'bg-sky-700 text-white' : 'text-slate-300 hover:bg-slate-800'
          }`}
        >
          {text}
        </button>
      ))}
    </div>
  )
}

function HeatLayer({
  o,
  cells,
  size,
  edges,
  level,
}: {
  o: Overlay
  cells: [number, number, number, number][]
  size: number
  edges: number[]
  level: number
}) {
  const mine = useMemo(() => cells.filter((c) => c[0] === level), [cells, level])
  const paths = useMemo(() => heatPaths(o.p, mine, size, edges), [o.p, mine, size, edges])
  return paths.map((h) => <path key={h.bucket} d={h.d} fill={HEAT_RAMP[h.bucket]} fillOpacity={0.9} />)
}

function HeatLegend({ edges }: { edges: number[] }) {
  const ramp = HEAT_RAMP.slice(HEAT_RAMP.length - 1 - edges.length)
  return (
    <div className="w-fit rounded bg-slate-950/80 px-2 py-1 text-[10px] text-slate-300">
      <p className="mb-0.5">Personas/m²</p>
      <div className="flex">
        {ramp.map((color, i) => (
          <div key={color} className="w-8">
            <div className="h-2" style={{ background: color }} />
            <span className="block -translate-x-1 tabular-nums">
              {i === 0 ? '' : edges[i - 1].toLocaleString('es-ES')}
              {i === ramp.length - 1 ? '+' : ''}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

interface Spot {
  at: XY
  level: number
  /** Puesto dentro de los que comparten punto, para no taparse. */
  slot: number
}

function incidentSpots(plan: Plan, incidents: Incident[]): Map<number, Spot> {
  const spots = new Map<number, Spot>()
  const taken = new Map<string, number>()
  for (const i of incidents) {
    const zone = i.zone_id ? plan.byId.get(i.zone_id) : undefined
    const exact = i.x != null && i.y != null
    if (!exact && !zone) continue
    const at: XY = exact ? [i.x as number, i.y as number] : zone!.anchor
    const level = exact ? (i.level ?? 0) : zone!.level
    const key = `${level}:${at[0].toFixed(0)}:${at[1].toFixed(0)}`
    const slot = taken.get(key) ?? 0
    taken.set(key, slot + 1)
    spots.set(i.id, { at, level, slot })
  }
  return spots
}

function IncidentLayer({
  o: { p, u },
  incidents,
  spots,
  visible,
  selected,
}: {
  o: Overlay
  incidents: Incident[]
  spots: Map<number, Spot>
  visible: (level: number) => boolean
  selected: number | undefined
}) {
  const { select, state } = useSala()
  const drawn = incidents.filter((i) => {
    const spot = spots.get(i.id)
    return spot && visible(spot.level)
  })
  // El elegido se dibuja el último: queda por encima.
  drawn.sort((a, b) => Number(a.id === selected) - Number(b.id === selected) || a.severity - b.severity)
  return drawn.map((i) => {
    const { at, level, slot } = spots.get(i.id)!
    const [x, y] = p.point(at[0], at[1], level)
    const phase = incidentPhase(i, state.assignments)
    const label = `#${i.id}`
    const w = label.length * 7 + 12
    return (
      <g
        key={i.id}
        transform={`translate(${x} ${y}) scale(${u}) translate(${slot * (w + 4)} 0)`}
        className="cursor-pointer"
        role="button"
        tabIndex={0}
        aria-label={`Aviso ${label}: ${i.text}. ${PHASE_LABEL[phase]}`}
        onPointerDown={(e) => e.stopPropagation()}
        onClick={() => select(i.id)}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && select(i.id)}
      >
        <title>
          {`${CATEGORY_LABEL[i.category]} · ${SEVERITY_LABEL[i.severity]} · ${PHASE_LABEL[phase]}\n${i.text}`}
        </title>
        {i.uncovered > 0 && i.severity >= 3 ? (
          <circle r={16} cy={-20} fill="none" stroke={SEVERITY_FILL[i.severity]} strokeWidth={3}>
            <animate attributeName="r" values="12;30" dur="1.4s" repeatCount="indefinite" />
            <animate attributeName="opacity" values="1;0" dur="1.4s" repeatCount="indefinite" />
          </circle>
        ) : null}
        <path
          d={`M0 0L-5 -10H${-w / 2 + 4}a4 4 0 0 1 -4 -4V-26a4 4 0 0 1 4 -4H${w / 2 - 4}a4 4 0 0 1 4 4V-14a4 4 0 0 1 -4 4H5Z`}
          fill={SEVERITY_FILL[i.severity]}
          stroke={i.id === selected ? '#ffffff' : '#0b1220'}
          strokeWidth={2}
        />
        <text y={-19.5} textAnchor="middle" dominantBaseline="central" fontSize={12} fontWeight={700} fill="#fff">
          {label}
        </text>
      </g>
    )
  })
}

function StaffLayer({
  o: { p, u },
  plan,
  spots,
  visible,
}: {
  o: Overlay
  plan: Plan
  spots: Map<number, Spot>
  visible: (level: number) => boolean
}) {
  const { state, live } = useSala()
  const actors = new Map(state.actors.map((a) => [a.id, a]))
  const waiting = new Map<string, number>()
  const nodes = []
  for (const s of live?.staff ?? []) {
    const actor = actors.get(s.actor_id)
    if (!actor || s.source === 'outside' || !visible(s.level)) continue
    const [x, y] = p.point(s.x, s.y, s.level)
    // Quienes coinciden en pantalla se ponen en fila para que se vea a todos.
    const place = `${s.source}:${Math.round(x / u / 20)}:${Math.round(y / u / 20)}`
    const shift = waiting.get(place) ?? 0
    waiting.set(place, shift + 1)
    const target = s.incident_id != null ? spots.get(s.incident_id) : undefined
    const heading = target && s.eta_seconds != null && (visible(target.level) || p.mode === '3d')
    const [tx, ty] = target ? p.point(target.at[0], target.at[1], target.level) : [x, y]
    nodes.push(
      <g key={s.actor_id}>
        {heading ? (
          <line
            x1={x}
            y1={y}
            x2={tx}
            y2={ty}
            stroke="#efefef"
            strokeOpacity={0.7}
            strokeWidth={1.5 * u}
            strokeDasharray={`${4 * u} ${4 * u}`}
          />
        ) : null}
        <StaffMarker
          staff={s}
          // Junto al aviso ya no hace falta decir cuánto le queda.
          label={Math.hypot(tx - x, ty - y) / u > 30}
          actor={actor}
          transform={`translate(${x} ${y}) scale(${u}) translate(${shift * 20} ${s.source === 'zone' ? 18 : 0})`}
          zoneName={s.zone_id ? (plan.byId.get(s.zone_id)?.name ?? '') : ''}
        />
      </g>,
    )
  }
  return <g>{nodes}</g>
}

function StaffMarker({
  staff,
  label,
  actor,
  transform,
  zoneName,
}: {
  staff: StaffLive
  label: boolean
  actor: Actor
  transform: string
  zoneName: string
}) {
  const { state } = useSala()
  const status = actorState(actor, state.assignments)
  const live = staff.source === 'live'
  const eta = formatEta(staff.eta_seconds)
  return (
    <g transform={transform}>
      <title>
        {`${actor.name} · ${actor.roles.map((r) => ROLE_LABEL[r]).join(', ')}\n${zoneName}${
          live ? '' : ' (zona habitual, sin posición en vivo)'
        }${eta ? `\nLlega en ${eta}` : ''}`}
      </title>
      <rect
        x={-8}
        y={-8}
        width={16}
        height={16}
        rx={4}
        fill={live ? STAFF_FILL[status] : '#0b1220'}
        stroke={live ? '#0b1220' : STAFF_FILL[status]}
        strokeWidth={2}
      />
      <text
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={10}
        fontWeight={700}
        fill={live ? STAFF_INK[status] : '#efefef'}
      >
        {ROLE_LETTER[actor.roles[0]]}
      </text>
      {eta && label && staff.incident_id != null ? (
        <text x={12} y={4} fontSize={11} fontWeight={600} fill="#fff" stroke="#0b1220" strokeWidth={3} paintOrder="stroke">
          {actor.name.split(' ')[0]} {eta}
        </text>
      ) : null}
    </g>
  )
}

function AlertBadge({ o: { p, u }, alert, at, level }: { o: Overlay; alert: CrowdAlert; at: XY; level: number }) {
  const [x, y] = p.point(at[0], at[1], level)
  const text =
    alert.kind === 'forecast'
      ? `▲ límite en ${Math.max(1, Math.round(alert.minutes_to_limit ?? 0))} min`
      : alert.kind === 'capacity'
        ? '⚠ aforo completo'
        : `⚠ ${formatDensity(alert.peak)}/m²`
  const w = text.length * 6.4 + 12
  return (
    <g transform={`translate(${x} ${y}) scale(${u}) translate(0 22)`} pointerEvents="none">
      <rect x={-w / 2} y={-9} width={w} height={18} rx={4} fill="#0b1220" stroke={ALERT_COLOR[alert.status]} strokeWidth={1.5} />
      <text textAnchor="middle" dominantBaseline="central" fontSize={11} fontWeight={600} fill="#fff">
        {text}
      </text>
    </g>
  )
}

function ZoneTooltip({ point }: { point: PlanPoint }) {
  const { live } = useSala()
  const z = live?.zones.find((s) => s.id === point.zone.id)
  return (
    <div
      className="pointer-events-none absolute z-10 rounded-md border border-slate-700 bg-slate-900/95 px-2.5 py-1.5 text-xs shadow-lg"
      style={{ left: point.left + 14, top: Math.max(4, point.top - 20) }}
    >
      <p className="font-semibold text-slate-100">{point.zone.name}</p>
      {z && live && live.people > 0 ? (
        <p className="text-slate-300">
          {z.count.toLocaleString('es-ES')} personas
          {z.capacity_ratio != null ? ` · ${Math.round(z.capacity_ratio * 100)} % del aforo` : ''}
          <br />
          punto más lleno: {formatDensity(z.peak)}/m²
          {Math.abs(z.rate) >= 5 ? ` · ${z.rate > 0 ? '+' : '−'}${Math.abs(Math.round(z.rate))}/min` : ''}
        </p>
      ) : (
        <p className="text-slate-400">Pulsa para avisar aquí</p>
      )}
    </div>
  )
}
