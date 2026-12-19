import { createContext, useContext } from 'react'

export type Tone = 'info' | 'error' | 'success'

export const ToastContext = createContext<(text: string, tone?: Tone) => void>(() => {})

export const useToast = () => useContext(ToastContext)
