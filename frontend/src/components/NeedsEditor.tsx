import type { Needs } from '../lib/needs'
import { ROLE_LABEL, ROLES } from '../lib/labels'

export function NeedsEditor({ value, onChange }: { value: Needs; onChange: (n: Needs) => void }) {
  return (
    <div className="grid grid-cols-5 gap-2">
      {ROLES.map((role) => (
        <label key={role} className="space-y-1 text-center">
          <span className="block text-xs text-slate-400">{ROLE_LABEL[role]}</span>
          <input
            type="number"
            min={0}
            max={20}
            value={value[role] ?? 0}
            onChange={(e) => onChange({ ...value, [role]: Math.max(0, Number(e.target.value) || 0) })}
            className="w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-center text-sm"
          />
        </label>
      ))}
    </div>
  )
}
