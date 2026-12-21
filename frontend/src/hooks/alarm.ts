/** Alarma sonora de avisos nuevos: la sala no siempre está mirando la pantalla. */
import { useCallback, useEffect, useRef, useState } from 'react'
import type { CrowdAlert, Incident } from '../api/types'

const KEY = 'resqval.muted'
let context: AudioContext | null = null

function beep(times: number, frequency: number) {
  try {
    context ??= new AudioContext()
    // El navegador lo deja en pausa hasta el primer clic en la página.
    if (context.state === 'suspended') void context.resume()
    for (let i = 0; i < times; i++) {
      const start = context.currentTime + i * 0.28
      const tone = context.createOscillator()
      const volume = context.createGain()
      tone.frequency.value = frequency
      volume.gain.setValueAtTime(0.0001, start)
      volume.gain.exponentialRampToValueAtTime(0.25, start + 0.02)
      volume.gain.exponentialRampToValueAtTime(0.0001, start + 0.22)
      tone.connect(volume).connect(context.destination)
      tone.start(start)
      tone.stop(start + 0.24)
    }
  } catch {
    // Sin audio disponible, la sala sigue funcionando.
  }
}

/** Suena con cada aviso nuevo (más insistente si es crítico) y con cada alerta de aforo nueva. */
export function useAlarm(
  incidents: Incident[] | undefined,
  alerts: CrowdAlert[] | undefined,
): [boolean, () => void] {
  const [muted, setMuted] = useState(() => localStorage.getItem(KEY) === '1')
  const lastId = useRef<number | null>(null)
  const zones = useRef<Set<string> | null>(null)

  useEffect(() => {
    if (!incidents) return
    const newest = Math.max(0, ...incidents.map((i) => i.id))
    const previous = lastId.current
    lastId.current = Math.max(newest, previous ?? 0)
    if (previous === null || muted) return // al abrir la sala no suena lo que ya había
    const fresh = incidents.filter((i) => i.id > previous && i.status === 'open')
    if (fresh.length === 0) return
    const critical = fresh.some((i) => i.severity === 4)
    beep(critical ? 5 : 2, critical ? 988 : 660)
  }, [incidents, muted])

  useEffect(() => {
    if (!alerts) return
    const now = new Set(alerts.filter((a) => a.kind !== 'forecast').map((a) => a.zone_id))
    const previous = zones.current
    zones.current = now
    if (previous && !muted && [...now].some((z) => !previous.has(z))) beep(3, 440)
  }, [alerts, muted])

  const toggle = useCallback(() => {
    setMuted((m) => {
      localStorage.setItem(KEY, m ? '0' : '1')
      if (m) beep(1, 660)
      return !m
    })
  }, [])
  return [muted, toggle]
}
