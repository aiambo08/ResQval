import { useState } from 'react'
import type { ApprovalKind, Category, CloseReason, Incident } from '../api/types'
import { useCommand } from '../hooks/live'
import {
  APPROVAL_LABEL,
  CATEGORIES,
  CATEGORY_LABEL,
  CLOSE_LABEL,
  SEVERITY_LABEL,
} from '../lib/labels'
import { cleanNeeds, type Needs } from '../lib/needs'
import { useSala } from './context'
import { NeedsEditor } from './NeedsEditor'
import { Button, Field, inputClass, Modal } from './ui'

interface DialogProps {
  open: boolean
  onClose: () => void
}

/** Los formularios se montan al abrir: su estado inicial es una foto del aviso en ese momento. */
export function EditIncidentDialog({ incident, open, onClose }: DialogProps & { incident: Incident }) {
  return open ? <EditIncidentForm incident={incident} onClose={onClose} /> : null
}

function EditIncidentForm({ incident, onClose }: { incident: Incident; onClose: () => void }) {
  const { state } = useSala()
  const { send, pending } = useCommand()
  // Versión al abrir: si otro operador cambia el aviso mientras editas, el servidor responde 409
  // en lugar de sobrescribir su cambio.
  const [baseVersion] = useState(incident.version)
  const [initialZone] = useState(incident.zone_id)
  const [zone, setZone] = useState(incident.zone_id ?? '')
  const [detail, setDetail] = useState(incident.location_detail)
  const [category, setCategory] = useState<Category>(incident.category)
  const [severity, setSeverity] = useState(incident.severity)
  const [life, setLife] = useState(incident.life_threat)
  const [needs, setNeeds] = useState<Needs>(incident.needs)
  const [reason, setReason] = useState('')

  async function submit() {
    const result = await send(
      {
        type: 'update_incident',
        incident_id: incident.id,
        expected_version: baseVersion,
        // La zona solo se envía si cambia: si no, se perdería el punto exacto del plano.
        ...(zone === (initialZone ?? '') ? {} : zone ? { zone_id: zone } : { clear_zone: true }),
        location_detail: detail.trim(),
        category,
        severity,
        life_threat: life,
        needs: cleanNeeds(needs),
        reason: reason.trim(),
      },
      'Aviso actualizado',
      { onConflict: onClose },
    )
    if (result) onClose()
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Corregir aviso #${incident.id}`}
      wide
      footer={
        <>
          <Button onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={submit} disabled={pending}>
            Guardar cambios
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label="Zona">
          {(id) => (
            <select id={id} className={inputClass} value={zone} onChange={(e) => setZone(e.target.value)}>
              <option value="">Sin confirmar</option>
              {state.zones.map((z) => (
                <option key={z.id} value={z.id}>
                  {z.name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Detalle de ubicación">
          {(id) => (
            <input id={id} className={inputClass} value={detail} onChange={(e) => setDetail(e.target.value)} />
          )}
        </Field>
      </div>
      <div className="grid grid-cols-3 gap-3">
        <Field label="Categoría">
          {(id) => (
            <select
              id={id}
              className={inputClass}
              value={category}
              onChange={(e) => setCategory(e.target.value as Category)}
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {CATEGORY_LABEL[c]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Gravedad" hint={life ? 'Con riesgo vital es siempre crítica.' : undefined}>
          {(id) => (
            <select
              id={id}
              className={inputClass}
              value={life ? 4 : severity}
              disabled={life}
              onChange={(e) => setSeverity(Number(e.target.value))}
            >
              {[1, 2, 3, 4].map((s) => (
                <option key={s} value={s}>
                  {SEVERITY_LABEL[s]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <label className="flex items-center gap-2 pt-5 text-sm">
          <input type="checkbox" checked={life} onChange={(e) => setLife(e.target.checked)} />
          Riesgo vital
        </label>
      </div>
      <div>
        <p className="mb-1 text-xs font-medium text-slate-300">Personas necesarias</p>
        <NeedsEditor value={needs} onChange={setNeeds} />
        <p className="mt-1 text-xs text-slate-500">
          Reducir necesidades no retira a nadie que ya esté asignado: cancélalo tú si sobra.
        </p>
      </div>
      <Field label="Motivo del cambio (queda en el historial)">
        {(id) => (
          <input
            id={id}
            className={inputClass}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Ej.: confirmado por el sanitario en el lugar"
          />
        )}
      </Field>
    </Modal>
  )
}

export function CloseIncidentDialog({ incident, open, onClose }: DialogProps & { incident: Incident }) {
  return open ? <CloseIncidentForm incident={incident} onClose={onClose} /> : null
}

function CloseIncidentForm({ incident, onClose }: { incident: Incident; onClose: () => void }) {
  const { state } = useSala()
  const { send, pending } = useCommand()
  const [baseVersion] = useState(incident.version)
  const [reason, setReason] = useState<CloseReason>('resolved')
  const [duplicateOf, setDuplicateOf] = useState('')
  const [note, setNote] = useState('')
  const active = state.assignments.filter(
    (a) => a.incident_id === incident.id && ['offered', 'accepted', 'en_route', 'on_scene'].includes(a.status),
  )
  const others = state.incidents.filter((i) => i.id !== incident.id)

  async function submit() {
    const result = await send(
      {
        type: 'close_incident',
        incident_id: incident.id,
        expected_version: baseVersion,
        reason,
        duplicate_of: reason === 'duplicate' && duplicateOf ? Number(duplicateOf) : null,
        note: note.trim(),
      },
      `Aviso #${incident.id} cerrado`,
      { onConflict: onClose },
    )
    if (result) onClose()
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`Cerrar aviso #${incident.id}`}
      footer={
        <>
          <Button onClick={onClose}>Cancelar</Button>
          <Button
            variant="danger"
            onClick={submit}
            disabled={pending || (reason === 'duplicate' && !duplicateOf)}
          >
            Cerrar aviso
          </Button>
        </>
      }
    >
      <fieldset className="space-y-2">
        <legend className="mb-1 text-xs font-medium text-slate-300">Motivo</legend>
        {(Object.keys(CLOSE_LABEL) as CloseReason[]).map((r) => (
          <label key={r} className="flex items-center gap-2 text-sm">
            <input type="radio" name="close" checked={reason === r} onChange={() => setReason(r)} />
            {CLOSE_LABEL[r]}
          </label>
        ))}
      </fieldset>
      {reason === 'duplicate' ? (
        <Field label="Duplicado de">
          {(id) => (
            <select id={id} className={inputClass} value={duplicateOf} onChange={(e) => setDuplicateOf(e.target.value)}>
              <option value="">Elige el aviso original</option>
              {others.map((i) => (
                <option key={i.id} value={i.id}>
                  #{i.id} · {i.text.slice(0, 60)}
                </option>
              ))}
            </select>
          )}
        </Field>
      ) : null}
      <Field label="Nota (opcional)">
        {(id) => <input id={id} className={inputClass} value={note} onChange={(e) => setNote(e.target.value)} />}
      </Field>
      {active.length > 0 ? (
        <p className="rounded-md bg-amber-950/60 p-2 text-sm text-amber-200">
          Hay {active.length} asignación(es) activa(s): quien esté en el lugar quedará como
          «completada» y el resto se cancelará. Avísales por radio.
        </p>
      ) : null}
    </Modal>
  )
}

export function ProposeApprovalDialog({
  incident,
  open,
  onClose,
}: DialogProps & { incident: Incident | null }) {
  return open ? <ProposeApprovalForm incident={incident} onClose={onClose} /> : null
}

function ProposeApprovalForm({
  incident,
  onClose,
}: {
  incident: Incident | null
  onClose: () => void
}) {
  const { state } = useSala()
  const { send, pending } = useCommand()
  const [kind, setKind] = useState<ApprovalKind>('evacuate')
  const [zone, setZone] = useState(incident?.zone_id ?? '')
  const [reason, setReason] = useState('')

  async function submit() {
    const result = await send(
      {
        type: 'propose_approval',
        kind,
        reason: reason.trim(),
        incident_id: incident?.id ?? null,
        zone_id: zone || null,
      },
      'Propuesta enviada a dirección',
    )
    if (result) onClose()
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Proponer acción grave"
      footer={
        <>
          <Button onClick={onClose}>Cancelar</Button>
          <Button variant="danger" onClick={submit} disabled={pending || !reason.trim()}>
            Enviar a dirección
          </Button>
        </>
      }
    >
      <p className="text-sm text-slate-400">
        Estas acciones nunca se ejecutan solas: requieren la decisión de una persona con rol de
        dirección antes de que caduque la propuesta.
      </p>
      <Field label="Acción">
        {(id) => (
          <select id={id} className={inputClass} value={kind} onChange={(e) => setKind(e.target.value as ApprovalKind)}>
            {(Object.keys(APPROVAL_LABEL) as ApprovalKind[]).map((k) => (
              <option key={k} value={k}>
                {APPROVAL_LABEL[k]}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Zona afectada">
        {(id) => (
          <select id={id} className={inputClass} value={zone} onChange={(e) => setZone(e.target.value)}>
            <option value="">Todo el recinto / no aplica</option>
            {state.zones.map((z) => (
              <option key={z.id} value={z.id}>
                {z.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Motivo">
        {(id) => (
          <textarea id={id} rows={3} className={inputClass} value={reason} onChange={(e) => setReason(e.target.value)} />
        )}
      </Field>
    </Modal>
  )
}
