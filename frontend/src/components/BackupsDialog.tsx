/** Copias de seguridad (solo dirección): crear, descargar, subir y restaurar. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { Backup } from '../api/types'
import { api, ApiError, backupUrl } from '../lib/api'
import { useSala } from './context'
import { useToast } from './toast'
import { Badge, Button, Empty, Modal } from './ui'

const BACKUPS_KEY = ['backups'] as const

/** Fecha con segundos: varias copias pueden caer en el mismo minuto. */
function stamp(seconds: number, now: number): string {
  const date = new Date(seconds * 1000)
  const time = date.toLocaleTimeString('es-ES', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
  if (date.toDateString() === new Date(now * 1000).toDateString()) return `hoy, ${time}`
  const day = date.toLocaleDateString('es-ES', { weekday: 'short', day: 'numeric', month: 'short' })
  return `${day}, ${time}`
}

function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

const REASON_TONE: Record<string, string> = {
  auto: 'bg-slate-800 text-slate-300',
  manual: 'bg-sky-900/60 text-sky-200',
  'antes-de-restaurar': 'bg-amber-900/60 text-amber-200',
  'antes-de-migrar': 'bg-violet-900/60 text-violet-200',
  subida: 'bg-emerald-900/60 text-emerald-200',
}

function errorText(error: unknown): string {
  return error instanceof ApiError || error instanceof Error ? error.message : String(error)
}

export function BackupsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { now } = useSala()
  const toast = useToast()
  const queryClient = useQueryClient()
  const fileInput = useRef<HTMLInputElement>(null)
  const [confirming, setConfirming] = useState<Backup | null>(null)

  const backups = useQuery({ queryKey: BACKUPS_KEY, queryFn: api.backups, enabled: open })
  const refresh = () => queryClient.invalidateQueries({ queryKey: BACKUPS_KEY })

  const create = useMutation({
    mutationFn: api.createBackup,
    onSuccess: () => {
      toast('Copia creada', 'success')
      void refresh()
    },
    onError: (e) => toast(`No se pudo crear la copia: ${errorText(e)}`, 'error'),
  })

  const upload = useMutation({
    mutationFn: api.uploadBackup,
    onSuccess: (b) => {
      toast(`Copia subida y verificada: ${b.name}`, 'success')
      void refresh()
    },
    onError: (e) => toast(`Copia rechazada: ${errorText(e)}`, 'error'),
  })

  const restore = useMutation({
    mutationFn: api.restoreBackup,
    onSuccess: (result) => {
      setConfirming(null)
      toast(
        `Restaurada. Para deshacerlo, restaura «${result.previous_state_backup}».`,
        'success',
      )
      void refresh()
      void queryClient.invalidateQueries({ queryKey: ['state'] })
    },
    onError: (e) => toast(`No se pudo restaurar: ${errorText(e)}`, 'error'),
  })

  const list = backups.data ?? []

  if (confirming) {
    // Un único <dialog>: cambiar de modal cerraría el primero y, con él, toda la ventana.
    return (
      <Modal
        open={open}
        title="¿Restaurar esta copia?"
        onClose={() => setConfirming(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirming(null)}>
              Cancelar
            </Button>
            <Button
              variant="danger"
              disabled={restore.isPending}
              onClick={() => restore.mutate(confirming.name)}
            >
              {restore.isPending ? 'Restaurando…' : 'Sí, restaurar'}
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-sm">
          <p>
            Toda la sala (avisos, personal, tareas e historial) volverá al estado de la copia de{' '}
            <strong>{stamp(confirming.created_at, now)}</strong>. Lo ocurrido después desaparecerá
            de la sala para todos los operadores.
          </p>
          <p className="text-slate-400">
            Antes se guarda una copia del estado actual, así que se puede deshacer restaurando esa
            copia. Los mensajes de Telegram pendientes de enviar se descartan; los ya enviados no
            se pueden retirar.
          </p>
        </div>
      </Modal>
    )
  }

  return (
    <Modal
      open={open}
      title="Copias de seguridad"
      onClose={onClose}
      wide
      footer={
        <>
          <input
            ref={fileInput}
            type="file"
            accept=".sqlite,application/vnd.sqlite3,application/octet-stream"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) upload.mutate(file)
            }}
          />
          <Button
            onClick={() => fileInput.current?.click()}
            disabled={upload.isPending}
            title="Sube un .sqlite descargado antes. Solo se guarda; restaurar es otro paso."
          >
            {upload.isPending ? 'Subiendo…' : 'Subir copia…'}
          </Button>
          <Button variant="primary" onClick={() => create.mutate()} disabled={create.isPending}>
            {create.isPending ? 'Copiando…' : 'Hacer copia ahora'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-slate-400">
        Se hace una copia automática cada hora si hubo cambios, y otra antes de cada
        actualización de la base o restauración. Descarga una de vez en cuando y guárdala fuera
        del servidor.
      </p>
      {backups.isPending ? (
        <Empty>Cargando…</Empty>
      ) : backups.isError ? (
        <Empty>No se pudieron cargar las copias: {errorText(backups.error)}</Empty>
      ) : list.length === 0 ? (
        <Empty>Todavía no hay copias.</Empty>
      ) : (
        <ul className="divide-y divide-slate-800 rounded-md border border-slate-800">
          {list.map((b) => (
            <li key={b.name} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
              <span className="min-w-36 font-medium tabular-nums">{stamp(b.created_at, now)}</span>
              <Badge className={REASON_TONE[b.reason] ?? REASON_TONE.auto}>
                {b.reason_label}
              </Badge>
              <span className="text-xs text-slate-500">{size(b.size)}</span>
              <span className="ml-auto flex gap-2">
                <a
                  href={backupUrl(b.name)}
                  download={b.name}
                  className="rounded-md px-2 py-1 text-xs font-medium text-slate-300 hover:bg-slate-800 hover:text-white"
                >
                  Descargar
                </a>
                <Button size="sm" variant="danger" onClick={() => setConfirming(b)}>
                  Restaurar…
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  )
}
