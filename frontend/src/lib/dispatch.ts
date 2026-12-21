import { useState } from 'react'

const KEY = 'resqval.dispatch'

/** Preferencia de este navegador: al registrar un aviso, avisar ya a quien antes puede llegar. */
export function useDispatchPreference(): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => localStorage.getItem(KEY) !== '0')
  return [
    value,
    (next) => {
      localStorage.setItem(KEY, next ? '1' : '0')
      setValue(next)
    },
  ]
}
