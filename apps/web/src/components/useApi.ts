import { useCallback, useEffect, useState } from 'react'
import { apiRequest } from '../lib/api'
import { message } from '../lib/format'

/** GET a path and keep its result. Results for an earlier path are ignored. */
export function useApi<T>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string }>({ path: null, data: null, error: '' })
  const [version, setVersion] = useState(0)

  useEffect(() => {
    if (!path) return
    let active = true
    apiRequest<T>(path)
      .then((data) => { if (active) setState({ path, data, error: '' }) })
      .catch((error: unknown) => { if (active) setState({ path, data: null, error: message(error, 'Unable to load this page') }) })
    return () => { active = false }
  }, [path, version])

  const reload = useCallback(() => setVersion((current) => current + 1), [])
  const current = state.path === path
  return { data: current ? state.data : null, error: current ? state.error : '', loading: Boolean(path) && !current, reload }
}
