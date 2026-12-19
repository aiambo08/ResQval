import { type ReactNode, useCallback, useMemo, useState } from 'react'
import { type Tone, ToastContext } from './toast'

interface Toast {
  id: number
  tone: Tone
  text: string
}

const TONE: Record<Tone, string> = {
  info: 'border-sky-700 bg-sky-950 text-sky-100',
  error: 'border-red-700 bg-red-950 text-red-100',
  success: 'border-emerald-700 bg-emerald-950 text-emerald-100',
}

let nextId = 1

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const push = useCallback((text: string, tone: Tone = 'info') => {
    const id = nextId++
    setToasts((list) => [...list.slice(-3), { id, tone, text }])
    window.setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), 6000)
  }, [])
  const value = useMemo(() => push, [push])
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2"
        aria-live="polite"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            role={t.tone === 'error' ? 'alert' : 'status'}
            className={`pointer-events-auto rounded-lg border px-3 py-2 text-sm shadow-lg ${TONE[t.tone]}`}
          >
            {t.text}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}
