import { useState } from 'react'
import type { Approval } from '../api/types'
import { useCommand } from '../hooks/live'
import { formatClock, formatCountdown } from '../lib/derive'
import { APPROVAL_LABEL } from '../lib/labels'
import { useSala } from './context'
import { ProposeApprovalDialog } from './IncidentDialogs'
import { Badge, Button, Empty } from './ui'

const STATUS: Record<Approval['status'], [string, string]> = {
  pending: ['Pendiente', 'bg-amber-900/60 text-amber-200'],
  approved: ['Aprobada', 'bg-emerald-900/60 text-emerald-200'],
  rejected: ['Vetada', 'bg-slate-800 text-slate-300'],
  expired: ['Caducada', 'bg-red-950 text-red-300'],
}

/** Decisiones graves; con `pendingOnly`, solo las que esperan respuesta. */
export function ApprovalsPanel({ pendingOnly = false }: { pendingOnly?: boolean }) {
  const { state, session, now, zoneName, select } = useSala()
  const { send, pending } = useCommand()
  const [proposing, setProposing] = useState(false)
  const isDirector = session.role === 'director'
  const list = state.approvals.filter((a) => !pendingOnly || a.status === 'pending').sort(
    (a, b) => Number(b.status === 'pending') - Number(a.status === 'pending') || b.id - a.id,
  )

  async function decide(approval: Approval, approved: boolean) {
    await send(
      {
        type: 'decide_approval',
        approval_id: approval.id,
        expected_version: approval.version,
        approved,
      },
      approved ? 'Acción aprobada' : 'Acción vetada',
    )
  }

  return (
    <>
      {pendingOnly ? null : (
        <div className="flex justify-end border-b border-slate-800 px-3 py-1.5">
          <Button size="sm" onClick={() => setProposing(true)}>
            + Proponer decisión grave
          </Button>
        </div>
      )}
      {list.length === 0 ? (
        <Empty>Sin propuestas. Evacuar, parar el espectáculo o pedir ayuda externa pasan por aquí.</Empty>
      ) : (
        <ul className="divide-y divide-slate-800">
          {list.map((a) => {
            const [label, style] = STATUS[a.status]
            return (
              <li key={a.id} className={`px-3 py-2 text-sm ${a.status === 'pending' ? 'bg-amber-950/20' : ''}`}>
                <div className="flex items-center gap-2">
                  <span className="font-semibold">{APPROVAL_LABEL[a.kind]}</span>
                  <Badge className={style}>{label}</Badge>
                  {a.status === 'pending' ? (
                    <span className="ml-auto text-xs text-amber-300">
                      caduca en {formatCountdown(a.expires_at, now)}
                    </span>
                  ) : null}
                </div>
                <p className="mt-0.5 text-slate-300">{a.reason}</p>
                <p className="text-xs text-slate-500">
                  {a.zone_id ? `${zoneName(a.zone_id)} · ` : ''}
                  {a.incident_id ? (
                    <button type="button" className="text-sky-300 hover:underline" onClick={() => select(a.incident_id)}>
                      aviso #{a.incident_id}
                    </button>
                  ) : (
                    'general'
                  )}
                  {' · '}propone {a.proposed_by} a las {formatClock(a.created_at)}
                  {a.decided_by ? ` · decide ${a.decided_by}` : ''}
                </p>
                {a.status === 'pending' ? (
                  isDirector ? (
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" variant="danger" disabled={pending} onClick={() => decide(a, true)}>
                        Aprobar
                      </Button>
                      <Button size="sm" disabled={pending} onClick={() => decide(a, false)}>
                        Vetar
                      </Button>
                    </div>
                  ) : (
                    <p className="mt-1 text-xs text-amber-300">Esperando a dirección.</p>
                  )
                ) : null}
              </li>
            )
          })}
        </ul>
      )}
      <ProposeApprovalDialog incident={null} open={proposing} onClose={() => setProposing(false)} />
    </>
  )
}
