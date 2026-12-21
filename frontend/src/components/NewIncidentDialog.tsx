import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { Category } from '../api/types'
import { useCommand } from '../hooks/live'
import { useDebounced } from '../hooks/useDebounced'
import { api } from '../lib/api'
import { CATEGORIES, CATEGORY_LABEL, ROLE_LABEL, SEVERITY_LABEL } from '../lib/labels'
import { useSala } from './context'
import { useDispatchPreference } from '../lib/dispatch'
import { cleanNeeds, type Needs } from '../lib/needs'
import { NeedsEditor } from './NeedsEditor'
import type { PlanPoint } from './PlanCanvas'
import { Button, Field, inputClass, Modal } from './ui'

/** Alta de un aviso con vista previa del triaje; el operador puede corregir cada campo. */
export function NewIncidentDialog({
  open,
  at,
  onClose,
}: {
  open: boolean
  /** Punto marcado en el plano, si se abrió desde él. */
  at: PlanPoint | null
  onClose: () => void
}) {
  return open ? <NewIncidentForm at={at} onClose={onClose} /> : null
}

function NewIncidentForm({ at, onClose }: { at: PlanPoint | null; onClose: () => void }) {
  const [dispatch, setDispatch] = useDispatchPreference()
  const { state, select } = useSala()
  const { send, pending } = useCommand()
  const [text, setText] = useState('')
  const [zone, setZone] = useState(at?.zone.id ?? '')
  const [detail, setDetail] = useState('')
  const [reporter, setReporter] = useState('')
  const [override, setOverride] = useState(false)
  const [category, setCategory] = useState<Category>('otra')
  const [severity, setSeverity] = useState(2)
  const [life, setLife] = useState(false)
  const [needs, setNeeds] = useState<Needs>({})

  // Vista previa del triaje mientras se escribe (con pausa para no saturar el servidor).
  const full = useDebounced(`${text} ${detail}`.trim(), 300)
  const triage = useQuery({
    queryKey: ['triage', full],
    queryFn: () => api.triage(full),
    enabled: full.length >= 4,
    placeholderData: (previous) => previous,
  })
  const preview = full.length >= 4 ? (triage.data ?? null) : null

  /** Al pasar a corrección manual, se parte de la propuesta actual. */
  function toggleOverride(checked: boolean) {
    if (checked && preview) {
      setCategory(preview.category)
      setSeverity(preview.severity)
      setLife(preview.life_threat)
      setNeeds(preview.needs)
    }
    setOverride(checked)
  }

  async function submit() {
    const result = await send({
      type: 'create_incident',
      text: text.trim(),
      zone_id: zone || null,
      location_detail: detail.trim(),
      reporter: reporter.trim(),
      dispatch,
      // Si se cambia la zona a mano, el punto marcado deja de valer.
      ...(at && zone === at.zone.id ? { x: at.x, y: at.y, level: at.level } : {}),
      ...(override
        ? { category, severity, life_threat: life, needs: cleanNeeds(needs) }
        : {}),
    })
    if (result) {
      onClose()
      select(result.incident_id ?? null)
    }
  }

  const detectedZone = preview?.zone_id && !zone ? preview.zone_id : null

  return (
    <Modal
      open
      onClose={onClose}
      title="Nuevo aviso"
      wide
      footer={
        <>
          <label className="mr-auto flex items-center gap-2 text-xs text-slate-300">
            <input type="checkbox" checked={dispatch} onChange={(e) => setDispatch(e.target.checked)} />
            Avisar ya a quien antes puede llegar
          </label>
          <Button onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={submit} disabled={pending || !text.trim()}>
            {dispatch ? 'Registrar y avisar' : 'Registrar aviso'}
          </Button>
        </>
      }
    >
      <Field label="¿Qué ocurre? (tal como lo cuentan)">
        {(id) => (
          <textarea
            id={id}
            rows={3}
            autoFocus
            className={inputClass}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Ej.: chico inconsciente delante del escenario principal, no responde"
          />
        )}
      </Field>
      <div className="flex flex-wrap gap-1.5" aria-label="Avisos frecuentes">
        {state.quick_reports.map((q) => (
          <Button key={q.key} size="sm" onClick={() => setText(q.text)}>
            {q.label}
          </Button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Field
          label="Zona"
          hint={
            detectedZone ? (
              <>Detectada en el texto: {state.zones.find((z) => z.id === detectedZone)?.name}</>
            ) : at && zone === at.zone.id ? (
              'Punto exacto marcado en el plano'
            ) : undefined
          }
        >
          {(id) => (
            <select id={id} className={inputClass} value={zone} onChange={(e) => setZone(e.target.value)}>
              <option value="">{detectedZone ? 'Usar la detectada' : 'Sin confirmar'}</option>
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
            <input
              id={id}
              className={inputClass}
              value={detail}
              onChange={(e) => setDetail(e.target.value)}
              placeholder="Junto a la torre de sonido…"
            />
          )}
        </Field>
      </div>
      <Field label="Quién avisa (opcional)">
        {(id) => (
          <input
            id={id}
            className={inputClass}
            value={reporter}
            onChange={(e) => setReporter(e.target.value)}
            placeholder="Nombre, puesto o canal"
          />
        )}
      </Field>

      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold">Triaje propuesto</h3>
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input type="checkbox" checked={override} onChange={(e) => toggleOverride(e.target.checked)} />
            Corregir manualmente
          </label>
        </div>
        {!preview && !override ? (
          <p className="mt-2 text-sm text-slate-500">Escribe el aviso para ver la propuesta.</p>
        ) : null}
        {preview && !override ? (
          <div className="mt-2 space-y-1 text-sm">
            <p>
              <strong>{CATEGORY_LABEL[preview.category]}</strong> · gravedad{' '}
              <strong>{SEVERITY_LABEL[preview.severity].toLowerCase()}</strong>
              {preview.life_threat ? <strong className="text-red-300"> · riesgo vital</strong> : null}
            </p>
            <p className="text-slate-300">
              Necesita:{' '}
              {Object.entries(preview.needs)
                .map(([role, n]) => `${ROLE_LABEL[role as keyof typeof ROLE_LABEL]} ×${n}`)
                .join(', ') || 'nadie'}
            </p>
            <p className="text-xs text-slate-500">{preview.explanation}</p>
          </div>
        ) : null}
        {override ? (
          <div className="mt-3 space-y-3">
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
              <Field label="Gravedad">
                {(id) => (
                  <select
                    id={id}
                    className={inputClass}
                    value={severity}
                    onChange={(e) => setSeverity(Number(e.target.value))}
                    disabled={life}
                  >
                    {[1, 2, 3, 4].map((s) => (
                      <option key={s} value={s}>
                        {SEVERITY_LABEL[s]}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <label className="flex items-end gap-2 pb-2 text-sm">
                <input type="checkbox" checked={life} onChange={(e) => setLife(e.target.checked)} />
                Riesgo vital
              </label>
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-slate-300">Personas necesarias</p>
              <NeedsEditor value={needs} onChange={setNeeds} />
            </div>
          </div>
        ) : null}
      </div>
    </Modal>
  )
}
