import { useState } from 'react'
import { LoadState, Pager } from './DataPage'
import { ObservedTimestamp } from './PlanningClock'
import { hours } from './format'
import { isPage, useLoaded, type Page } from './useLoaded'

type Visit = {
  source: string
  visit_id: string
  stage: string
  entered_at: string
  exited_at: string
  queue_hours: number
}

/** Queue visits another system recorded for one order. Measured, not planned. */
export function StageQueueHistory({
  orderId,
  refreshKey,
}: {
  orderId: string
  refreshKey?: number
}) {
  const [offset, setOffset] = useState(0)
  const query = new URLSearchParams({
    work_order_id: orderId,
    offset: String(offset),
    limit: '10',
  })
  const { data, busy, error, reload } = useLoaded<Page<Visit>>(
    `/api/stage-queue-history?${query}`,
    isPage,
    refreshKey,
  )

  return (
    <section aria-label="Recorded queue visits">
      <h4>Recorded queue visits</h4>
      <LoadState
        busy={busy}
        error={error}
        loaded={data !== null}
        what="queue visits"
        onRetry={reload}
      />
      {data?.total === 0 && (
        <p role="status">No completed queue visits were imported for this order.</p>
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Stage</th>
                  <th scope="col" className="numeric">
                    Time in queue
                  </th>
                  <th scope="col">Entered</th>
                  <th scope="col">Left</th>
                  <th scope="col">Recorded by</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((visit) => (
                  <tr key={JSON.stringify([visit.source, visit.visit_id])}>
                    <th scope="row">{visit.stage}</th>
                    <td className="numeric">{hours(visit.queue_hours)}</td>
                    <td>
                      <ObservedTimestamp value={visit.entered_at} />
                    </td>
                    <td>
                      <ObservedTimestamp value={visit.exited_at} />
                    </td>
                    <td>
                      {visit.source}, visit {visit.visit_id}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={data} noun="queue visits" busy={busy} onOffset={setOffset} />
        </>
      )}
    </section>
  )
}
