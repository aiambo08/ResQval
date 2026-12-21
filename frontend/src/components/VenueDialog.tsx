import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useMemo, useState } from 'react'
import type { OsmPlace, Venue, VenueSource } from '../api/types'
import { api } from '../lib/api'
import { toPlan, type ViewMode } from '../lib/plan'
import { posterSheet } from '../lib/posters'
import { useSala } from './context'
import { PlanCanvas } from './PlanCanvas'
import { useToast } from './toast'
import { Button, Field, inputClass, Modal } from './ui'

/** Cambiar el recinto: buscar uno real, subir un fichero o usar un ejemplo; siempre con vista previa. */
export function VenueDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return open ? <VenueForm onClose={onClose} /> : null
}

function VenueForm({ onClose }: { onClose: () => void }) {
  const { state } = useSala()
  const queryClient = useQueryClient()
  const toast = useToast()
  const [query, setQuery] = useState('')
  const [places, setPlaces] = useState<OsmPlace[] | null>(null)
  const [place, setPlace] = useState<OsmPlace | null>(null)
  const [tiers, setTiers] = useState(2)
  const [sectors, setSectors] = useState(16)
  const [preview, setPreview] = useState<Venue | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState('')

  async function run(label: string, task: () => Promise<void>) {
    setBusy(label)
    setError('')
    try {
      await task()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo completar')
    } finally {
      setBusy(null)
    }
  }

  const load = (label: string, source: VenueSource) =>
    run(label, async () => {
      setPreview(null)
      setPreview(await api.previewVenue(source))
    })

  function search(event: FormEvent) {
    event.preventDefault()
    void run('Buscando…', async () => {
      setPlace(null)
      setPreview(null)
      setPlaces(await api.searchVenue(query.trim()))
    })
  }

  const build = (target: OsmPlace) => {
    setPlace(target)
    void load('Descargando el contorno real… (puede tardar unos segundos)', {
      source: 'osm',
      osm: target,
      tiers,
      sectors,
    })
  }

  function upload(file: File) {
    setPlace(null)
    void run('Leyendo el fichero…', async () => {
      setPreview(null)
      let data: Record<string, unknown>
      try {
        data = JSON.parse(await file.text()) as Record<string, unknown>
      } catch {
        throw new Error('El fichero no es JSON ni GeoJSON válido.')
      }
      setPreview(
        await api.previewVenue({ source: 'file', data, name: file.name.replace(/\.[^.]+$/, '') }),
      )
    })
  }

  const apply = () =>
    run('Guardando…', async () => {
      if (!preview) return
      await api.setVenue(preview)
      await queryClient.invalidateQueries({ queryKey: ['state'] })
      toast(`Recinto cambiado a ${preview.name}`, 'success')
      onClose()
    })

  return (
    <Modal
      open
      onClose={onClose}
      title="Recinto"
      size="xl"
      footer={
        <>
          <Button onClick={onClose}>Cerrar</Button>
          <Button variant="primary" disabled={!preview || busy !== null} onClick={() => void apply()}>
            Usar este recinto
          </Button>
        </>
      }
    >
      <div className="grid gap-5 md:grid-cols-[20rem_1fr]">
        <div className="space-y-5">
          <form onSubmit={search} className="space-y-2">
            <Field label="Buscar un recinto real" hint="Contorno, césped y puertas de OpenStreetMap.">
              {(id) => (
                <div className="flex gap-2">
                  <input
                    id={id}
                    className={inputClass}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Estadio y ciudad"
                  />
                  <Button type="submit" disabled={busy !== null || query.trim().length < 3}>
                    Buscar
                  </Button>
                </div>
              )}
            </Field>
            {places?.length === 0 ? (
              <p className="text-xs text-amber-300">Sin resultados. Prueba con el nombre completo y la ciudad.</p>
            ) : null}
            {places?.length ? (
              <ul className="max-h-40 divide-y divide-slate-800 overflow-y-auto rounded-md border border-slate-800">
                {places.map((p) => (
                  <li key={`${p.osm_type}${p.osm_id}`}>
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => build(p)}
                      className={`w-full px-2 py-1.5 text-left text-xs hover:bg-slate-800 ${place === p ? 'bg-slate-800' : ''}`}
                    >
                      <span className="block font-medium">{p.name}</span>
                      <span className="line-clamp-1 text-slate-500">{p.where}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
            {place ? (
              <div className="flex items-end gap-2">
                <Field label="Plantas">
                  {(id) => (
                    <input
                      id={id}
                      type="number"
                      min={1}
                      max={6}
                      className={inputClass}
                      value={tiers}
                      onChange={(e) => setTiers(Number(e.target.value))}
                    />
                  )}
                </Field>
                <Field label="Sectores por planta">
                  {(id) => (
                    <input
                      id={id}
                      type="number"
                      min={4}
                      max={48}
                      className={inputClass}
                      value={sectors}
                      onChange={(e) => setSectors(Number(e.target.value))}
                    />
                  )}
                </Field>
                <Button disabled={busy !== null} onClick={() => build(place)}>
                  Rehacer
                </Button>
              </div>
            ) : null}
          </form>

          <Field
            label="Subir el plano oficial"
            hint="GeoJSON (exportable desde CAD, QGIS o BIM) con un polígono por zona y las propiedades name, level y capacity."
          >
            {(id) => (
              <input
                id={id}
                type="file"
                accept=".json,.geojson,application/geo+json,application/json"
                disabled={busy !== null}
                className="block w-full text-xs text-slate-300 file:mr-2 file:rounded-md file:border-0 file:bg-slate-800 file:px-2 file:py-1 file:text-slate-100"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (file) upload(file)
                  e.target.value = ''
                }}
              />
            )}
          </Field>

          <div className="space-y-1">
            <p className="text-xs font-medium text-slate-300">Ejemplos</p>
            <div className="flex gap-2">
              <Button size="sm" disabled={busy !== null} onClick={() => void load('Cargando…', { source: 'sample', sample: 'estadio' })}>
                Estadio de 3 plantas
              </Button>
              <Button size="sm" disabled={busy !== null} onClick={() => void load('Cargando…', { source: 'sample', sample: 'festival' })}>
                Festival
              </Button>
            </div>
          </div>
          <PosterButton zones={state.zones} />
        </div>

        <div className="min-h-96">
          {busy ? <p className="text-sm text-sky-300" role="status">{busy}</p> : null}
          {error ? <p className="text-sm text-red-300" role="alert">{error}</p> : null}
          {preview ? <VenuePreview venue={preview} /> : null}
          {!busy && !error && !preview ? (
            <p className="pt-20 text-center text-sm text-slate-500">
              Elige un recinto para verlo antes de aplicarlo. Ahora: {state.festival}.
            </p>
          ) : null}
        </div>
      </div>
    </Modal>
  )
}

function VenuePreview({ venue }: { venue: Venue }) {
  const plan = useMemo(() => toPlan(venue), [venue])
  const [mode, setMode] = useState<ViewMode>('3d')
  if (!plan) return <p className="text-sm text-amber-300">Este recinto no trae ninguna zona dibujada.</p>
  const capacity = plan.zones.reduce((sum, z) => sum + (z.capacity ?? 0), 0)
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3 text-sm">
        <strong>{plan.name}</strong>
        <span className="text-slate-400">
          {plan.zones.length} zonas · {plan.levels.length} {plan.levels.length === 1 ? 'planta' : 'plantas'}
          {capacity ? ` · aforo ${capacity.toLocaleString('es-ES')}` : ''}
        </span>
        <Button size="sm" className="ml-auto" onClick={() => setMode((m) => (m === '3d' ? '2d' : '3d'))}>
          Ver en {mode === '3d' ? '2D' : '3D'}
        </Button>
      </div>
      <div className="h-96 rounded-lg border border-slate-800 bg-slate-950">
        <PlanCanvas plan={plan} mode={mode} level={plan.levels[0].id} />
      </div>
      <ul className="space-y-0.5 text-xs text-amber-200">
        {plan.approximate ? (
          <li>Contorno y puertas reales; las plantas y los sectores son una estimación, no el plano oficial.</li>
        ) : null}
        {plan.connected ? null : (
          <li>Las plantas no están conectadas por escaleras: no habrá tiempos de llegada entre ellas.</li>
        )}
        {plan.georeferenced ? null : (
          <li>Sin coordenadas geográficas: no se podrán situar posiciones GPS ni de Telegram.</li>
        )}
      </ul>
      {plan.attribution ? <p className="text-xs text-slate-500">{plan.attribution}</p> : null}
    </div>
  )
}

function PosterButton({ zones }: { zones: { id: string; name: string }[] }) {
  const { state } = useSala()
  const bot = state.telegram.bot_username
  function print() {
    if (!bot) return
    const html = posterSheet(state.festival, bot, zones)
    const url = URL.createObjectURL(new Blob([html], { type: 'text/html' }))
    window.open(url, '_blank', 'noopener')
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
  }
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium text-slate-300">Carteles con QR por zona</p>
      <Button size="sm" disabled={!bot} onClick={print}>
        Abrir carteles para imprimir
      </Button>
      <p className="text-xs text-slate-500">
        {bot
          ? 'El público avisa con un toque y el aviso llega ya situado; el personal lo usa para fichar en su zona.'
          : 'Hace falta el bot de Telegram conectado.'}
      </p>
    </div>
  )
}
