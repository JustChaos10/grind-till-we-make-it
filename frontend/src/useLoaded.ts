import { useEffect, useState } from 'react'
import { api } from './api'

const READ_TIMEOUT_MS = 20_000

export type Page<T> = { items: T[]; total: number; offset: number; limit: number }

export const isPage = (value: Page<unknown>) =>
  Array.isArray(value?.items) && Number.isFinite(value.total) && Number.isFinite(value.offset)

/**
 * Reads one API path. The last answer stays while a newer one loads, a slow earlier answer
 * never replaces a newer one, and a null path reads nothing.
 */
export function useLoaded<T>(
  path: string | null,
  /** These paths have no registered response validator, so each caller checks the shape. */
  isValid: (value: T) => boolean,
  refreshKey: string | number = '',
) {
  const [attempt, setAttempt] = useState(0)
  const [data, setData] = useState<{ path: string; value: T } | null>(null)
  const [settled, setSettled] = useState<{ request: string; error: string } | null>(null)
  const request = `${path} ${refreshKey} ${attempt}`

  useEffect(() => {
    if (path === null) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(READ_TIMEOUT_MS)])
    api<T>(path, { signal, cache: 'no-store' })
      .then((value) => {
        if (!isValid(value)) throw new Error('IndoFlow returned an unexpected answer. Try again.')
        if (controller.signal.aborted) return
        setData({ path, value })
        setSettled({ request, error: '' })
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted) return
        const error = signal.aborted
          ? 'The request took too long. Try again.'
          : failure instanceof Error
            ? failure.message
            : 'Could not load this section.'
        setSettled({ request, error })
      })
    return () => controller.abort()
  }, [path, request, isValid])

  const busy = path !== null && settled?.request !== request
  return {
    data: data?.value ?? null,
    /** The path that produced `data`, for callers that must not show one record as another. */
    dataPath: data?.path ?? null,
    error: busy ? '' : (settled?.error ?? ''),
    busy,
    reload: () => setAttempt((count) => count + 1),
  }
}
