import { useEffect, useRef, useState } from 'react'
import { api, fmt } from './api'

type Visit = {
  source: string
  visit_id: string
  stage: string
  entered_at: string
  exited_at: string
  queue_hours: number
}

type HistoryPage = { items: Visit[]; total: number; offset: number; limit: number }

const utc = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'long',
  timeZone: 'UTC',
})

export function ObservedTimestamp({ value }: { value: string }) {
  return <time dateTime={value}>{utc.format(new Date(value))}</time>
}

export function StageQueueHistory({ orderId }: { orderId: string }) {
  const [page, setPage] = useState<HistoryPage | null>(null)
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
    const query = new URLSearchParams({
      work_order_id: orderId,
      offset: String(offset),
      limit: '10',
    })
    try {
      const result = await api<HistoryPage>(`/api/stage-queue-history?${query}`, {
        signal: controller.signal,
      })
      if (!controller.signal.aborted) setPage(result)
    } catch {
      if (!controller.signal.aborted) setFailedOffset(offset)
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <div>
      {!page && failedOffset === null && (
        <button disabled={busy} onClick={() => void load(0)}>
          Load queue history
        </button>
      )}
      {busy && <p role="status">Loading queue history…</p>}
      {failedOffset !== null && (
        <>
          <p role="alert">Could not load queue history.</p>
          <button onClick={() => void load(failedOffset)}>Retry queue history</button>
        </>
      )}
      {page &&
        (page.total === 0 ? (
          <p role="status">No completed queue visits were imported for this order.</p>
        ) : (
          <>
            <p role="status">
              Completed queue visits {page.offset + 1}–{page.offset + page.items.length} of{' '}
              {page.total}
            </p>
            <ul>
              {page.items.map((visit) => (
                <li key={JSON.stringify([visit.source, visit.visit_id])}>
                  <strong>{visit.stage}</strong> · {fmt(visit.queue_hours, 3)} h in queue
                  <br />
                  Entered <ObservedTimestamp value={visit.entered_at} /> · Exited{' '}
                  <ObservedTimestamp value={visit.exited_at} />
                  <br />
                  Source {visit.source} · Visit {visit.visit_id}
                </li>
              ))}
            </ul>
            <button
              disabled={busy || page.offset === 0}
              onClick={() => void load(page.offset - page.limit)}
            >
              Previous queue visits
            </button>{' '}
            <button
              disabled={busy || page.offset + page.items.length >= page.total}
              onClick={() => void load(page.offset + page.limit)}
            >
              Next queue visits
            </button>
          </>
        ))}
    </div>
  )
}
