import { useRef, useState, type ReactNode } from 'react'

export type AdminResult = {
  batch_id?: string
  created?: number
  updated?: number
  unchanged?: number
  rejected?: number
  total?: number
  has_more?: boolean
  items?: unknown[]
  accepted?: number
  rejected_rows?: { row: number; work_order_id?: string | null; errors: string[] }[]
}

export type ScheduleExpirationResult = AdminResult & {
  applied: boolean
  preview_token: string | null
}

export const pageSize = 50

export function jsonRequest(method: 'POST' | 'PUT', data: object): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }
}

export function useAction<T>() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<T | null>(null)

  async function run(callback: () => Promise<T>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const value = await callback()
      setResult(value)
      return value
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Request failed')
    } finally {
      running.current = false
      setBusy(false)
    }
  }

  function clear() {
    setError('')
    setResult(null)
  }

  return { busy, error, result, run, clear }
}

export function Feedback({
  busy,
  error,
  children,
}: {
  busy: boolean
  error: string
  children: ReactNode
}) {
  return (
    <>
      <div role="status" aria-live="polite">
        {busy ? 'Working…' : children}
      </div>
      {error && <p role="alert">{error}</p>}
    </>
  )
}

export function ResultDetails({ value }: { value: unknown }) {
  return (
    <details>
      <summary>Result details</summary>
      <pre tabIndex={0}>{JSON.stringify(value, null, 2)}</pre>
    </details>
  )
}
