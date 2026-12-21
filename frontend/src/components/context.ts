import { createContext, useContext } from 'react'
import type { Live, Session, State } from '../api/types'
import type { Plan } from '../lib/plan'

export interface Sala {
  state: State
  session: Session
  /** Hora del servidor (segundos). */
  now: number
  zoneName: (id: string | null | undefined) => string
  select: (incidentId: number | null) => void
  /** Plano del recinto, si lo hay, y lo que se mueve en él. */
  plan: Plan | null
  live: Live | null
  /** Aviso que se está situando: el próximo clic en el plano fija su punto. */
  placing: number | null
  setPlacing: (incidentId: number | null) => void
}

export const SalaContext = createContext<Sala | null>(null)

export function useSala(): Sala {
  const sala = useContext(SalaContext)
  if (!sala) throw new Error('useSala fuera de SalaContext')
  return sala
}
