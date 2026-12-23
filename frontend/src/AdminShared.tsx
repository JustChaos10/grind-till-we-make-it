import { useRef, useState, type ReactNode } from 'react'
import { ObservedTimestamp } from './PlanningClock'
import { planName } from './savedSchedules'

/** One record an import refused. ERP rows name an order, machine rows a resource. */
export type RejectedRow = {
  row: number
  work_order_id?: string | null
  resource_id?: string | null
  errors: string[]
}
export type ScheduleSummary = {
  id: string
  mode?: string
  created_at?: string
  archived_at?: string | null
}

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
  rejected_rows?: RejectedRow[]
}

export type ScheduleExpirationResult = AdminResult & {
  items?: ScheduleSummary[]
  applied: boolean
  preview_token: string | null
}

export const pageSize = 50

export function jsonRequest(method: 'POST' | 'PUT', data: object): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }
}

/** The API names its own fields when a time is refused; say what to type instead. */
const plainError = (message: string) =>
  /ISO 8601 timestamp/.test(message)
    ? 'Enter the date and time with its UTC offset or Z, for example 2026-01-15T14:30:00Z.'
    : message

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
      setError(plainError(error instanceof Error ? error.message : 'Request failed'))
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

export function RejectedRows({ rows, noun }: { rows: RejectedRow[]; noun: string }) {
  return (
    <ul className="admin-list" aria-label="Rejected rows">
      {rows.map((row, index) => (
        <li key={`${row.row}-${index}`}>
          {noun} {row.row}
          {(row.work_order_id ?? row.resource_id) &&
            ` (${row.work_order_id ?? row.resource_id})`}: {row.errors.join('; ')}
        </li>
      ))}
    </ul>
  )
}

export function ScheduleItems({ items }: { items: ScheduleSummary[] }) {
  return (
    <ul className="admin-list" tabIndex={0} aria-label="Schedules in this batch">
      {items.map((item) => (
        <li key={item.id}>
          {item.mode && <b>{planName({ mode: item.mode, provenance: null })}</b>}
          {item.created_at && (
            <>
              , saved <ObservedTimestamp value={item.created_at} />
            </>
          )}
          {item.archived_at && (
            <>
              , archived <ObservedTimestamp value={item.archived_at} />
            </>
          )}
          <code>{item.id}</code>
        </li>
      ))}
    </ul>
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
