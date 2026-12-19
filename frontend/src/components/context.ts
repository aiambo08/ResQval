import { createContext, useContext } from 'react'
import type { Session, State } from '../api/types'

export interface Sala {
  state: State
  session: Session
  /** Hora del servidor (segundos). */
  now: number
  zoneName: (id: string | null | undefined) => string
  select: (incidentId: number | null) => void
}

export const SalaContext = createContext<Sala | null>(null)

export function useSala(): Sala {
  const sala = useContext(SalaContext)
  if (!sala) throw new Error('useSala fuera de SalaContext')
  return sala
}
