import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { SESSION_KEY } from '../hooks/live'
import { api, ApiError } from '../lib/api'
import { Button, Field, inputClass } from './ui'

export function Login() {
  const queryClient = useQueryClient()
  const [token, setToken] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const session = await api.login(token)
      setToken('')
      queryClient.setQueryData(SESSION_KEY, session)
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 401
          ? 'Credencial no válida.'
          : 'No se puede conectar con el servidor.',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="flex min-h-full items-center justify-center bg-slate-950 p-6 text-slate-100">
      <form
        onSubmit={submit}
        className="w-full max-w-sm space-y-5 rounded-xl border border-slate-800 bg-slate-900 p-6"
      >
        <div className="flex items-center gap-3">
          <img src="/favicon.svg" alt="" className="size-9" />
          <div>
            <h1 className="text-lg font-semibold">ResQval</h1>
            <p className="text-sm text-slate-400">Sala de mando · acceso de operadores</p>
          </div>
        </div>
        <Field label="Credencial de operador">
          {(id) => (
            <input
              id={id}
              type="password"
              autoComplete="current-password"
              className={inputClass}
              value={token}
              onChange={(e) => setToken(e.target.value)}
              required
              autoFocus
            />
          )}
        </Field>
        {error ? (
          <p role="alert" className="text-sm text-red-300">
            {error}
          </p>
        ) : null}
        <Button type="submit" variant="primary" className="w-full" disabled={busy || !token}>
          {busy ? 'Entrando…' : 'Entrar'}
        </Button>
      </form>
    </main>
  )
}
