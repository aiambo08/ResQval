import type { Role } from '../api/types'

export type Needs = Partial<Record<Role, number>>

/** Quita los roles a cero antes de enviar. */
export function cleanNeeds(needs: Needs): Needs {
  return Object.fromEntries(Object.entries(needs).filter(([, n]) => (n ?? 0) > 0)) as Needs
}
