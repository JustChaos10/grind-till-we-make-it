import { useEffect, useRef, useState } from 'react'
import { api } from './api'

type ObservedPage<T> = { items: T[]; total: number; offset: number; limit: number }

export function useObservedPage<T>(url: string, filter: Record<string, string>) {
  const [page, setPage] = useState<ObservedPage<T> | null>(null)
  const [failedOffset, setFailedOffset] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const request = useRef<AbortController | null>(null)

  useEffect(() => () => request.current?.abort(), [])

  async function load(offset: number) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setBusy(true)
    setFailedOffset(null)
    const query = new URLSearchParams({ ...filter, offset: String(offset), limit: '10' })
    try {
      const result = await api<ObservedPage<T>>(`${url}?${query}`, {
        signal: controller.signal,
        cache: 'no-store',
      })
      if (!controller.signal.aborted) setPage(result)
    } catch {
      if (!controller.signal.aborted) setFailedOffset(offset)
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return { page, failedOffset, busy, load }
}
