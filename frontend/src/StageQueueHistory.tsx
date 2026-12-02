import { fmt } from './api'
import { ObservedTimestamp } from './PlanningClock'
import { useObservedPage } from './useObservedPage'

type Visit = {
  source: string
  visit_id: string
  stage: string
  entered_at: string
  exited_at: string
  queue_hours: number
}

export function StageQueueHistory({ orderId }: { orderId: string }) {
  const { page, failedOffset, busy, load } = useObservedPage<Visit>('/api/stage-queue-history', {
    work_order_id: orderId,
  })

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
