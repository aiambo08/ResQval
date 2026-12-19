import { useMemo, useState } from 'react'
import type { Actor, Role } from '../api/types'
import { useCommand } from '../hooks/live'
import { ACTOR_STATE_LABEL, type ActorState, actorState } from '../lib/derive'
import { ROLE_LABEL, ROLES } from '../lib/labels'
import { useSala } from './context'
import { Badge, Button, Empty, Field, inputClass, Modal, Panel } from './ui'

const STATE_STYLE: Record<ActorState, string> = {
  free: 'bg-emerald-900/60 text-emerald-200',
  offered: 'bg-amber-900/60 text-amber-200',
  busy: 'bg-sky-900/60 text-sky-200',
  unavailable: 'bg-slate-800 text-slate-400',
}
const ORDER: ActorState[] = ['free', 'offered', 'busy', 'unavailable']

export function StaffPanel() {
  const { state, zoneName, select } = useSala()
  const { send, pending } = useCommand()
  const [editing, setEditing] = useState<Actor | 'new' | null>(null)
  const [role, setRole] = useState<Role | ''>('')

  const rows = useMemo(
    () =>
      state.actors
        .filter((a) => !role || a.roles.includes(role))
        .map((a) => ({ actor: a, status: actorState(a, state.assignments) }))
        .sort((x, y) => ORDER.indexOf(x.status) - ORDER.indexOf(y.status)),
    [state.actors, state.assignments, role],
  )

  async function toggle(actor: Actor) {
    await send({
      type: 'update_actor',
      actor_id: actor.id,
      expected_version: actor.version,
      available: !actor.available,
    })
  }

  return (
    <Panel
      title={`Personal (${state.actors.length})`}
      actions={
        <div className="flex items-center gap-1">
          <select
            aria-label="Filtrar por rol"
            className="rounded-md border border-slate-700 bg-slate-950 px-1.5 py-1 text-xs"
            value={role}
            onChange={(e) => setRole(e.target.value as Role | '')}
          >
            <option value="">Todos</option>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </select>
          <Button size="sm" variant="primary" onClick={() => setEditing('new')}>
            + Alta
          </Button>
        </div>
      }
    >
      {rows.length === 0 ? (
        <Empty>Da de alta al personal de turno para poder asignar tareas.</Empty>
      ) : (
        <ul className="divide-y divide-slate-800">
          {rows.map(({ actor, status }) => {
            const task = state.assignments.find((a) => a.id === actor.active_assignment_id)
            return (
              <li key={actor.id} className="flex items-center gap-2 px-3 py-2 text-sm">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      className="truncate font-medium hover:underline"
                      onClick={() => setEditing(actor)}
                    >
                      {actor.name}
                    </button>
                    <Badge className={STATE_STYLE[status]}>{ACTOR_STATE_LABEL[status]}</Badge>
                  </div>
                  <div className="truncate text-xs text-slate-400">
                    {actor.roles.map((r) => ROLE_LABEL[r]).join(', ')}
                    {actor.zone_id ? ` · ${zoneName(actor.zone_id)}` : ''}
                    {task ? (
                      <>
                        {' · '}
                        <button type="button" className="text-sky-300 hover:underline" onClick={() => select(task.incident_id)}>
                          aviso #{task.incident_id}
                        </button>
                      </>
                    ) : null}
                  </div>
                </div>
                {status === 'free' || status === 'unavailable' ? (
                  <Button size="sm" variant="ghost" disabled={pending} onClick={() => toggle(actor)}>
                    {actor.available ? 'Fuera de turno' : 'Disponible'}
                  </Button>
                ) : null}
              </li>
            )
          })}
        </ul>
      )}
      <ActorDialog actor={editing} onClose={() => setEditing(null)} />
    </Panel>
  )
}

function ActorDialog({ actor, onClose }: { actor: Actor | 'new' | null; onClose: () => void }) {
  return actor ? <ActorForm actor={actor} onClose={onClose} /> : null
}

function ActorForm({ actor, onClose }: { actor: Actor | 'new'; onClose: () => void }) {
  const { state } = useSala()
  const { send, pending } = useCommand()
  const existing = actor === 'new' ? null : actor
  const [baseVersion] = useState(existing?.version ?? 1)
  const [name, setName] = useState(existing?.name ?? '')
  const [roles, setRoles] = useState<Role[]>(existing?.roles ?? [])
  const [zone, setZone] = useState(existing?.zone_id ?? '')
  const [phone, setPhone] = useState(existing?.phone ?? '')
  const isNew = existing === null

  async function submit() {
    const result =
      actor === 'new'
        ? await send(
            {
              type: 'create_actor',
              name: name.trim(),
              roles,
              zone_id: zone || null,
              phone: phone.trim() || null,
            },
            `${name.trim()} dado de alta`,
          )
        : existing
          ? await send({
              type: 'update_actor',
              actor_id: existing.id,
              expected_version: baseVersion,
              name: name.trim(),
              roles,
              ...(zone ? { zone_id: zone } : { clear_zone: existing.zone_id !== null }),
              phone: phone.trim(),
            }, undefined, { onConflict: onClose })
          : null
    if (result) onClose()
  }

  const toggleRole = (role: Role) =>
    setRoles((list) => (list.includes(role) ? list.filter((r) => r !== role) : [...list, role]))

  return (
    <Modal
      open
      onClose={onClose}
      title={isNew ? 'Alta de personal' : 'Editar persona'}
      footer={
        <>
          <Button onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={submit} disabled={pending || !name.trim() || roles.length === 0}>
            {isNew ? 'Dar de alta' : 'Guardar'}
          </Button>
        </>
      }
    >
      <Field label="Nombre o indicativo">
        {(id) => <input id={id} autoFocus className={inputClass} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <fieldset>
        <legend className="mb-1 text-xs font-medium text-slate-300">Roles</legend>
        <div className="flex flex-wrap gap-3">
          {ROLES.map((r) => (
            <label key={r} className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={roles.includes(r)} onChange={() => toggleRole(r)} />
              {ROLE_LABEL[r]}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Zona habitual">
          {(id) => (
            <select id={id} className={inputClass} value={zone} onChange={(e) => setZone(e.target.value)}>
              <option value="">Sin zona fija</option>
              {state.zones.map((z) => (
                <option key={z.id} value={z.id}>
                  {z.name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Teléfono (para llamar a mano)">
          {(id) => (
            <input id={id} type="tel" className={inputClass} value={phone} onChange={(e) => setPhone(e.target.value)} />
          )}
        </Field>
      </div>
    </Modal>
  )
}
