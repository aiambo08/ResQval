import { useQuery } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import type { Assignment, AssignmentAction, Incident, Role } from '../api/types'
import { useCommand } from '../hooks/live'
import { api } from '../lib/api'
import { formatAgo, formatClock, formatCountdown, isActive, mapLink, needsCall } from '../lib/derive'
import {
  ASSIGNMENT_LABEL,
  ASSIGNMENT_STYLE,
  CATEGORY_LABEL,
  CLOSE_LABEL,
  ROLE_LABEL,
  SEVERITY_LABEL,
  SEVERITY_STYLE,
} from '../lib/labels'
import { formatEta } from '../lib/plan'
import { useSala } from './context'
import { CloseIncidentDialog, EditIncidentDialog, ProposeApprovalDialog } from './IncidentDialogs'
import { useToast } from './toast'
import { Badge, Button, Empty, inputClass, Panel } from './ui'

export function IncidentDetail({ incident }: { incident: Incident | null }) {
  if (!incident) {
    return (
      <Panel title="Detalle">
        <Empty>Selecciona un aviso de la cola o crea uno nuevo (tecla N).</Empty>
      </Panel>
    )
  }
  return <Detail key={incident.id} incident={incident} />
}

function Detail({ incident }: { incident: Incident }) {
  const { state, now, zoneName, plan, select, setPlacing } = useSala()
  const { send, pending } = useCommand()
  const [dialog, setDialog] = useState<'edit' | 'close' | 'grave' | null>(null)
  const open = incident.status === 'open'
  const assignments = state.assignments.filter((a) => a.incident_id === incident.id)
  const timeline = state.events.filter((e) => e.incident_id === incident.id)

  async function reopen() {
    await send(
      { type: 'reopen_incident', incident_id: incident.id, expected_version: incident.version },
      `Aviso #${incident.id} reabierto`,
    )
  }

  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          Aviso #{incident.id}
          <Badge className={SEVERITY_STYLE[incident.severity]}>{SEVERITY_LABEL[incident.severity]}</Badge>
          {incident.life_threat ? (
            <Badge className="bg-red-950 text-red-200 ring-1 ring-red-700">Riesgo vital</Badge>
          ) : null}
          {incident.source === 'telegram' ? (
            <Badge className="bg-sky-950 text-sky-200 ring-1 ring-sky-800">Telegram</Badge>
          ) : null}
          {!open && incident.close_reason ? (
            <Badge className="bg-slate-800 text-slate-300">
              Cerrado · {CLOSE_LABEL[incident.close_reason]}
              {incident.duplicate_of ? ` de #${incident.duplicate_of}` : ''}
            </Badge>
          ) : null}
        </span>
      }
      actions={
        <div className="flex gap-1">
          {open ? (
            <>
              <Button size="sm" onClick={() => setDialog('edit')}>
                Corregir
              </Button>
              <Button size="sm" onClick={() => setDialog('grave')}>
                Acción grave
              </Button>
              <Button size="sm" variant="danger" onClick={() => setDialog('close')}>
                Cerrar
              </Button>
            </>
          ) : (
            <Button size="sm" onClick={reopen} disabled={pending}>
              Reabrir
            </Button>
          )}
          <Button size="sm" variant="ghost" aria-label="Cerrar el detalle" onClick={() => select(null)}>
            ✕
          </Button>
        </div>
      }
    >
      <div className="space-y-5 p-4">
        <section>
          <p className="text-base whitespace-pre-wrap text-slate-100">{incident.text}</p>
          <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
            <div>
              <dt className="text-xs text-slate-500">Categoría</dt>
              <dd>{CATEGORY_LABEL[incident.category]}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Zona</dt>
              <dd className={incident.zone_id ? '' : 'text-amber-300'}>
                {incident.zone_id ? zoneName(incident.zone_id) : 'Sin confirmar'}
                {incident.location_detail ? ` · ${incident.location_detail}` : ''}
                {incident.latitude != null && incident.longitude != null ? (
                  <>
                    {' · '}
                    <a
                      className="text-sky-300 hover:underline"
                      href={mapLink(incident.latitude, incident.longitude)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      ver en el mapa
                    </a>
                  </>
                ) : null}
                {open && plan ? (
                  <button
                    type="button"
                    className="block text-xs text-sky-300 hover:underline"
                    onClick={() => setPlacing(incident.id)}
                  >
                    {incident.x != null ? 'Mover en el plano' : 'Marcar el punto en el plano'}
                  </button>
                ) : null}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Recibido</dt>
              <dd>
                {formatClock(incident.created_at)} ({formatAgo(incident.created_at, now)})
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Avisa</dt>
              <dd>
                {incident.reporter || '—'}
                {incident.reporter_on_telegram ? (
                  <span className="block text-xs text-slate-500">recibe acuse y cierre en su chat</span>
                ) : null}
              </dd>
            </div>
          </dl>
          {incident.triage ? (
            <p className="mt-2 text-xs text-slate-500">Triaje: {incident.triage.explanation}</p>
          ) : null}
        </section>

        {open ? <Coverage incident={incident} /> : null}

        <section>
          <h3 className="mb-2 text-sm font-semibold text-slate-200">Asignaciones</h3>
          {assignments.length === 0 ? (
            <p className="text-sm text-slate-500">Nadie asignado todavía.</p>
          ) : (
            <ul className="space-y-2">
              {[...assignments]
                .sort((a, b) => Number(isActive(b)) - Number(isActive(a)) || b.id - a.id)
                .map((a) => (
                  <AssignmentRow key={a.id} assignment={a} />
                ))}
            </ul>
          )}
        </section>

        <section>
          <h3 className="mb-2 text-sm font-semibold text-slate-200">Historial</h3>
          <NoteForm incidentId={incident.id} />
          <ol className="mt-3 space-y-1.5 border-l border-slate-800 pl-3">
            {timeline.map((e) => (
              <li key={e.id} className="text-sm">
                <span className="mr-2 font-mono text-xs text-slate-500">{formatClock(e.at)}</span>
                <span className={e.kind === 'incident.note' ? 'text-slate-100' : 'text-slate-300'}>
                  {e.kind === 'incident.note' ? '📝 ' : ''}
                  {e.summary}
                </span>
                <span className="ml-2 text-xs text-slate-500">— {e.operator}</span>
              </li>
            ))}
          </ol>
        </section>
      </div>

      <EditIncidentDialog incident={incident} open={dialog === 'edit'} onClose={() => setDialog(null)} />
      <CloseIncidentDialog incident={incident} open={dialog === 'close'} onClose={() => setDialog(null)} />
      <ProposeApprovalDialog incident={incident} open={dialog === 'grave'} onClose={() => setDialog(null)} />
    </Panel>
  )
}

