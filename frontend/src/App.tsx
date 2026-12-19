import { useQuery } from '@tanstack/react-query'
import { fetchHealth, fetchVersion } from './lib/api'

function StatusDot({ state }: { state: 'ok' | 'down' | 'loading' }) {
  const color = { ok: 'bg-emerald-500', down: 'bg-red-500', loading: 'bg-amber-400' }[state]
  return <span className={`inline-block size-2.5 rounded-full ${color}`} aria-hidden />
}

export default function App() {
  const health = useQuery({ queryKey: ['healthz'], queryFn: fetchHealth, refetchInterval: 10_000 })
  const version = useQuery({ queryKey: ['version'], queryFn: fetchVersion })

  const state = health.isPending ? 'loading' : health.data?.ok ? 'ok' : 'down'
  const label = { ok: 'Conectado', down: 'Sin conexión con el servidor', loading: 'Conectando…' }[state]

  return (
    <div className="flex min-h-full flex-col bg-slate-950 text-slate-100">
      <header className="flex items-center justify-between border-b border-slate-800 px-6 py-3">
        <div className="flex items-center gap-3">
          <img src="/favicon.svg" alt="" className="size-7" />
          <h1 className="text-lg font-semibold tracking-tight">ResQval</h1>
          <span className="text-sm text-slate-400">Sala de mando</span>
        </div>
        <div className="flex items-center gap-2 text-sm text-slate-300" role="status">
          <StatusDot state={state} />
          {label}
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center p-6">
        <section className="max-w-md rounded-xl border border-slate-800 bg-slate-900 p-6">
          <h2 className="mb-2 text-base font-semibold">Fase 0: esqueleto en marcha</h2>
          <p className="text-sm text-slate-400">
            La sala ya se sirve desde el backend y comprueba su estado. Los paneles de incidentes,
            personal y asignaciones llegan en la fase 1.
          </p>
          <dl className="mt-4 grid grid-cols-2 gap-y-1 text-sm">
            <dt className="text-slate-400">Versión</dt>
            <dd>{version.data?.version ?? '—'}</dd>
            <dt className="text-slate-400">Entorno</dt>
            <dd>{version.data?.env ?? '—'}</dd>
            <dt className="text-slate-400">Base de datos</dt>
            <dd>
              {health.data ? `${health.data.database} (esquema ${health.data.schema ?? '?'})` : '—'}
            </dd>
          </dl>
        </section>
      </main>
    </div>
  )
}
