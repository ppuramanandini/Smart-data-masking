import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from './api'

export interface ApiState<T> {
  data: T | null
  error: ApiError | null
  loading: boolean
  /** Fetch again (e.g. after a mutation or the Refresh button). */
  reload: () => void
}

/**
 * Loads `load()` whenever `key` changes, aborting the previous request. Only the latest response is applied,
 * so fast filter changes never show an older answer. On any error the previous data is dropped: a page never
 * keeps showing data the server has just refused (e.g. after the session expired).
 */
export function useApi<T>(load: (signal: AbortSignal) => Promise<T>, key: string): ApiState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState(true)
  const [tick, setTick] = useState(0)
  const loader = useRef(load)
  loader.current = load

  useEffect(() => {
    const ac = new AbortController()
    setLoading(true)
    loader.current(ac.signal).then(
      (d) => {
        if (ac.signal.aborted) return
        setData(d)
        setError(null)
        setLoading(false)
      },
      (e: unknown) => {
        if (ac.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) return
        setData(null)
        setError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'Something went wrong while loading this page.'))
        setLoading(false)
      },
    )
    return () => ac.abort()
  }, [key, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, loading, reload }
}