function Coverage({ incident }: { incident: Incident }) {
  const toast = useToast()
  const { state, zoneName } = useSala()
  const { send, pending } = useCommand()
  const candidates = useQuery({
    queryKey: ['candidates', incident.id, state.revision],
    queryFn: () => api.candidates(incident.id),
    placeholderData: (previous) => previous,
  })
  const roles = Object.entries(incident.coverage) as [Role, (typeof incident.coverage)[string]][]

  async function offerNearest() {
    const result = await send({ type: 'offer_nearest', incident_id: incident.id })
    if (result?.offered) {
      toast(
        result.offered === 1 ? 'Tarea ofrecida a quien antes llega' : `${result.offered} tareas ofrecidas a quienes antes llegan`,
        'success',
      )
    }
  }

  async function offer(actorId: number, role: Role, name: string) {
    await send(
      { type: 'offer', incident_id: incident.id, actor_id: actorId, role },
      `Tarea ofrecida a ${name}`,
    )
  }

  return (
    <section>
      <h3 className="mb-2 text-sm font-semibold text-slate-200">Cobertura</h3>
      {roles.length === 0 ? (
        <p className="text-sm text-slate-500">No hay necesidades definidas: corrige el aviso.</p>
      ) : (
        <div className="flex flex-wrap gap-2">
          {roles.map(([role, cov]) => {
            const missing = Math.max(0, cov.needed - cov.committed - cov.offered - cov.done)
            return (
              <div
                key={role}
                className={`rounded-md px-2.5 py-1.5 text-sm ring-1 ${
                  missing > 0 ? 'bg-red-950/40 ring-red-800' : 'bg-slate-800/60 ring-slate-700'
                }`}
              >
                <span className="font-medium">{ROLE_LABEL[role]}</span>{' '}
                <span className="text-slate-300">
                  {cov.committed}/{cov.needed} confirmados
                </span>
                {cov.done ? <span className="text-emerald-300"> · {cov.done} terminada(s)</span> : null}
                {cov.offered ? <span className="text-amber-300"> · {cov.offered} pendiente(s)</span> : null}
                {missing > 0 ? <span className="text-red-300"> · faltan {missing}</span> : null}
                {cov.needed < cov.committed + cov.offered + cov.done ? (
                  <span className="text-slate-400">
                    {' '}
                    · sobra(n) {cov.committed + cov.offered + cov.done - cov.needed}
                  </span>
                ) : null}
              </div>
            )
          })}
        </div>
      )}
      {incident.uncovered > 0 ? (
        <div className="mt-3">
          {candidates.data?.length ? (
            <Button variant="primary" className="mb-3 w-full" disabled={pending} onClick={() => void offerNearest()}>
              ⚡ Enviar a quien antes llega
              {candidates.data[0].eta_seconds != null ? (
                <span className="font-normal">
                  · {candidates.data[0].name}, {formatEta(candidates.data[0].eta_seconds)}
                </span>
              ) : null}
            </Button>
          ) : null}
          <p className="mb-1 text-xs text-slate-400">O elige tú (ordenado por tiempo de llegada):</p>
          {candidates.data && candidates.data.length === 0 ? (
            <p className="text-sm text-amber-300">
              No hay nadie libre con ese rol. Libera a alguien o pide refuerzos.
            </p>
          ) : (
            <ul className="flex flex-wrap gap-2">
              {(candidates.data ?? []).map((c) => (
                <li key={`${c.actor_id}-${c.role}`}>
                  <Button size="sm" disabled={pending} onClick={() => offer(c.actor_id, c.role, c.name)}>
                    {c.name}
                    <span className="font-normal opacity-80">
                      · {ROLE_LABEL[c.role]}
                      {c.zone_id ? ` · ${zoneName(c.zone_id)}` : ''}
                      {c.eta_seconds != null ? ` · ${formatEta(c.eta_seconds)}` : ' · sin ubicar'}
                      {c.eta_source === 'live' ? ' ◉' : ''}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </section>
  )
}

const ACTIONS: Partial<Record<Assignment['status'], AssignmentAction[]>> = {
  offered: ['accept', 'decline', 'cancel'],
  accepted: ['en_route', 'arrive', 'decline', 'cancel'],
  en_route: ['en_route', 'arrive', 'cancel'],
  on_scene: ['complete', 'cancel'],
}

const ACTION_LABEL: Record<AssignmentAction, string> = {
  accept: 'Ha aceptado',
  decline: 'No puede',
  en_route: 'En camino…',
  arrive: 'Ha llegado',
  complete: 'Terminado',
  cancel: 'Cancelar',
}

const DELIVERY: Record<NonNullable<Assignment['delivery']>, [string, string]> = {
  pending: ['text-amber-300', 'enviando por Telegram…'],
  sent: ['text-sky-300', 'avisado por Telegram'],
  failed: ['text-red-300', 'Telegram: no se pudo entregar'],
}

function AssignmentRow({ assignment: a }: { assignment: Assignment }) {
  const { now, state, live } = useSala()
  const spot = live?.staff.find((s) => s.actor_id === a.actor_id && s.incident_id === a.incident_id)
  const arrival = isActive(a) && a.status !== 'on_scene' ? formatEta(spot?.eta_seconds) : null
  const phone = state.actors.find((actor) => actor.id === a.actor_id)?.phone
  const { send, pending } = useCommand()
  const [eta, setEta] = useState<string | null>(null)
  const actions = ACTIONS[a.status] ?? []

  async function run(action: AssignmentAction, eta_minutes?: number) {
    const result = await send({
      type: 'update_assignment',
      assignment_id: a.id,
      expected_version: a.version,
      action,
      eta_minutes: eta_minutes ?? null,
    })
    if (result) setEta(null)
  }

  function submitEta(event: FormEvent) {
    event.preventDefault()
    const minutes = Number(eta)
    if (Number.isFinite(minutes) && minutes >= 0) void run('en_route', minutes)
  }

  return (
    <li className="rounded-md border border-slate-800 bg-slate-950/50 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{a.actor_name}</span>
        <span className="text-xs text-slate-400">{ROLE_LABEL[a.role]}</span>
        <Badge className={ASSIGNMENT_STYLE[a.status]}>{ASSIGNMENT_LABEL[a.status]}</Badge>
        {a.status === 'offered' && a.expires_at ? (
          <span className="text-xs text-amber-300">caduca en {formatCountdown(a.expires_at, now)}</span>
        ) : null}
        {a.status === 'en_route' && a.eta_minutes != null && a.en_route_at ? (
          <span className="text-xs text-indigo-300">
            ETA {a.eta_minutes} min (≈ {formatClock(a.en_route_at + a.eta_minutes * 60)})
          </span>
        ) : null}
        {arrival ? (
          <span className="text-xs font-semibold text-emerald-300">
            Llega en {arrival}
            {spot?.source === 'live' ? ' (posición en vivo)' : ' (desde su zona habitual)'}
          </span>
        ) : null}
        {a.end_reason ? <span className="text-xs text-slate-500">· {a.end_reason}</span> : null}
        <span className="ml-auto text-xs text-slate-500">
          {a.auto ? 'oferta automática · ' : ''}ofrecida {formatAgo(a.offered_at, now)}
        </span>
      </div>
      {a.channel === 'telegram' ? (
        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
          {a.delivery ? <span className={DELIVERY[a.delivery][0]}>{DELIVERY[a.delivery][1]}</span> : null}
          {a.reminded_at && a.status === 'offered' ? (
            <span className="text-amber-300">· recordatorio enviado {formatAgo(a.reminded_at, now)}</span>
          ) : null}
        </div>
      ) : null}
      {needsCall(a) ? (
        <p className="mt-1.5 rounded bg-amber-950/50 px-2 py-1 text-xs text-amber-200 ring-1 ring-amber-800">
          No respondió por Telegram: confirma por teléfono
          {phone ? (
            <>
              {' '}
              <a className="font-semibold underline" href={`tel:${phone}`}>
                📞 {phone}
              </a>
            </>
          ) : (
            ' (sin teléfono registrado)'
          )}
          .
        </p>
      ) : null}
      {actions.length > 0 ? (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {actions.map((action) =>
            action === 'en_route' ? (
              eta === null ? (
                <Button key={action} size="sm" onClick={() => setEta(String(a.eta_minutes ?? 5))}>
                  {a.status === 'en_route' ? 'Actualizar ETA' : ACTION_LABEL[action]}
                </Button>
              ) : (
                <form key={action} onSubmit={submitEta} className="flex items-center gap-1">
                  <input
                    type="number"
                    min={0}
                    max={240}
                    autoFocus
                    aria-label="Minutos estimados de llegada"
                    className={`${inputClass} w-20 py-1`}
                    value={eta}
                    onChange={(e) => setEta(e.target.value)}
                  />
                  <span className="text-xs text-slate-400">min</span>
                  <Button type="submit" size="sm" variant="primary" disabled={pending}>
                    OK
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setEta(null)}>
                    ✕
                  </Button>
                </form>
              )
            ) : (
              <Button
                key={action}
                size="sm"
                variant={action === 'cancel' || action === 'decline' ? 'ghost' : action === 'complete' || action === 'arrive' ? 'success' : 'secondary'}
                disabled={pending}
                onClick={() => run(action)}
              >
                {ACTION_LABEL[action]}
              </Button>
            ),
          )}
        </div>
      ) : null}
    </li>
  )
}

function NoteForm({ incidentId }: { incidentId: number }) {
  const { send, pending } = useCommand()
  const [text, setText] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!text.trim()) return
    const result = await send({ type: 'add_note', incident_id: incidentId, text: text.trim() })
    if (result) setText('')
  }

  return (
    <form onSubmit={submit} className="flex gap-2">
      <input
        className={inputClass}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Añadir nota: nueva información, llamada recibida, decisión…"
        aria-label="Nota"
      />
      <Button type="submit" disabled={pending || !text.trim()}>
        Añadir
      </Button>
    </form>
  )
}
